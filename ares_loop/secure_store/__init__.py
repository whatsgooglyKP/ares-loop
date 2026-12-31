"""Optional PostgreSQL backend for ares-loop (Ares Secure Store).

The core package stays SQLite/JSON and zero-dependency. Import this subpackage
only when the optional ``postgres`` extra is installed and Postgres is configured.
"""

from __future__ import annotations

__all__ = ["postgres_requested"]


def postgres_requested() -> bool:
    from .config import postgres_requested as _requested

    return _requested()
