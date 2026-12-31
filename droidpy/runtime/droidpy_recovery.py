"""Durable job journal for droidpy cores.

Long-running jobs are recorded in a small JSON journal. ``recover()`` turns
jobs that were still active when the process died into explicit
``interrupted`` records so the app can surface them instead of losing them.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Iterable

DEFAULT_ACTIVE_STATES = (
    "queued",
    "running",
    "extracting",
    "downloading",
    "processing",
    "searching",
)


class JobJournal:
    """Thread-safe JSON journal keyed by job id."""

    def __init__(
        self,
        data_dir: str | Path,
        filename: str = "jobs.json",
        active_states: Iterable[str] = DEFAULT_ACTIVE_STATES,
    ) -> None:
        self.path = Path(data_dir) / filename
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._active_states = tuple(active_states)
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        entries = raw.get("jobs", []) if isinstance(raw, dict) else raw
        if not isinstance(entries, list):
            return
        for item in entries:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                self._jobs[item["id"]] = dict(item)

    def _save(self) -> None:
        payload = {"jobs": [dict(job) for job in self._jobs.values()]}
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        temp.replace(self.path)

    def begin(
        self,
        job_id: str,
        *,
        kind: str = "",
        payload: dict[str, Any] | None = None,
        state: str = "queued",
    ) -> dict[str, Any]:
        now = int(time.time())
        record: dict[str, Any] = {
            "id": job_id,
            "kind": kind,
            "state": state,
            "created_at": now,
            "updated_at": now,
        }
        if payload:
            record.update(payload)
            record["id"] = job_id
        with self._lock:
            self._jobs[job_id] = record
            self._save()
            return dict(record)

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            job.update(fields)
            job["updated_at"] = int(time.time())
            self._save()
            return dict(job)

    def finish(self, job_id: str, state: str = "finished", **fields: Any) -> dict[str, Any] | None:
        return self.update(job_id, state=state, **fields)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job is not None else None

    def all(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(job) for job in self._jobs.values()]

    def remove(self, job_id: str) -> bool:
        with self._lock:
            if job_id not in self._jobs:
                return False
            del self._jobs[job_id]
            self._save()
            return True

    def prune(self, keep: int = 80) -> None:
        with self._lock:
            if len(self._jobs) <= keep:
                return
            ordered = sorted(self._jobs.values(), key=lambda job: job.get("created_at", 0))
            for job in ordered[: max(0, len(ordered) - keep)]:
                self._jobs.pop(job["id"], None)
            self._save()

    def recover(self) -> list[dict[str, Any]]:
        """Mark unfinished jobs as interrupted and return those records."""
        interrupted: list[dict[str, Any]] = []
        now = int(time.time())
        with self._lock:
            for job in self._jobs.values():
                if job.get("state") in self._active_states:
                    job["state"] = "interrupted"
                    job["error"] = "Interrupted when the app process stopped"
                    job["updated_at"] = now
                    interrupted.append(dict(job))
            if interrupted:
                self._save()
        return interrupted
