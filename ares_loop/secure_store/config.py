"""Environment-based Postgres configuration with safe local defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ares_loop.seed import PACKAGE_ROOT

DEFAULT_SESSION_FILE = PACKAGE_ROOT / "out" / "ares_session.json"


@dataclass(frozen=True)
class PostgresConfig:
    host: str
    port: int
    dbname: str
    user: str
    password: str
    dsn: str | None = None

    def connect_kwargs(self) -> dict[str, object]:
        if self.dsn:
            return {"conninfo": self.dsn}
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
        }


def postgres_requested() -> bool:
    store = os.environ.get("ARES_STORE", "").strip().lower()
    if store == "postgres":
        return True
    return bool(os.environ.get("ARES_DATABASE_URL") or os.environ.get("DATABASE_URL"))


def load_config() -> PostgresConfig:
    dsn = os.environ.get("ARES_DATABASE_URL") or os.environ.get("DATABASE_URL") or None
    if dsn:
        parsed = urlparse(dsn)
        return PostgresConfig(
            host=parsed.hostname or "127.0.0.1",
            port=parsed.port or 5432,
            dbname=(parsed.path or "/ares_loop").lstrip("/") or "ares_loop",
            user=parsed.username or "ares",
            password=parsed.password or "",
            dsn=dsn,
        )
    return PostgresConfig(
        host=os.environ.get("ARES_PG_HOST", "127.0.0.1"),
        port=int(os.environ.get("ARES_PG_PORT", "5432")),
        dbname=os.environ.get("ARES_PG_DB", "ares_loop"),
        user=os.environ.get("ARES_PG_USER", "ares"),
        password=os.environ.get("ARES_PG_PASSWORD", "ares"),
    )


def session_file() -> Path:
    raw = os.environ.get("ARES_SESSION_FILE")
    return Path(raw) if raw else DEFAULT_SESSION_FILE


def admin_password() -> str:
    return os.environ.get("ARES_ADMIN_PASSWORD", "local-admin-only")


def viewer_password() -> str:
    return os.environ.get("ARES_VIEWER_PASSWORD", "local-viewer-only")


def session_ttl_seconds() -> int:
    return int(os.environ.get("ARES_SESSION_TTL_SECONDS", str(8 * 60 * 60)))
