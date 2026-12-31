"""Password hashing, session tokens, and role checks. Stdlib only."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from .config import session_ttl_seconds

Role = Literal["admin", "viewer"]
PBKDF2_ITERATIONS = 200_000


class AuthError(PermissionError):
    """Raised when authentication or authorization fails."""


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iter_s, salt_hex, digest_hex = stored.split("$", 3)
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        int(iter_s),
    )
    return hmac.compare_digest(digest.hex(), digest_hex)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def utc_now() -> datetime:
    return datetime.now(UTC)


def session_expiry() -> datetime:
    return utc_now() + timedelta(seconds=session_ttl_seconds())


def save_session_file(path: Path, token: str, username: str, role: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"token": token, "username": username, "role": role}, indent=2) + "\n",
        encoding="utf-8",
    )


def load_session_file(path: Path) -> str | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    token = data.get("token")
    return str(token) if token else None


def clear_session_file(path: Path) -> None:
    if path.exists():
        path.unlink()


def require_role(session: dict[str, Any] | None, *, mutate: bool) -> dict[str, Any]:
    if session is None:
        raise AuthError("valid session required")
    role = session["role"]
    if mutate and role != "admin":
        raise AuthError(f"{role} role cannot mutate the store")
    if role not in ("admin", "viewer"):
        raise AuthError(f"unknown role {role!r}")
    return session
