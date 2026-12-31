"""JSON backup and restore for the optional PostgreSQL store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ares_loop.schema import ProjectCard

from .registry import PostgresProjectRegistry

BACKUP_SCHEMA = "ares-loop.secure_store.backup.v1"


def write_backup(conn: Any, registry: PostgresProjectRegistry, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    users = conn.execute(
        "SELECT username, role, password_hash, created_at FROM users ORDER BY username ASC"
    ).fetchall()
    audit = conn.execute(
        """
        SELECT id, occurred_at, actor, role, action, resource_type, resource_id, detail
        FROM audit_log
        ORDER BY id ASC
        """
    ).fetchall()
    versions = conn.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version ASC").fetchall()
    payload = {
        "schema": BACKUP_SCHEMA,
        "migrations": [_jsonable(row) for row in versions],
        "projects": [c.to_dict() for c in registry.list()],
        "users": [_jsonable(row) for row in users],
        "audit_log": [_jsonable(row) for row in audit],
    }
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def restore_backup(conn: Any, registry: PostgresProjectRegistry, path: Path) -> dict[str, int]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema") != BACKUP_SCHEMA:
        raise ValueError(f"unsupported backup schema: {payload.get('schema')!r}")

    conn.execute("DELETE FROM sessions")
    conn.execute("DELETE FROM projects")
    conn.execute("DELETE FROM users")
    conn.commit()

    for user in payload.get("users", []):
        conn.execute(
            "INSERT INTO users (username, role, password_hash) VALUES (%s, %s, %s)",
            (user["username"], user["role"], user["password_hash"]),
        )
    conn.commit()

    for raw in payload.get("projects", []):
        registry.upsert(ProjectCard.from_dict(raw))

    # Audit log is append-only, so restore inserts missing rows and never updates.
    existing_ids = {
        int(r["id"]) for r in conn.execute("SELECT id FROM audit_log").fetchall()
    }
    restored_audit = 0
    for row in payload.get("audit_log", []):
        if int(row["id"]) in existing_ids:
            continue
        detail = row.get("detail") or {}
        if not isinstance(detail, str):
            detail = json.dumps(detail)
        conn.execute(
            """
            INSERT INTO audit_log (id, occurred_at, actor, role, action, resource_type, resource_id, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            (
                row["id"],
                row["occurred_at"],
                row["actor"],
                row["role"],
                row["action"],
                row["resource_type"],
                row.get("resource_id"),
                detail,
            ),
        )
        restored_audit += 1
    if restored_audit:
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('audit_log', 'id'), "
            "COALESCE((SELECT MAX(id) FROM audit_log), 1))"
        )
    conn.commit()
    return {
        "projects": len(payload.get("projects", [])),
        "users": len(payload.get("users", [])),
        "audit_rows_inserted": restored_audit,
    }


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.items():
        if hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        else:
            out[key] = value
    return out
