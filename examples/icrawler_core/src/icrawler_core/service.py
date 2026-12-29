"""icrawler image search core: loopback HTTP API built on the standard library.

The exported Python API follows the pymobile service contract:
``start(data_dir, token) -> port``, ``stop()`` and ``version()``.
All ``/api/v1`` endpoints require ``Authorization: Bearer <token>``.

A search job runs icrawler's image crawler in a worker thread and keeps the
downloaded files in an ephemeral search directory. Saving an image copies it
into the persistent library (``library.json`` plus ``library/``).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse

VERSION = "0.1.0"
MAX_BODY_BYTES = 64 * 1024
MAX_QUERY_CHARS = 120
MAX_LIMIT = 60
DEFAULT_LIMIT = 24
ENGINES = ("bing", "baidu")
_ENGINE_CRAWLERS = {
    "bing": "BingImageCrawler",
    "baidu": "BaiduImageCrawler",
}
_MIME_BY_EXT = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
}
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

_lifecycle_lock = threading.Lock()
_state_lock = threading.RLock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_data_dir: Path | None = None
_search_dir: Path | None = None
_library_dir: Path | None = None
_token = ""

_jobs: dict[str, dict] = {}
_items: dict[str, dict] = {}
_item_seq = 0


class _UserError(Exception):
    """Invalid request input (HTTP 400)."""


class _NotFound(Exception):
    """Missing job, image or library item (HTTP 404)."""


def _icrawler():
    import icrawler  # imported lazily so host unit tests do not need icrawler
    import icrawler.builtin  # noqa: F401  (populates icrawler.builtin)

    return icrawler


def _icrawler_version() -> str:
    try:
        return str(_icrawler().__version__)
    except Exception:
        return ""


def _clean_error(exc: BaseException) -> str:
    text = _ANSI_RE.sub("", str(exc)).strip()
    text = " ".join(text.split())
    if len(text) > 400:
        text = text[:400].rstrip() + "..."
    return text or exc.__class__.__name__


def _validate_query(value: object) -> str:
    if not isinstance(value, str):
        raise _UserError("query is required")
    query = value.strip()
    if not query:
        raise _UserError("query is required")
    if len(query) > MAX_QUERY_CHARS:
        raise _UserError(f"query must be {MAX_QUERY_CHARS} characters or fewer")
    if any(ord(char) < 32 for char in query):
        raise _UserError("query must not contain control characters")
    return query


def _validate_engine(value: object) -> str:
    if value is None or value == "":
        return ENGINES[0]
    if not isinstance(value, str):
        raise _UserError("engine must be a string")
    engine = value.strip().lower()
    if engine not in ENGINES:
        raise _UserError(f"engine must be one of: {', '.join(ENGINES)}")
    return engine


def _validate_limit(value: object) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if isinstance(value, bool) or not isinstance(value, int):
        raise _UserError(f"limit must be an integer between 1 and {MAX_LIMIT}")
    if value < 1 or value > MAX_LIMIT:
        raise _UserError(f"limit must be an integer between 1 and {MAX_LIMIT}")
    return value


def _mime_for_ext(ext: str) -> str:
    return _MIME_BY_EXT.get(ext.lower(), "application/octet-stream")


def _ext_of(name: str) -> str:
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1].lower()


def _is_safe_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and "/" not in name
        and "\\" not in name
        and name not in (".", "..")
        and bool(_SAFE_NAME_RE.match(name))
    )


# --------------------------------------------------------------------------
# Library persistence


def _base_dir() -> Path:
    assert _data_dir is not None
    return _data_dir / "icrawler"


def _library_file() -> Path:
    assert _data_dir is not None
    return _data_dir / "icrawler" / "library.json"


def _job_dir(job_id: str) -> Path:
    assert _search_dir is not None
    return _search_dir / job_id


def _save_library_locked() -> None:
    payload = list(_items.values())
    path = _library_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _public_item(item: dict) -> dict:
    return {
        "id": item["id"],
        "name": item["name"],
        "title": item.get("title", ""),
        "query": item.get("query", ""),
        "engine": item.get("engine", ""),
        "width": item.get("width"),
        "height": item.get("height"),
        "bytes": item.get("bytes", 0),
        "ext": item.get("ext", ""),
        "mime": item.get("mime", "application/octet-stream"),
        "created_at": item.get("created_at", 0),
    }


def _load_library() -> None:
    global _item_seq
    assert _library_dir is not None
    path = _library_file()
    if not path.is_file():
        return
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(entries, list):
        return
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item_id = entry.get("id")
        name = entry.get("name")
        if not isinstance(item_id, str) or not item_id or not _is_safe_name(name):
            continue
        target = _library_dir / name
        if not target.is_file():
            continue
        ext = _ext_of(name)
        seq = entry.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            seq = 0
        _item_seq = max(_item_seq, seq)
        entry = {
            "id": item_id,
            "name": name,
            "title": str(entry.get("title") or entry.get("query") or ""),
            "query": str(entry.get("query") or ""),
            "engine": str(entry.get("engine") or ""),
            "width": entry.get("width") if isinstance(entry.get("width"), int) else None,
            "height": entry.get("height") if isinstance(entry.get("height"), int) else None,
            "bytes": target.stat().st_size,
            "ext": ext,
            "mime": _mime_for_ext(ext),
            "origin": str(entry.get("origin") or ""),
            "created_at": int(entry.get("created_at") or 0),
            "seq": seq,
        }
        _items[item_id] = entry


# --------------------------------------------------------------------------
# Search jobs


def _public_image(image: dict) -> dict:
    return {
        "index": image["index"],
        "name": image["name"],
        "width": image.get("width"),
        "height": image.get("height"),
        "bytes": image.get("bytes", 0),
        "saved": bool(image.get("saved")),
    }


def _public_job(job: dict) -> dict:
    return {
        "id": job["id"],
        "query": job["query"],
        "engine": job["engine"],
        "limit": job["limit"],
        "state": job["state"],
        "found": len(job["images"]),
        "images": [_public_image(image) for image in job["images"]],
        "error": job.get("error"),
        "created_at": job.get("created_at", 0),
        "updated_at": job.get("updated_at", 0),
        "finished_at": job.get("finished_at"),
    }


def _get_job(job_id: str) -> dict | None:
    with _state_lock:
        job = _jobs.get(job_id)
        return _public_job(job) if job is not None else None


class _Tracker:
    """Bridge between an icrawler downloader and one search job."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self._crawler = None

    def attach(self, crawler) -> None:
        self._crawler = crawler

    def is_cancelled(self) -> bool:
        with _state_lock:
            job = _jobs.get(self.job_id)
            # A job that already collected ``limit`` images is finished; telling
            # the crawler to stop lets its worker threads wind down early.
            stop = job is None or bool(job.get("cancel")) or job["state"] == "finished"
        if stop and self._crawler is not None:
            try:
                self._crawler.signal.set(reach_max_num=True)
            except Exception:
                pass
        return stop

    def on_file(self, filename: object, size: object, file_url: object) -> None:
        if not isinstance(filename, str):
            return
        name = Path(filename).name
        if name != filename or not _is_safe_name(name):
            return
        try:
            file_bytes = (_job_dir(self.job_id) / name).stat().st_size
        except OSError:
            return
        width = height = None
        if isinstance(size, (tuple, list)) and len(size) == 2:
            try:
                width, height = int(size[0]), int(size[1])
            except (TypeError, ValueError):
                width = height = None
        with _state_lock:
            job = _jobs.get(self.job_id)
            if job is None:
                return
            if any(image["name"] == name for image in job["images"]):
                return
            if job.get("cancel") or job["state"] != "searching":
                # A late file from a crawler that is still winding down: it is
                # not part of the job snapshot, so do not leave it on disk.
                if job["state"] in ("finished", "cancelled"):
                    try:
                        (_job_dir(self.job_id) / name).unlink(missing_ok=True)
                    except OSError:
                        pass
                return
            job["images"].append(
                {
                    "index": len(job["images"]) + 1,
                    "name": name,
                    "ext": _ext_of(name),
                    "width": width,
                    "height": height,
                    "bytes": file_bytes,
                    "source_url": str(file_url or ""),
                    "saved": False,
                }
            )
            job["found"] = len(job["images"])
            now = int(time.time())
            job["updated_at"] = now
            if job["limit"] > 0 and len(job["images"]) >= job["limit"]:
                # All requested images have arrived. Finish now instead of
                # waiting for slow image hosts to time out in icrawler's
                # downloader threads.
                job["state"] = "finished"
                job["finished_at"] = now


def _tracking_downloader_class(icrawler):
    """Return an ImageDownloader subclass that reports files and honours cancel."""

    base = icrawler.ImageDownloader

    class TrackingDownloader(base):
        def __init__(self, *args, tracker=None, **kwargs):
            super().__init__(*args, **kwargs)
            self.tracker = tracker

        def start(self, *args, **kwargs):
            # Keep failed image hosts from stalling a search for minutes.
            kwargs.setdefault("req_timeout", 8)
            kwargs.setdefault("max_retry", 2)
            return super().start(*args, **kwargs)

        def reach_max_num(self):
            if self.tracker is not None and self.tracker.is_cancelled():
                self.signal.set(reach_max_num=True)
                return True
            return super().reach_max_num()

        def download(self, *args, **kwargs):
            if self.tracker is not None and self.tracker.is_cancelled():
                self.signal.set(reach_max_num=True)
                return None
            return super().download(*args, **kwargs)

        def process_meta(self, task):
            if (
                self.tracker is not None
                and not self.tracker.is_cancelled()
                and task.get("success")
                and task.get("filename")
            ):
                self.tracker.on_file(
                    task["filename"],
                    task.get("img_size"),
                    task.get("file_url"),
                )
            return super().process_meta(task)

    return TrackingDownloader


def _finish_job(job_id: str, state: str, error: str | None = None) -> None:
    now = int(time.time())
    with _state_lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        if job.get("cancel") or job["state"] == "cancelled":
            job["state"] = "cancelled"
        elif job["state"] == "finished":
            # Already completed (for example as soon as the requested number
            # of images arrived) or finished earlier by the worker thread.
            pass
        else:
            job["state"] = state
            if error is not None:
                job["error"] = error
        if job.get("finished_at") is None:
            job["finished_at"] = now
        job["updated_at"] = now


def _run_search(job_id: str, query: str, engine: str, limit: int) -> None:
    try:
        icrawler = _icrawler()
        downloader_cls = _tracking_downloader_class(icrawler)
        crawler_cls = getattr(icrawler.builtin, _ENGINE_CRAWLERS[engine])
        tracker = _Tracker(job_id)
        job_dir = _job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        crawler = crawler_cls(
            downloader_cls=downloader_cls,
            downloader_threads=4,
            storage={"root_dir": str(job_dir)},
            log_level=logging.ERROR,
            extra_downloader_args={"tracker": tracker},
        )
        tracker.attach(crawler)
        with _state_lock:
            job = _jobs.get(job_id)
            if job is None:
                return
            if job.get("cancel"):
                job["state"] = "cancelled"
                job["finished_at"] = int(time.time())
                job["updated_at"] = job["finished_at"]
                return
            job["state"] = "searching"
            job["updated_at"] = int(time.time())
        crawler.crawl(keyword=query, max_num=limit)
    except Exception as exc:
        _finish_job(job_id, "error", _clean_error(exc))
        return
    _finish_job(job_id, "finished")


def _cancel_active_jobs() -> list[str]:
    now = int(time.time())
    cancelled: list[str] = []
    with _state_lock:
        for job in _jobs.values():
            if job["state"] in ("queued", "searching"):
                job["cancel"] = True
                job["state"] = "cancelled"
                job["finished_at"] = now
                job["updated_at"] = now
                cancelled.append(job["id"])
    return cancelled


def _cleanup_search_dirs(keep: set[str]) -> None:
    if _search_dir is None or not _search_dir.is_dir():
        return
    for entry in _search_dir.iterdir():
        if entry.name in keep or not entry.is_dir():
            continue
        shutil.rmtree(entry, ignore_errors=True)


def _create_search(query: str, engine: str, limit: int) -> str:
    _cancel_active_jobs()
    job_id = uuid.uuid4().hex[:12]
    now = int(time.time())
    with _state_lock:
        _jobs[job_id] = {
            "id": job_id,
            "query": query,
            "engine": engine,
            "limit": limit,
            "state": "queued",
            "images": [],
            "found": 0,
            "error": None,
            "cancel": False,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
        }
        # Keep memory bounded: forget the oldest finished search jobs.
        if len(_jobs) > 40:
            for old_id in sorted(_jobs, key=lambda key: _jobs[key].get("created_at", 0)):
                if _jobs[old_id]["state"] not in ("queued", "searching") and old_id != job_id:
                    _jobs.pop(old_id, None)
                if len(_jobs) <= 30:
                    break
    _cleanup_search_dirs({job_id})
    worker = threading.Thread(
        target=_run_search,
        args=(job_id, query, engine, limit),
        name=f"icrawler-search-{job_id}",
        daemon=True,
    )
    worker.start()
    return job_id


def _cancel_search(job_id: str) -> dict:
    now = int(time.time())
    with _state_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise _NotFound("search not found")
        if job["state"] in ("queued", "searching"):
            job["cancel"] = True
            job["state"] = "cancelled"
            job["finished_at"] = now
            job["updated_at"] = now
        elif job["state"] == "finished":
            # A finished job has nothing left to cancel.
            pass
        return _public_job(job)


def _search_image_path(job_id: str, index: int) -> tuple[Path, str]:
    with _state_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise _NotFound("search not found")
        if index < 1 or index > len(job["images"]):
            raise _NotFound("image not found")
        image = job["images"][index - 1]
        name = image["name"]
        ext = image.get("ext") or _ext_of(name)
    path = _job_dir(job_id) / name
    if not path.is_file():
        raise _NotFound("image is no longer on disk")
    return path, _mime_for_ext(ext)


# --------------------------------------------------------------------------
# Library operations


def _save_from_search(job_id: str, index: int) -> tuple[dict, bool]:
    global _item_seq
    assert _library_dir is not None
    with _state_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise _NotFound("search not found")
        if index < 1 or index > len(job["images"]):
            raise _NotFound("image not found")
        image = job["images"][index - 1]
        origin = f"{job_id}:{image['name']}"
        for existing in _items.values():
            if existing.get("origin") == origin:
                image["saved"] = True
                return _public_item(existing), False
        source = _job_dir(job_id) / image["name"]
        if not source.is_file():
            raise _NotFound("image file is no longer on disk")
        item_id = uuid.uuid4().hex[:12]
        ext = image.get("ext") or _ext_of(image["name"])
        name = f"{item_id}.{ext}" if ext else item_id
        target = _library_dir / name
        _library_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        _item_seq += 1
        item = {
            "id": item_id,
            "name": name,
            "title": job["query"],
            "query": job["query"],
            "engine": job["engine"],
            "width": image.get("width"),
            "height": image.get("height"),
            "bytes": target.stat().st_size,
            "ext": ext,
            "mime": _mime_for_ext(ext),
            "origin": origin,
            "created_at": int(time.time()),
            "seq": _item_seq,
        }
        _items[item_id] = item
        image["saved"] = True
        _save_library_locked()
        return _public_item(item), True


def _delete_item(item_id: str) -> bool:
    assert _library_dir is not None
    with _state_lock:
        item = _items.pop(item_id, None)
        if item is None:
            return False
        _save_library_locked()
        origin = item.get("origin") or ""
        if origin:
            for job in _jobs.values():
                for image in job["images"]:
                    if f"{job['id']}:{image['name']}" == origin:
                        image["saved"] = False
    try:
        (_library_dir / item["name"]).unlink(missing_ok=True)
    except OSError:
        pass
    return True


# --------------------------------------------------------------------------
# HTTP server


class _Handler(BaseHTTPRequestHandler):
    server_version = "icrawler-core/" + VERSION

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        sys.stdout.write("%s - %s\n" % (self.address_string(), format % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self) -> bool:
        return self.headers.get("Authorization", "") == f"Bearer {_token}"

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError as exc:
            raise _UserError("invalid Content-Length") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise _UserError("request body is too large")
        if length == 0:
            return {}
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError) as exc:
            raise _UserError("invalid JSON body") from exc
        if not isinstance(payload, dict):
            raise _UserError("JSON body must be an object")
        return payload

    def _require_auth(self) -> bool:
        if self._authorized():
            return True
        self._send_json(401, {"error": "unauthorized"})
        return False

    def _send_image(self, path: Path, mime: str, filename: str) -> None:
        try:
            size = path.stat().st_size
            handle = path.open("rb")
        except OSError:
            self._send_json(404, {"error": "image is no longer on disk"})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            if filename:
                self.send_header(
                    "Content-Disposition",
                    f"inline; filename*=UTF-8''{quote(filename)}",
                )
            self.end_headers()
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            handle.close()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            with _state_lock:
                library_count = len(_items)
            self._send_json(
                200,
                {
                    "status": "ok",
                    "version": VERSION,
                    "python": sys.version.split()[0],
                    "icrawler": _icrawler_version(),
                    "engines": list(ENGINES),
                    "max_limit": MAX_LIMIT,
                    "library_count": library_count,
                },
            )
            return
        if not path.startswith("/api/v1/"):
            self._send_json(404, {"error": "not found"})
            return
        if not self._require_auth():
            return

        if path == "/api/v1/library":
            with _state_lock:
                items = sorted(
                    _items.values(),
                    key=lambda item: (item.get("created_at", 0), item.get("seq", 0)),
                    reverse=True,
                )
                payload = [_public_item(item) for item in items]
            self._send_json(200, {"items": payload})
            return

        if path.startswith("/api/v1/library/"):
            rest = path[len("/api/v1/library/"):]
            if rest.endswith("/content"):
                item_id = rest[: -len("/content")]
                with _state_lock:
                    item = _items.get(item_id)
                    entry = dict(item) if item is not None else None
                if entry is None:
                    self._send_json(404, {"error": "image not found"})
                    return
                assert _library_dir is not None
                self._send_image(
                    _library_dir / entry["name"],
                    entry.get("mime") or "application/octet-stream",
                    entry["name"],
                )
                return

        if path.startswith("/api/v1/search/"):
            rest = path[len("/api/v1/search/"):]
            if "/images/" in rest:
                job_id, _, raw_index = rest.partition("/images/")
                if raw_index.endswith("/content"):
                    raw_index = raw_index[: -len("/content")]
                try:
                    index = int(raw_index)
                except ValueError:
                    self._send_json(404, {"error": "image not found"})
                    return
                try:
                    image_path, mime = _search_image_path(job_id, index)
                except _NotFound as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_image(image_path, mime, image_path.name)
                return
            job = _get_job(rest)
            if job is None:
                self._send_json(404, {"error": "search not found"})
                return
            self._send_json(200, {"job": job})
            return

        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not path.startswith("/api/v1/"):
            self._send_json(404, {"error": "not found"})
            return
        if not self._require_auth():
            return

        if path == "/api/v1/search":
            try:
                payload = self._read_json()
                query = _validate_query(payload.get("query"))
                engine = _validate_engine(payload.get("engine"))
                limit = _validate_limit(payload.get("limit"))
            except _UserError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            job_id = _create_search(query, engine, limit)
            with _state_lock:
                job = _public_job(_jobs[job_id])
            self._send_json(202, {"job": job})
            return

        if path.startswith("/api/v1/search/") and path.endswith("/cancel"):
            job_id = path[len("/api/v1/search/"): -len("/cancel")]
            try:
                job = _cancel_search(job_id)
            except _NotFound as exc:
                self._send_json(404, {"error": str(exc)})
                return
            self._send_json(200, {"job": job})
            return

        if path == "/api/v1/library":
            try:
                payload = self._read_json()
                job_id = payload.get("job_id")
                index = payload.get("index")
                if not isinstance(job_id, str) or not job_id:
                    raise _UserError("job_id is required")
                if isinstance(index, bool) or not isinstance(index, int):
                    raise _UserError("index must be an integer")
                item, created = _save_from_search(job_id, index)
            except _UserError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except _NotFound as exc:
                self._send_json(404, {"error": str(exc)})
                return
            self._send_json(201 if created else 200, {"item": item, "created": created})
            return

        self._send_json(404, {"error": "not found"})

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not path.startswith("/api/v1/"):
            self._send_json(404, {"error": "not found"})
            return
        if not self._require_auth():
            return
        if path.startswith("/api/v1/library/"):
            item_id = path[len("/api/v1/library/"):]
            if _delete_item(item_id):
                self._send_json(200, {"deleted": item_id})
            else:
                self._send_json(404, {"error": "image not found"})
            return
        self._send_json(404, {"error": "not found"})


# --------------------------------------------------------------------------
# Service lifecycle


def start(data_dir: str, token: str) -> int:
    """Start the loopback service and return its ephemeral port."""
    global _server, _thread, _data_dir, _search_dir, _library_dir, _token
    global _item_seq
    with _lifecycle_lock:
        if _server is not None:
            return int(_server.server_address[1])
        if not data_dir:
            raise ValueError("data_dir is required")
        if not token:
            raise ValueError("token is required")
        directory = Path(data_dir)
        base = directory / "icrawler"
        search = base / "search"
        library = base / "library"
        search.mkdir(parents=True, exist_ok=True)
        library.mkdir(parents=True, exist_ok=True)
        _data_dir = directory
        _search_dir = search
        _library_dir = library
        _token = token
        with _state_lock:
            _jobs.clear()
            _items.clear()
            _item_seq = 0
            _load_library()
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, name="icrawler-core", daemon=True)
        thread.start()
        _server = server
        _thread = thread
        return int(server.server_address[1])


def stop() -> None:
    """Stop the loopback service. Safe to call when already stopped."""
    global _server, _thread, _token
    with _lifecycle_lock:
        server, thread = _server, _thread
        _server = None
        _thread = None
        _token = ""
    _cancel_active_jobs()
    if server is None:
        return
    server.shutdown()
    server.server_close()
    if thread is not None:
        thread.join(timeout=5)


def version() -> str:
    """Return the core version."""
    return VERSION
