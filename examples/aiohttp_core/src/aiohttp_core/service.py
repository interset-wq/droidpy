"""Self-test service core over aiohttp and its native dependencies."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

VERSION = "0.1.0"
PAYLOAD = b"aiohttp_core-zstandard-payload-" * 128

_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_token = ""


async def _probe_async() -> str:
    import aiohttp
    import frozenlist
    import multidict
    import propcache
    import zstandard
    import yarl
    from aiohttp import web

    app = web.Application()

    async def ping(request: web.Request) -> web.Response:
        if request.headers.get("X-Probe") != "yes":
            return web.Response(status=400, text="missing probe header")
        return web.Response(text="pong:" + request.query.get("name", ""))

    app.router.add_get("/ping", ping)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001
        base = yarl.URL.build(scheme="http", host="127.0.0.1", port=port)
        headers = multidict.CIMultiDict({"X-Probe": "yes"})
        async with aiohttp.ClientSession() as session:
            async with session.get(base / "ping", params={"name": "android"}, headers=headers) as response:
                body = await response.text()
                if response.status != 200 or body != "pong:android":
                    raise RuntimeError(f"aiohttp probe failed: {response.status} {body!r}")
    finally:
        await runner.cleanup()

    url = yarl.URL("https://example.com/a/b?x=1").with_query({"y": "2"})
    if url.host != "example.com" or url.query["y"] != "2":
        raise RuntimeError("yarl probe failed")
    frozen = frozenlist.FrozenList([1, 2, 3])
    if list(frozen) != [1, 2, 3]:
        raise RuntimeError("frozenlist probe failed")

    class _Probe:
        @propcache.cached_property
        def value(self) -> int:
            return 42

    if _Probe().value != 42:
        raise RuntimeError("propcache probe failed")

    compressed = zstandard.ZstdCompressor(level=3).compress(PAYLOAD)
    restored = zstandard.ZstdDecompressor().decompress(compressed)
    if restored != PAYLOAD or len(compressed) >= len(PAYLOAD):
        raise RuntimeError("zstandard probe failed")

    import cryptography
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    aes_key = AESGCM.generate_key(bit_length=128)
    aesgcm = AESGCM(aes_key)
    nonce = bytes(range(12))
    encrypted = aesgcm.encrypt(nonce, b"cryptography-android", b"aad")
    if aesgcm.decrypt(nonce, encrypted, b"aad") != b"cryptography-android":
        raise RuntimeError("cryptography AESGCM probe failed")
    digest = hashes.Hash(hashes.SHA256())
    digest.update(b"cryptography-android")
    if len(digest.finalize()) != 32:
        raise RuntimeError("cryptography SHA256 probe failed")
    private_key = Ed25519PrivateKey.generate()
    signature = private_key.sign(b"cryptography-android")
    private_key.public_key().verify(signature, b"cryptography-android")

    import cffi

    ffi = cffi.FFI()
    ffi.cdef(
        """
        int abs(int value);
        size_t strlen(const char *text);
        """
    )
    libc = ffi.dlopen("libc.so")
    if libc.abs(-7) != 7 or libc.strlen(b"android") != 7:
        raise RuntimeError("cffi probe failed")
    scratch = ffi.new("int[]", [3, 4, 5])
    if list(scratch) != [3, 4, 5]:
        raise RuntimeError("cffi allocation probe failed")

    return (
        "aiohttp=%s multidict=%s yarl=%s frozenlist=%s propcache=%s zstandard=%s cffi=%s cryptography=%s"
        % (
            aiohttp.__version__,
            multidict.__version__,
            yarl.__version__,
            frozenlist.__version__,
            propcache.__version__,
            zstandard.__version__,
            cffi.__version__,
            cryptography.__version__,
        )
    )


def probe() -> str:
    """Run the aiohttp/yarl/frozenlist/multidict/propcache/zstandard/cffi/cryptography checks."""
    return asyncio.run(_probe_async())


class _Handler(BaseHTTPRequestHandler):
    server_version = "aiohttp-core/" + VERSION

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        sys.stdout.write("%s - %s\n" % (self.address_string(), format % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            self._send_json(
                200,
                {"status": "ok", "version": VERSION, "python": sys.version.split()[0]},
            )
            return
        if path == "/api/v1/probe":
            if self.headers.get("Authorization", "") != f"Bearer {_token}":
                self._send_json(401, {"error": "unauthorized"})
                return
            try:
                self._send_json(200, {"result": probe()})
            except Exception as error:
                self._send_json(500, {"error": str(error)})
            return
        self._send_json(404, {"error": "not found"})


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
        thread = threading.Thread(target=server.serve_forever, name="aiohttp-core", daemon=True)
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
