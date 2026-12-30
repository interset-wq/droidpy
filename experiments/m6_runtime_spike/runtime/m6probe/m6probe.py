"""Self-test packaged as a pure-Python wheel for the M6.2 runtime spike."""

from __future__ import annotations


def selftest() -> str:
    import bz2
    import ctypes
    import hashlib
    import lzma
    import os
    import sqlite3
    import ssl
    import sys

    import orjson

    assert ssl.OPENSSL_VERSION
    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    conn = sqlite3.connect(":memory:")
    conn.execute("create table t(x integer)")
    conn.execute("insert into t values (1)")
    assert conn.execute("select x from t").fetchone()[0] == 1
    conn.close()

    libc = ctypes.CDLL("libc.so")
    libc.getpid.restype = ctypes.c_int
    assert libc.getpid() == os.getpid()

    assert lzma.decompress(lzma.compress(b"pymobile-lzma")) == b"pymobile-lzma"
    assert bz2.decompress(bz2.compress(b"pymobile-bz2")) == b"pymobile-bz2"
    assert hashlib.sha256(b"pymobile").hexdigest() == (
        "808e12b58b0ecab5f0872eac62bb59f560acb350954d1d29eb6e37aeacb65167"
    )
    assert orjson.loads(orjson.dumps({"ok": True}))["ok"] is True

    probe_path = getattr(sys.modules["m6probe"], "__file__", "")
    native_path = getattr(sys.modules["orjson.orjson"], "__file__", "")
    assert probe_path.endswith(".whl/m6probe.py") or ".whl" in probe_path, probe_path
    assert native_path.endswith(".so"), native_path
    return (
        "ok=True openssl=%s sqlite=%s lzma=%s bz2=%s ctypes=pid sha256=%s "
        "probe_wheel=%s native=%s"
        % (
            ssl.OPENSSL_VERSION,
            sqlite3.sqlite_version,
            "ok",
            "ok",
            hashlib.sha256(b"pymobile").hexdigest()[:12],
            probe_path.rsplit("/", 1)[-1],
            native_path.rsplit("/", 1)[-1],
        )
    )
