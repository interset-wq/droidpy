"""Typed direct-call API for the qilv_core binding example.

The same SQLite data directory layout as ``service.py`` is used, but callers
talk to Python through generated Java methods instead of HTTP/JSON.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Callable, Optional

from .models import Track, TrackStatus


def _connect(data_dir: str) -> sqlite3.Connection:
    if not data_dir:
        raise ValueError("data_dir is required")
    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(directory / "typed.db"))
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE IF NOT EXISTS tracks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "title TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'pending', "
        "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    return connection


def _row_to_track(row: sqlite3.Row) -> Track:
    return Track(
        id=int(row["id"]),
        title=str(row["title"]),
        status=TrackStatus(str(row["status"])),
        created_at=str(row["created_at"]),
    )


def create_track(data_dir: str, title: str, status: TrackStatus = TrackStatus.ACTIVE) -> Track:
    if not title.strip():
        raise ValueError("title is required")
    with _connect(data_dir) as connection:
        cursor = connection.execute(
            "INSERT INTO tracks (title, status) VALUES (?, ?)", (title.strip(), status.value)
        )
        row = connection.execute(
            "SELECT id, title, status, created_at FROM tracks WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
    return _row_to_track(row)


def list_tracks(data_dir: str) -> list[Track]:
    with _connect(data_dir) as connection:
        rows = connection.execute(
            "SELECT id, title, status, created_at FROM tracks ORDER BY id"
        ).fetchall()
    return [_row_to_track(row) for row in rows]


def find_track(data_dir: str, track_id: int) -> Optional[Track]:
    with _connect(data_dir) as connection:
        row = connection.execute(
            "SELECT id, title, status, created_at FROM tracks WHERE id = ?", (track_id,)
        ).fetchone()
    return _row_to_track(row) if row is not None else None


def delete_track(data_dir: str, track_id: int) -> bool:
    with _connect(data_dir) as connection:
        cursor = connection.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
    return cursor.rowcount > 0


def count_by_status(data_dir: str) -> dict[str, int]:
    with _connect(data_dir) as connection:
        rows = connection.execute(
            "SELECT status, COUNT(*) AS total FROM tracks GROUP BY status ORDER BY status"
        ).fetchall()
    return {str(row["status"]): int(row["total"]) for row in rows}


def summarize_tracks(tracks: list[Track], weights: dict[str, int], prefix: Optional[str]) -> str:
    head = prefix if prefix is not None else "tracks"
    total = sum(weights.get(track.status.value, 1) for track in tracks)
    titles = ",".join(track.title for track in tracks)
    return f"{head}: {len(tracks)}/{total}:{titles}"


def run_with_progress(steps: int, on_progress: Callable[[int, str], None]) -> int:
    if steps < 0:
        raise ValueError("steps must be >= 0")
    for index in range(1, steps + 1):
        on_progress(index, f"step {index} of {steps}")
    return steps


def make_formatter(prefix: str) -> Callable[[str], str]:
    def format_value(value: str) -> str:
        return f"{prefix}{value}"

    return format_value


def echo_bytes(data: bytes) -> bytes:
    return data[::-1]


def fail_demo(kind: str) -> None:
    if kind == "value":
        raise ValueError("bad value")
    if kind == "type":
        raise TypeError("bad type")
    raise RuntimeError("boom")


class TrackStore:
    """Handle-style access to a typed SQLite track store."""

    def __init__(self, data_dir: str) -> None:
        if not data_dir:
            raise ValueError("data_dir is required")
        directory = Path(data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(directory / "typed.db"), check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE IF NOT EXISTS tracks ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'pending', "
            "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        self._connection = connection
        self._lock = threading.RLock()
        self._label = "store"

    def create_track(self, title: str, status: TrackStatus) -> Track:
        if not title.strip():
            raise ValueError("title is required")
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "INSERT INTO tracks (title, status) VALUES (?, ?)", (title.strip(), status.value)
            )
            row = self._connection.execute(
                "SELECT id, title, status, created_at FROM tracks WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return _row_to_track(row)

    def list_tracks(self) -> list[Track]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT id, title, status, created_at FROM tracks ORDER BY id"
            ).fetchall()
        return [_row_to_track(row) for row in rows]

    def find_track(self, track_id: int) -> Optional[Track]:
        with self._lock:
            row = self._connection.execute(
                "SELECT id, title, status, created_at FROM tracks WHERE id = ?", (track_id,)
            ).fetchone()
        return _row_to_track(row) if row is not None else None

    def delete_track(self, track_id: int) -> bool:
        with self._lock, self._connection:
            cursor = self._connection.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
        return cursor.rowcount > 0

    @property
    def count(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT COUNT(*) AS total FROM tracks").fetchone()
        return int(row["total"])

    @property
    def label(self) -> str:
        with self._lock:
            return self._label

    @label.setter
    def label(self, value: str) -> None:
        with self._lock:
            self._label = value

    def close(self) -> None:
        with self._lock:
            self._connection.close()
