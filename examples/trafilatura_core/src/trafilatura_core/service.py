"""trafilatura article extraction core: loopback HTTP API and Python API.

The exported Python API follows the pymobile service contract:
``start(data_dir, token) -> port``, ``stop()`` and ``version()``.
All ``/api/v1`` endpoints require ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import json
import sys
import threading
from configparser import ConfigParser
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import urlparse

from .models import Article

VERSION = "0.1.0"
MAX_URL_CHARS = 2048
MAX_HTML_CHARS = 5_000_000
MAX_BODY_BYTES = 1024 * 1024

_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_token = ""


class _Handler(BaseHTTPRequestHandler):
    server_version = "trafilatura-core/" + VERSION

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        sys.stdout.write("%s - %s\n" % (self.address_string(), format % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization", "") == f"Bearer {_token}"

    def do_GET(self) -> None:  # noqa: N802
        if urlparse(self.path).path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "version": VERSION,
                    "python": sys.version.split()[0],
                    "trafilatura": _trafilatura_version(),
                },
            )
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/v1/extract":
            self._send_json(404, {"error": "not found"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("request body is too large")
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid json"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "json body must be an object"})
            return
        try:
            if "html" in payload:
                url = payload.get("url", "")
                if not isinstance(url, str):
                    raise ValueError("url must be a string")
                html = payload.get("html")
                if not isinstance(html, str):
                    raise ValueError("html must be a string")
                article = extract_html(html, url)
            elif "url" in payload:
                article = extract(payload["url"])
            else:
                raise ValueError("url or html is required")
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        except Exception as error:  # network or extraction failure
            self._send_json(422, {"error": str(error)})
            return
        self._send_json(200, {"article": _article_dict(article)})


def _trafilatura():
    import trafilatura  # imported lazily so host tests do not need it

    return trafilatura


def _trafilatura_version() -> str:
    try:
        return str(_trafilatura().__version__)
    except Exception:
        return ""


@lru_cache(maxsize=1)
def _trafilatura_config() -> ConfigParser | None:
    """Load trafilatura's settings.cfg from a zipped pure-Python wheel.

    The pymobile runtime imports pure wheels directly from .whl archives on
    sys.path. trafilatura's import-time ``config.read(Path(__file__).parent /
    "settings.cfg")`` cannot open a path inside a zip, so pass a ConfigParser
    built with importlib.resources explicitly to extract()/fetch_url().
    """
    try:
        text = resources.files("trafilatura").joinpath("settings.cfg").read_text(
            encoding="utf-8"
        )
    except Exception:
        return None
    config = ConfigParser()
    config.read_string(text)
    if not config.has_option("DEFAULT", "MIN_EXTRACTED_SIZE"):
        return None
    return config


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _string_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    result: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def _article_dict(article: Article) -> dict:
    return {
        "url": article.url,
        "title": article.title,
        "author": article.author,
        "date": article.date,
        "sitename": article.sitename,
        "excerpt": article.excerpt,
        "language": article.language,
        "tags": list(article.tags),
        "text": article.text,
        "char_count": len(article.text),
    }


def _validate_url(value: object, *, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise ValueError("url must be a string")
    url = value.strip()
    if not url:
        if required:
            raise ValueError("url is required")
        return ""
    if len(url) > MAX_URL_CHARS:
        raise ValueError("url is too long")
    if any(ord(ch) < 32 for ch in url):
        raise ValueError("url contains control characters")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url must start with http:// or https://")
    return url


def _validate_html(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("html is required")
    if len(value) > MAX_HTML_CHARS:
        raise ValueError("html is too large")
    return value


def _extract_document(html: str, url: str | None) -> Article:
    trafilatura = _trafilatura()
    options = {
        "url": url,
        "output_format": "markdown",
        "include_comments": False,
        "include_tables": True,
        "include_images": False,
        "include_links": False,
        "favor_recall": False,
    }
    config = _trafilatura_config()
    if config is not None:
        options["config"] = config
    try:
        text = trafilatura.extract(html, **options)
    except Exception as error:
        raise RuntimeError(f"extraction failed: {error}") from error
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("no main article text could be extracted")
    metadata = None
    try:
        metadata = trafilatura.extract_metadata(html, default_url=url)
    except Exception:
        metadata = None
    title = _optional_text(getattr(metadata, "title", None)) or ""
    return Article(
        url=_optional_text(getattr(metadata, "url", None)) or url or "",
        title=title,
        author=_optional_text(getattr(metadata, "author", None)),
        date=_optional_text(getattr(metadata, "date", None)),
        sitename=_optional_text(getattr(metadata, "sitename", None)),
        excerpt=_optional_text(getattr(metadata, "description", None)),
        language=_optional_text(getattr(metadata, "language", None)),
        tags=_string_list(getattr(metadata, "tags", None)),
        text=text.strip(),
    )


def extract_html(html: str, url: str) -> Article:
    """Extract the main article text and metadata from an HTML string."""
    clean_html = _validate_html(html)
    base_url = _validate_url(url, required=False)
    return _extract_document(clean_html, base_url or None)


def extract(url: str) -> Article:
    """Download a URL with trafilatura and extract its main article."""
    clean_url = _validate_url(url)
    trafilatura = _trafilatura()
    config = _trafilatura_config()
    try:
        if config is not None:
            html = trafilatura.fetch_url(clean_url, config=config)
        else:
            html = trafilatura.fetch_url(clean_url)
    except Exception as error:
        raise RuntimeError(f"could not download the page: {error}") from error
    if not isinstance(html, str) or not html.strip():
        raise RuntimeError("could not download the page or the response was too small")
    return _extract_document(html, clean_url)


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
        _token = token
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        thread = threading.Thread(
            target=server.serve_forever, name="trafilatura-core", daemon=True
        )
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
