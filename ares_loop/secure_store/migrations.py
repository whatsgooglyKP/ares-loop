"""Versioned PostgreSQL migrations with apply and rollback."""

from __future__ import annotations

from pathlib import Path
from typing import Any

SQL_DIR = Path(__file__).resolve().parent / "sql"

MIGRATIONS: tuple[tuple[int, str, str, str], ...] = (
    (1, "projects", "001_projects.sql", "001_projects.down.sql"),
    (2, "indexes", "002_indexes.sql", "002_indexes.down.sql"),
    (3, "auth_audit", "003_auth_audit.sql", "003_auth_audit.down.sql"),
    (4, "hackathon_category", "004_hackathon_category.sql", "004_hackathon_category.down.sql"),
)


def _read_sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def ensure_migrations_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    conn.commit()


def applied_versions(conn: Any) -> list[int]:
    ensure_migrations_table(conn)
    rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC").fetchall()
    return [int(r["version"]) for r in rows]


def migrate(conn: Any) -> list[int]:
    ensure_migrations_table(conn)
    applied = set(applied_versions(conn))
    newly: list[int] = []
    for version, name, up_file, _down in MIGRATIONS:
        if version in applied:
            continue
        conn.execute(_read_sql(up_file))
        conn.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (%s, %s) ON CONFLICT (version) DO NOTHING",
            (version, name),
        )
        conn.commit()
        newly.append(version)
    return newly


def rollback(conn: Any, steps: int = 1) -> list[int]:
    ensure_migrations_table(conn)
    applied = applied_versions(conn)
    rolled: list[int] = []
    by_version = {version: (name, up_file, down_file) for version, name, up_file, down_file in MIGRATIONS}
    for version in reversed(applied):
        if len(rolled) >= steps:
            break
        _name, _up, down_file = by_version[version]
        conn.execute(_read_sql(down_file))
        conn.execute("DELETE FROM schema_migrations WHERE version = %s", (version,))
        conn.commit()
        rolled.append(version)
    return rolled
