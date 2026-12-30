"""Minimal loopback HTTP service: health check, auth and greeting storage."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

VERSION = "0.1.0"

_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_greetings: list[dict] = []
_token = ""


class _Handler(BaseHTTPRequestHandler):
    server_version = "hello-core/" + VERSION

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        sys.stdout.write("%s - %s\n" % (self.address_string(), format % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization", "") == f"Bearer {_token}"

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            self._send_json(
                200,
                {"status": "ok", "version": VERSION, "python": sys.version.split()[0]},
            )
            return
        if path == "/api/v1/greetings":
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            with _lock:
                self._send_json(200, {"greetings": list(_greetings)})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/v1/greetings":
            self._send_json(404, {"error": "not found"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid json"})
            return
        name = str(payload.get("name", "")).strip() if isinstance(payload, dict) else ""
        if not name:
            self._send_json(400, {"error": "name is required"})
            return
        with _lock:
            greeting = {"id": len(_greetings) + 1, "message": f"Hello, {name}!"}
            _greetings.append(greeting)
        self._send_json(201, greeting)


def start(data_dir: str, token: str) -> int:
    """Start the loopback service and return its port."""
    global _server, _thread, _token
    with _lock:
        if _server is not None:
            return int(_server.server_address[1])
        if not data_dir:
            raise ValueError("data_dir is required")
        if not token:
            raise ValueError("token is required")
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        _greetings.clear()
        _token = token
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, name="hello-core", daemon=True)
        thread.start()
        _server = server
        _thread = thread
        return int(server.server_address[1])


def stop() -> None:
    """Stop the loopback service. Safe to call when already stopped."""
    global _server, _thread, _token
    with _lock:
        server, thread = _server, _thread
        _server = None
        _thread = None
        _token = ""
    if server is None:
        return
    server.shutdown()
    server.server_close()
    if thread is not None:
        thread.join(timeout=5)


def version() -> str:
    """Return the core version."""
    return VERSION
