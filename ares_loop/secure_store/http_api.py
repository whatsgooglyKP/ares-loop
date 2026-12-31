"""Tiny stdlib HTTP API with cookie sessions for the Secure Store."""

from __future__ import annotations

import json
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from ares_loop.schema import ProjectCard, SchemaError

from .auth import AuthError
from .service import SecureStore

COOKIE_NAME = "ares_session"


def make_server(store: SecureStore, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    class Handler(SecureStoreHandler):
        store_ref = store

    return ThreadingHTTPServer((host, port), Handler)


class SecureStoreHandler(BaseHTTPRequestHandler):
    store_ref: SecureStore

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/health":
                self._json(200, {"ok": True})
                return
            token = self._cookie_token()
            if parsed.path == "/projects":
                cards = [c.to_dict() for c in self.store_ref.list_projects(token)]
                self._json(200, {"count": len(cards), "projects": cards})
                return
            if parsed.path.startswith("/projects/"):
                project_id = parsed.path.split("/", 2)[2]
                card = self.store_ref.get_project(project_id, token)
                if card is None:
                    self._json(404, {"error": "not found"})
                    return
                self._json(200, card.to_dict())
                return
            if parsed.path == "/audit":
                self._json(200, {"entries": self.store_ref.list_audit(token)})
                return
            self._json(404, {"error": "not found"})
        except AuthError as exc:
            self._json(401 if "session" in str(exc) or "invalid" in str(exc) else 403, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            payload = self._read_json()
            if parsed.path == "/login":
                token = self.store_ref.login(str(payload.get("username", "")), str(payload.get("password", "")))
                session = self.store_ref.resolve_session(token)
                assert session is not None
                self._json(
                    200,
                    {"username": session["username"], "role": session["role"]},
                    cookie=token,
                )
                return
            if parsed.path == "/logout":
                self.store_ref.logout(self._cookie_token())
                self._json(200, {"ok": True}, clear_cookie=True)
                return
            self._json(404, {"error": "not found"})
        except AuthError as exc:
            self._json(401, {"error": str(exc)})
        except Exception as exc:
            self._json(400, {"error": str(exc)})

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if not parsed.path.startswith("/projects/"):
                self._json(404, {"error": "not found"})
                return
            project_id = parsed.path.split("/", 2)[2]
            payload = self._read_json()
            payload["project_id"] = project_id
            card = ProjectCard.from_dict(payload)
            self.store_ref.upsert_project(card, self._cookie_token())
            self._json(200, card.to_dict())
        except AuthError as exc:
            status = 401 if "session" in str(exc) else 403
            self._json(status, {"error": str(exc)})
        except (SchemaError, ValueError, TypeError) as exc:
            self._json(400, {"error": str(exc)})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if not parsed.path.startswith("/projects/"):
                self._json(404, {"error": "not found"})
                return
            project_id = parsed.path.split("/", 2)[2]
            deleted = self.store_ref.delete_project(project_id, self._cookie_token())
            self._json(200 if deleted else 404, {"deleted": deleted})
        except AuthError as exc:
            status = 401 if "session" in str(exc) else 403
            self._json(status, {"error": str(exc)})

    def _cookie_token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        cookie.load(raw)
        morsel = cookie.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        cookie: str | None = None,
        clear_cookie: bool = False,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header(
                "Set-Cookie",
                f"{COOKIE_NAME}={cookie}; HttpOnly; SameSite=Lax; Path=/",
            )
        if clear_cookie:
            self.send_header("Set-Cookie", f"{COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
        self.end_headers()
        self.wfile.write(body)
