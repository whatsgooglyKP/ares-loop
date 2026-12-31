"""Authenticated Secure Store operations with role checks and audit logging."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from ares_loop.schema import ProjectCard

from .auth import (
    AuthError,
    clear_session_file,
    hash_password,
    hash_token,
    load_session_file,
    new_session_token,
    require_role,
    save_session_file,
    session_expiry,
    utc_now,
    verify_password,
)
from .backup import restore_backup, write_backup
from .bench import benchmark_queries
from .config import admin_password, load_config, session_file, viewer_password
from .connect import connect
from .migrations import applied_versions, migrate, rollback
from .parity import compare_cards, parity_json, parity_sqlite
from .registry import PostgresProjectRegistry
from .source import load_source_cards, project_summaries, resolve_real_source
from .synthetic import synthetic_cards, write_synthetic_sqlite


class SecureStore:
    """Session-authenticated facade over the optional PostgreSQL backend."""

    def __init__(self) -> None:
        self.config = load_config()
        self.conn = connect(self.config)
        self.registry = PostgresProjectRegistry(self.conn)

    def close(self) -> None:
        self.conn.close()

    def reset_for_tests(self) -> None:
        """Drop store tables so each test starts from a clean schema."""
        self.conn.rollback()
        self.conn.execute("DROP TABLE IF EXISTS audit_log CASCADE")
        self.conn.execute("DROP TABLE IF EXISTS sessions CASCADE")
        self.conn.execute("DROP TABLE IF EXISTS users CASCADE")
        self.conn.execute("DROP TABLE IF EXISTS projects CASCADE")
        self.conn.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")
        self.conn.execute("DROP FUNCTION IF EXISTS audit_log_append_only()")
        self.conn.commit()

    def migrate(self) -> list[int]:
        applied = migrate(self.conn)
        if 3 in applied_versions(self.conn):
            self._seed_users()
        return applied

    def rollback(self, steps: int = 1) -> list[int]:
        return rollback(self.conn, steps=steps)

    def applied_versions(self) -> list[int]:
        return applied_versions(self.conn)

    def table_names(self) -> set[str]:
        rows = self.conn.execute(
            """
            SELECT tablename FROM pg_catalog.pg_tables
            WHERE schemaname = 'public'
            """
        ).fetchall()
        return {r["tablename"] for r in rows}

    def index_names(self) -> set[str]:
        rows = self.conn.execute(
            """
            SELECT indexname FROM pg_catalog.pg_indexes
            WHERE schemaname = 'public'
            """
        ).fetchall()
        return {r["indexname"] for r in rows}

    def login(self, username: str, password: str, *, persist: bool = False) -> str:
        self._require_auth_schema()
        row = self.conn.execute(
            "SELECT username, role, password_hash FROM users WHERE username = %s",
            (username,),
        ).fetchone()
        if row is None or not verify_password(password, row["password_hash"]):
            self._audit("anonymous", "none", "login_failed", "session", username, {"reason": "invalid_credentials"})
            raise AuthError("invalid username or password")
        token = new_session_token()
        session_id = str(uuid.uuid4())
        self.conn.execute(
            """
            INSERT INTO sessions (session_id, token_hash, username, expires_at)
            VALUES (%s, %s, %s, %s)
            """,
            (session_id, hash_token(token), username, session_expiry()),
        )
        self.conn.commit()
        self._audit(username, row["role"], "login", "session", session_id, {})
        if persist:
            save_session_file(session_file(), token, username, row["role"])
        return token

    def logout(self, session_token: str | None) -> None:
        session = self.resolve_session(session_token)
        if session is None:
            clear_session_file(session_file())
            return
        self.conn.execute(
            "UPDATE sessions SET revoked_at = %s WHERE token_hash = %s",
            (utc_now(), hash_token(session_token or "")),
        )
        self.conn.commit()
        self._audit(session["username"], session["role"], "logout", "session", session["session_id"], {})
        clear_session_file(session_file())

    def resolve_session(self, session_token: str | None) -> dict[str, Any] | None:
        token = session_token or load_session_file(session_file())
        if not token:
            return None
        self._require_auth_schema()
        row = self.conn.execute(
            """
            SELECT s.session_id, s.username, s.expires_at, s.revoked_at, u.role
            FROM sessions s
            JOIN users u ON u.username = s.username
            WHERE s.token_hash = %s
            """,
            (hash_token(token),),
        ).fetchone()
        if row is None or row["revoked_at"] is not None:
            return None
        expires = row["expires_at"]
        now = utc_now()
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=now.tzinfo)
        if expires <= now:
            return None
        return {
            "session_id": row["session_id"],
            "username": row["username"],
            "role": row["role"],
            "token": token,
        }

    def list_projects(self, session_token: str | None) -> list[ProjectCard]:
        self._authorize(session_token, mutate=False)
        return self.registry.list()

    def get_project(self, project_id: str, session_token: str | None) -> ProjectCard | None:
        self._authorize(session_token, mutate=False)
        return self.registry.get(project_id)

    def upsert_project(self, card: ProjectCard, session_token: str | None) -> None:
        session = self._authorize(session_token, mutate=True)
        self.registry.upsert(card)
        self._audit(session["username"], session["role"], "upsert", "project", card.project_id, {"name": card.name})

    def delete_project(self, project_id: str, session_token: str | None) -> bool:
        session = self._authorize(session_token, mutate=True)
        deleted = self.registry.delete(project_id)
        if deleted:
            self._audit(session["username"], session["role"], "delete", "project", project_id, {})
        return deleted

    def import_from_sqlite(self, sqlite_path: Path, session_token: str | None) -> int:
        session = self._authorize(session_token, mutate=True)
        source = resolve_real_source(from_sqlite=sqlite_path)
        cards = load_source_cards(source)
        return self._import_cards(cards, session, source=str(source.path))

    def import_from_json(self, json_path: Path, session_token: str | None) -> int:
        session = self._authorize(session_token, mutate=True)
        source = resolve_real_source(from_json=json_path)
        cards = load_source_cards(source)
        return self._import_cards(cards, session, source=str(source.path))

    def import_real_registry(
        self,
        session_token: str | None,
        *,
        from_sqlite: str | Path | None = None,
        from_json: str | Path | None = None,
    ) -> dict[str, Any]:
        session = self._authorize(session_token, mutate=True)
        source = resolve_real_source(from_sqlite=from_sqlite, from_json=from_json)
        cards = load_source_cards(source)
        imported = self._import_cards(cards, session, source=str(source.path))
        return {
            "imported": imported,
            "source": source.to_dict(),
            "projects": project_summaries(cards),
        }

    def import_synthetic(
        self,
        count: int,
        session_token: str | None,
        sqlite_path: Path | None = None,
    ) -> dict[str, Any]:
        session = self._authorize(session_token, mutate=True)
        cards = synthetic_cards(count)
        if sqlite_path is not None:
            write_synthetic_sqlite(sqlite_path, count=count)
        imported = self._import_cards(cards, session, source="synthetic")
        return {"imported": imported, "sqlite_path": str(sqlite_path) if sqlite_path else None}

    def parity_with_sqlite(self, sqlite_path: Path, session_token: str | None) -> dict[str, Any]:
        self._authorize(session_token, mutate=False)
        return parity_sqlite(sqlite_path, self.registry)

    def parity_with_json(self, json_path: Path, session_token: str | None) -> dict[str, Any]:
        self._authorize(session_token, mutate=False)
        return parity_json(json_path, self.registry)

    def parity_with_real_source(
        self,
        session_token: str | None,
        *,
        from_sqlite: str | Path | None = None,
        from_json: str | Path | None = None,
    ) -> dict[str, Any]:
        self._authorize(session_token, mutate=False)
        source = resolve_real_source(from_sqlite=from_sqlite, from_json=from_json)
        report = compare_cards(load_source_cards(source), self.registry.list())
        report["source"] = source.to_dict()
        report["source_count"] = report["sqlite_count"]
        return report

    def verify_real_source(
        self,
        session_token: str | None,
        *,
        from_sqlite: str | Path | None = None,
        from_json: str | Path | None = None,
    ) -> dict[str, Any]:
        self._authorize(session_token, mutate=False)
        source = resolve_real_source(from_sqlite=from_sqlite, from_json=from_json)
        source_cards = load_source_cards(source)
        postgres_cards = self.registry.list()
        parity = compare_cards(source_cards, postgres_cards)
        return {
            "source": source.to_dict(),
            "source_count": len(source_cards),
            "postgres_count": len(postgres_cards),
            "source_projects": project_summaries(source_cards),
            "postgres_projects": project_summaries(postgres_cards),
            "match": parity["match"],
            "missing_in_postgres": parity["missing_in_postgres"],
            "extra_in_postgres": parity["extra_in_postgres"],
            "mismatched": parity["mismatched"],
        }

    def list_audit(self, session_token: str | None) -> list[dict[str, Any]]:
        self._authorize(session_token, mutate=False)
        rows = self.conn.execute(
            """
            SELECT id, occurred_at, actor, role, action, resource_type, resource_id, detail
            FROM audit_log
            ORDER BY id ASC
            """
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            if hasattr(item["occurred_at"], "isoformat"):
                item["occurred_at"] = item["occurred_at"].isoformat()
            out.append(item)
        return out

    def backup(self, path: Path, session_token: str | None) -> Path:
        session = self._authorize(session_token, mutate=True)
        written = write_backup(self.conn, self.registry, path)
        self._audit(session["username"], session["role"], "backup", "store", str(path), {})
        return written

    def restore(self, path: Path, session_token: str | None) -> dict[str, int]:
        session = self._authorize(session_token, mutate=True)
        token = session["token"]
        result = restore_backup(self.conn, self.registry, path)
        # Restore replaces users and drops sessions; keep the caller's session alive.
        user = self.conn.execute(
            "SELECT username FROM users WHERE username = %s",
            (session["username"],),
        ).fetchone()
        if user is not None:
            self.conn.execute(
                """
                INSERT INTO sessions (session_id, token_hash, username, expires_at)
                VALUES (%s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), hash_token(token), session["username"], session_expiry()),
            )
            self.conn.commit()
        self._audit(session["username"], session["role"], "restore", "store", str(path), result)
        return result

    def benchmark_queries(self, session_token: str | None, sqlite_path: Path | None = None) -> dict[str, Any]:
        self._authorize(session_token, mutate=False)
        return benchmark_queries(self.conn, sqlite_path=sqlite_path)

    def try_mutate_audit_log(self) -> None:
        self.conn.execute("UPDATE audit_log SET action = 'tamper' WHERE id = (SELECT MIN(id) FROM audit_log)")
        self.conn.commit()

    def _import_cards(self, cards: list[ProjectCard], session: dict[str, Any], source: str) -> int:
        for card in cards:
            self.registry.upsert(card)
        self._audit(
            session["username"],
            session["role"],
            "import",
            "store",
            source,
            {"count": len(cards)},
        )
        return len(cards)

    def _authorize(self, session_token: str | None, *, mutate: bool) -> dict[str, Any]:
        session = self.resolve_session(session_token)
        return require_role(session, mutate=mutate)

    def _audit(
        self,
        actor: str,
        role: str,
        action: str,
        resource_type: str,
        resource_id: str | None,
        detail: dict[str, Any],
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO audit_log (actor, role, action, resource_type, resource_id, detail)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb)
            """,
            (actor, role, action, resource_type, resource_id, json.dumps(detail, sort_keys=True)),
        )
        self.conn.commit()

    def _seed_users(self) -> None:
        users = (
            ("admin", "admin", hash_password(admin_password())),
            ("viewer", "viewer", hash_password(viewer_password())),
        )
        for username, role, password_hash in users:
            existing = self.conn.execute("SELECT username FROM users WHERE username = %s", (username,)).fetchone()
            if existing:
                continue
            self.conn.execute(
                "INSERT INTO users (username, role, password_hash) VALUES (%s, %s, %s)",
                (username, role, password_hash),
            )
        self.conn.commit()

    def _require_auth_schema(self) -> None:
        if 3 not in applied_versions(self.conn):
            raise RuntimeError("auth schema is not migrated; run store migrate")
