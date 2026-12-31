"""Tests for the optional Ares Secure Store (PostgreSQL) extension."""

from __future__ import annotations

import json
import os
import threading
from http.client import HTTPConnection
from pathlib import Path

import pytest

from ares_loop.cli import main as cli_main
from ares_loop.registry import ProjectRegistry
from ares_loop.schema import ProjectCard, VerifiedMetric
from ares_loop.secure_store.config import postgres_requested
from ares_loop.secure_store.source import DEFAULT_REGISTRY_JSON, load_source_cards, resolve_real_source
from ares_loop.secure_store.synthetic import make_synthetic_card, write_synthetic_sqlite

PUBLIC_REGISTRY_IDS = [
    "305hackshells-empowher",
    "aifa-knighthacks",
    "ares-loop",
    "beacon-neighborhood-action-desk",
    "beacon-new-york-city-plus",
    "blast-radius",
    "date-safety-vibe-checker",
    "gemma-pii-shield",
    "gemmajudges",
    "keyring-paypal",
    "nfl-big-data-bowl-2027",
    "roadguard-hybrid",
    "starpulse-qnx",
    "udacity-pytorch-cifar10-classifier",
]


def _pg_available() -> tuple[bool, str]:
    try:
        from ares_loop.secure_store.connect import connect, postgres_driver_available
    except Exception as exc:  # pragma: no cover - import guard
        return False, f"secure store import failed: {exc}"
    if not postgres_driver_available():
        return False, "psycopg is not installed (optional extra: pip install 'ares-loop[postgres]')"
    try:
        conn = connect()
        conn.close()
    except Exception as exc:
        return False, f"PostgreSQL is unavailable: {exc}"
    return True, ""


PG_OK, PG_SKIP_REASON = _pg_available()
needs_pg = pytest.mark.skipif(not PG_OK, reason=PG_SKIP_REASON or "PostgreSQL unavailable")


def make_card(pid: str = "alpha", **kw) -> ProjectCard:
    base = dict(
        project_id=pid,
        name=pid.title(),
        category="Personal",
        repo_url=f"https://example.com/synthetic/{pid}",
        problem="Synthetic problem for tests.",
        solution="Synthetic solution for tests.",
        tech_stack=["Python"],
        updated_at="2026-12-31T00:00:00Z",
        metrics=[VerifiedMetric("score", 90.0, "%", "README.md", "90%", verified=True)],
        skills=["Python", "SQL"],
        domains=["testing"],
    )
    base.update(kw)
    return ProjectCard(**base)


def test_default_runtime_does_not_require_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ARES_STORE", raising=False)
    monkeypatch.delenv("ARES_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert postgres_requested() is False


def test_cli_help_still_works_without_store_env(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli_main(["--help"])
    assert exc.value.code == 0
    assert "store" in capsys.readouterr().out


def test_sqlite_registry_unchanged_when_postgres_not_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ARES_STORE", raising=False)
    monkeypatch.delenv("ARES_DATABASE_URL", raising=False)
    reg = ProjectRegistry(tmp_path / "r.db")
    reg.upsert(make_card("alpha"))
    assert reg.get("alpha") is not None
    assert len(reg) == 1
    reg.close()


@pytest.fixture()
def pg_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if not PG_OK:
        pytest.skip(PG_SKIP_REASON)
    monkeypatch.setenv("ARES_STORE", "postgres")
    monkeypatch.setenv("ARES_PG_HOST", os.environ.get("ARES_PG_HOST", "127.0.0.1"))
    monkeypatch.setenv("ARES_PG_PORT", os.environ.get("ARES_PG_PORT", "5432"))
    monkeypatch.setenv("ARES_PG_DB", os.environ.get("ARES_PG_TEST_DB", "ares_loop_test"))
    monkeypatch.setenv("ARES_PG_USER", os.environ.get("ARES_PG_USER", "ares"))
    monkeypatch.setenv("ARES_PG_PASSWORD", os.environ.get("ARES_PG_PASSWORD", "ares"))
    monkeypatch.setenv("ARES_ADMIN_PASSWORD", "local-admin-only")
    monkeypatch.setenv("ARES_VIEWER_PASSWORD", "local-viewer-only")
    monkeypatch.setenv("ARES_SESSION_FILE", str(tmp_path / "session.json"))

    from ares_loop.secure_store.service import SecureStore

    store = SecureStore()
    store.reset_for_tests()
    store.migrate()
    yield store
    store.close()


@needs_pg
def test_migrations_apply_and_record_versions(pg_store) -> None:
    versions = pg_store.applied_versions()
    assert versions == [1, 2, 3, 4]
    tables = pg_store.table_names()
    assert {"projects", "users", "sessions", "audit_log", "schema_migrations"} <= tables
    indexes = pg_store.index_names()
    assert "idx_projects_category" in indexes
    assert "idx_projects_skills" in indexes
    assert "idx_audit_log_occurred_at" in indexes


@needs_pg
def test_migration_rollback_then_reapply(pg_store) -> None:
    pg_store.rollback()
    assert pg_store.applied_versions() == [1, 2, 3]
    assert "users" in pg_store.table_names()
    pg_store.rollback()
    assert pg_store.applied_versions() == [1, 2]
    assert "users" not in pg_store.table_names()
    assert "projects" in pg_store.table_names()
    pg_store.migrate()
    assert pg_store.applied_versions() == [1, 2, 3, 4]
    assert "users" in pg_store.table_names()


@needs_pg
def test_synthetic_import_parity_with_sqlite(pg_store, tmp_path: Path) -> None:
    sqlite_db = tmp_path / "synthetic.db"
    write_synthetic_sqlite(sqlite_db, count=25)
    admin = pg_store.login("admin", "local-admin-only")
    imported = pg_store.import_from_sqlite(sqlite_db, session_token=admin)
    assert imported == 25
    report = pg_store.parity_with_sqlite(sqlite_db, session_token=admin)
    assert report["match"] is True
    assert report["sqlite_count"] == 25
    assert report["postgres_count"] == 25
    assert report["missing_in_postgres"] == []
    assert report["extra_in_postgres"] == []
    assert report["mismatched"] == []


@needs_pg
def test_viewer_cannot_mutate_and_admin_can(pg_store) -> None:
    admin = pg_store.login("admin", "local-admin-only")
    viewer = pg_store.login("viewer", "local-viewer-only")
    card = make_synthetic_card(1)

    listed = pg_store.list_projects(session_token=viewer)
    assert listed == []

    with pytest.raises(PermissionError, match="viewer"):
        pg_store.upsert_project(card, session_token=viewer)
    with pytest.raises(PermissionError, match="viewer"):
        pg_store.delete_project(card.project_id, session_token=viewer)

    pg_store.upsert_project(card, session_token=admin)
    assert pg_store.get_project(card.project_id, session_token=viewer) is not None
    assert pg_store.delete_project(card.project_id, session_token=admin) is True


@needs_pg
def test_unauthenticated_mutation_is_denied(pg_store) -> None:
    with pytest.raises(PermissionError, match="session"):
        pg_store.upsert_project(make_synthetic_card(2), session_token=None)


@needs_pg
def test_audit_log_records_login_and_mutations(pg_store) -> None:
    admin = pg_store.login("admin", "local-admin-only")
    card = make_synthetic_card(3)
    pg_store.upsert_project(card, session_token=admin)
    pg_store.delete_project(card.project_id, session_token=admin)

    entries = pg_store.list_audit(session_token=admin)
    actions = [e["action"] for e in entries]
    assert "login" in actions
    assert "upsert" in actions
    assert "delete" in actions
    upsert = next(e for e in entries if e["action"] == "upsert")
    assert upsert["actor"] == "admin"
    assert upsert["resource_id"] == card.project_id

    with pytest.raises(Exception, match="append-only"):
        pg_store.try_mutate_audit_log()


@needs_pg
def test_backup_and_restore_roundtrip(pg_store, tmp_path: Path) -> None:
    admin = pg_store.login("admin", "local-admin-only")
    pg_store.upsert_project(make_synthetic_card(4), session_token=admin)
    backup_path = tmp_path / "backup.json"
    pg_store.backup(backup_path, session_token=admin)
    payload = json.loads(backup_path.read_text(encoding="utf-8"))
    assert payload["schema"] == "ares-loop.secure_store.backup.v1"
    assert payload["projects"]

    pg_store.delete_project("synth-00004", session_token=admin)
    assert pg_store.get_project("synth-00004", session_token=admin) is None

    pg_store.restore(backup_path, session_token=admin)
    restored = pg_store.get_project("synth-00004", session_token=admin)
    assert restored is not None
    assert restored.name == "Synthetic Project 00004"


@needs_pg
def test_http_session_login_and_viewer_forbidden(pg_store) -> None:
    from ares_loop.secure_store.http_api import make_server

    server = make_server(pg_store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        conn = HTTPConnection(host, port, timeout=5)
        conn.request(
            "POST",
            "/login",
            body=json.dumps({"username": "viewer", "password": "local-viewer-only"}),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        cookie = resp.getheader("Set-Cookie")
        assert resp.status == 200
        assert body["role"] == "viewer"
        assert cookie and "ares_session=" in cookie
        assert "HttpOnly" in cookie

        conn.request(
            "PUT",
            "/projects/synth-00009",
            body=json.dumps(make_synthetic_card(9).to_dict()),
            headers={"Content-Type": "application/json", "Cookie": cookie.split(";", 1)[0]},
        )
        denied = conn.getresponse()
        denied.read()
        assert denied.status == 403

        conn.request("GET", "/projects", headers={"Cookie": cookie.split(";", 1)[0]})
        listed = conn.getresponse()
        listed.read()
        assert listed.status == 200
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


@needs_pg
def test_query_timings_on_synthetic_dataset(pg_store, tmp_path: Path) -> None:
    admin = pg_store.login("admin", "local-admin-only")
    sqlite_db = tmp_path / "bench.db"
    write_synthetic_sqlite(sqlite_db, count=400)
    pg_store.import_from_sqlite(sqlite_db, session_token=admin)
    report = pg_store.benchmark_queries(session_token=admin, sqlite_path=sqlite_db)
    assert report["dataset_size"] == 400
    assert report["postgres_before_indexes_ms"] >= 0
    assert report["postgres_after_indexes_ms"] >= 0
    assert report["sqlite_ms"] >= 0
    out = tmp_path / "timings.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["query"] == report["query"]


@needs_pg
def test_cli_store_migrate_import_parity(pg_store, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sqlite_db = tmp_path / "cli.db"
    write_synthetic_sqlite(sqlite_db, count=8)
    assert cli_main(["store", "migrate"]) == 0
    assert cli_main(["store", "login", "--username", "admin", "--password", "local-admin-only"]) == 0
    assert cli_main(["store", "import", "--from-sqlite", str(sqlite_db)]) == 0
    assert cli_main(["store", "parity", "--from-sqlite", str(sqlite_db)]) == 0
    out = capsys.readouterr().out
    assert "match" in out.lower() or "parity" in out.lower()


@needs_pg
def test_default_import_and_parity_use_real_sqlite_path(
    pg_store,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    standin = tmp_path / "project_registry.db"
    write_synthetic_sqlite(standin, count=6)
    monkeypatch.setenv("ARES_REGISTRY_DB", str(standin))
    monkeypatch.setenv("ARES_REGISTRY_JSON", str(tmp_path / "missing.json"))
    admin = pg_store.login("admin", "local-admin-only")
    result = pg_store.import_real_registry(admin)
    assert result["imported"] == 6
    assert result["source"]["kind"] == "sqlite"
    assert result["source"]["role"] == "SQLite source of truth"
    report = pg_store.parity_with_real_source(admin)
    assert report["match"] is True
    assert report["source"]["path"] == str(standin)

    assert cli_main(["store", "login", "--username", "admin", "--password", "local-admin-only"]) == 0
    assert cli_main(["store", "verify"]) == 0
    out = capsys.readouterr().out
    assert "source_count=6" in out
    assert "postgres_count=6" in out
    assert "synth-00001" in out
    assert "Synthetic Project 00001" in out
    assert "match: yes" in out


@needs_pg
def test_json_export_is_fallback_when_sqlite_missing(
    pg_store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sqlite_db = tmp_path / "missing.db"
    json_path = tmp_path / "project_registry.json"
    write_synthetic_sqlite(tmp_path / "seed.db", count=4)
    registry = ProjectRegistry(tmp_path / "seed.db")
    registry.export_json(json_path)
    registry.close()
    monkeypatch.setenv("ARES_REGISTRY_DB", str(sqlite_db))
    monkeypatch.setenv("ARES_REGISTRY_JSON", str(json_path))
    admin = pg_store.login("admin", "local-admin-only")
    result = pg_store.import_real_registry(admin)
    assert result["imported"] == 4
    assert result["source"]["kind"] == "json"
    assert "fallback" in result["source"]["role"]
    assert pg_store.verify_real_source(admin)["match"] is True


@needs_pg
def test_committed_json_import_loads_fourteen_verified_cards(pg_store) -> None:
    source_cards = ProjectRegistry.load_json(DEFAULT_REGISTRY_JSON)
    assert len(source_cards) == 14
    assert sorted(card.project_id for card in source_cards) == PUBLIC_REGISTRY_IDS
    nfl = next(card for card in source_cards if card.project_id == "nfl-big-data-bowl-2027")
    assert nfl.category == "Hackathon"

    admin = pg_store.login("admin", "local-admin-only")
    result = pg_store.import_real_registry(admin, from_json=DEFAULT_REGISTRY_JSON)
    assert result["imported"] == 14
    assert sorted(item["project_id"] for item in result["projects"]) == PUBLIC_REGISTRY_IDS
    report = pg_store.verify_real_source(admin, from_json=DEFAULT_REGISTRY_JSON)
    assert report["match"] is True
    assert report["source_count"] == 14
    assert report["postgres_count"] == 14
    assert sorted(item["project_id"] for item in report["postgres_projects"]) == PUBLIC_REGISTRY_IDS


def test_default_source_falls_back_to_committed_json_when_db_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARES_REGISTRY_DB", raising=False)
    monkeypatch.delenv("ARES_REGISTRY_JSON", raising=False)
    source = resolve_real_source()
    if source.kind == "sqlite":
        pytest.skip("local SQLite registry is present; fallback is not the active default")
    assert source.kind == "json"
    assert source.path == DEFAULT_REGISTRY_JSON
    cards = load_source_cards(source)
    assert sorted(card.project_id for card in cards) == PUBLIC_REGISTRY_IDS


def test_store_import_help_marks_synthetic_test_only(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli_main(["store", "import", "--help"])
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "TEST ONLY" in help_text
    assert "--synthetic" in help_text
