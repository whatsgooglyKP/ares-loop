"""Lazy PostgreSQL connections. psycopg is imported only when this module is used."""

from __future__ import annotations

from typing import Any

from .config import PostgresConfig, load_config


def postgres_driver_available() -> bool:
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return False
    return True


def connect(config: PostgresConfig | None = None) -> Any:
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL support requires the optional extra: pip install 'ares-loop[postgres]'"
        ) from exc
    cfg = config or load_config()
    kwargs = cfg.connect_kwargs()
    conninfo = kwargs.pop("conninfo", None)
    if conninfo:
        conn = psycopg.connect(str(conninfo), row_factory=dict_row)
    else:
        conn = psycopg.connect(row_factory=dict_row, **kwargs)
    conn.autocommit = False
    return conn
