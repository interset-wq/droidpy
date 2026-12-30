"""FastAPI acceptance probe: same service contract, implemented with FastAPI."""
import os
import socket
import sqlite3
import sys
import threading
import time
from typing import Optional

import orjson
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

VERSION = "0.1.0"
_lock = threading.Lock()
_server = None
_thread = None
_sock = None
_port = 0


class TrackIn(BaseModel):
    title: str


def _connect(data_dir):
    connection = sqlite3.connect(os.path.join(data_dir, "library.db"))
    connection.row_factory = sqlite3.Row
    return connection


def _init_db(data_dir):
    connection = _connect(data_dir)
    try:
        with connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS tracks ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "title TEXT NOT NULL, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
    finally:
        connection.close()


def build_app(token, data_dir):
    app = FastAPI(title="fastapi-v2", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)

    def require_token(authorization: Optional[str] = Header(default=None)):
        if authorization != "Bearer " + token:
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "version": VERSION,
            "python": sys.version.split()[0],
            "orjson": orjson.__version__,
        }

    @app.get("/api/v1/tracks")
    def list_tracks(_: None = Depends(require_token)):
        connection = _connect(data_dir)
        try:
            rows = connection.execute(
                "SELECT id, title, created_at FROM tracks ORDER BY id"
            ).fetchall()
            return {"tracks": [dict(row) for row in rows]}
        finally:
            connection.close()

    @app.post("/api/v1/tracks", status_code=201)
    def create_track(payload: TrackIn, _: None = Depends(require_token)):
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="title is required")
        connection = _connect(data_dir)
        try:
            with connection:
                cursor = connection.execute("INSERT INTO tracks (title) VALUES (?)", (title,))
                row = connection.execute(
                    "SELECT id, title, created_at FROM tracks WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()
            return dict(row)
        finally:
            connection.close()

    return app


def start(data_dir: str, token: str) -> int:
    global _server, _thread, _sock, _port
    with _lock:
        if _server is not None:
            return _port
        if not data_dir or not token:
            raise ValueError("data_dir and token are required")
        os.makedirs(data_dir, exist_ok=True)
        _init_db(data_dir)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        config = uvicorn.Config(build_app(token, data_dir), log_level="info", access_log=True, lifespan="off")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        deadline = time.time() + 15
        while not server.started:
            if time.time() > deadline:
                raise RuntimeError("uvicorn did not start")
            time.sleep(0.02)
        _server, _thread, _sock, _port = server, thread, sock, port
        return port


def stop() -> None:
    global _server, _thread, _sock
    with _lock:
        server, thread, sock = _server, _thread, _sock
        _server = _thread = _sock = None
    if server is None:
        return
    server.should_exit = True
    if thread is not None:
        thread.join(timeout=10)
    if sock is not None:
        sock.close()


def version() -> str:
    return VERSION
