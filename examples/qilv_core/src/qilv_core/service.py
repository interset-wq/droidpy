"""Local-first service core: loopback HTTP + SQLite, standard library only.

The exported API mirrors qilv's ``backend/mobile/core.go``:
``start(data_dir, token) -> port``, ``stop()`` and ``version()``.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

VERSION = "0.1.0"

_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_data_dir: Path | None = None
_token = ""


def _db_path() -> Path:
    assert _data_dir is not None
    return _data_dir / "library.db"


@contextmanager
def _db():
    connection = sqlite3.connect(_db_path())
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _init_db() -> None:
    with _db() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS tracks ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, "
            "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )


class _Handler(BaseHTTPRequestHandler):
    server_version = "qilv-core/" + VERSION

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
        if path == "/api/v1/tracks":
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            with _db() as connection:
                rows = connection.execute(
                    "SELECT id, title, created_at FROM tracks ORDER BY id"
                ).fetchall()
            self._send_json(200, {"tracks": [dict(row) for row in rows]})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/v1/tracks":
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
        title = str(payload.get("title", "")).strip() if isinstance(payload, dict) else ""
        if not title:
            self._send_json(400, {"error": "title is required"})
            return
        with _db() as connection:
            cursor = connection.execute("INSERT INTO tracks (title) VALUES (?)", (title,))
            row = connection.execute(
                "SELECT id, title, created_at FROM tracks WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        self._send_json(201, dict(row))


def start(data_dir: str, token: str) -> int:
    """Start the local service on an ephemeral loopback port and return the port."""
    global _server, _thread, _data_dir, _token
    with _lock:
        if _server is not None:
            return int(_server.server_address[1])
        if not data_dir:
            raise ValueError("data_dir is required")
        if not token:
            raise ValueError("token is required")
        directory = Path(data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        _data_dir = directory
        _token = token
        _init_db()
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, name="qilv-core", daemon=True)
        thread.start()
        _server = server
        _thread = thread
        return int(server.server_address[1])


def stop() -> None:
    """Stop the local service. Safe to call when already stopped."""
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
