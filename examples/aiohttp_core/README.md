# aiohttp_core

Self-test core for the bundled Android wheel index. It resolves `aiohttp
3.14.5`, `zstandard 0.26.0`, `cffi 2.1.1` and `cryptography 51.0.1` through
`[python] bundled_index = true` (with no local wheelhouse), plus their native
dependencies `multidict`, `yarl`, `frozenlist` and `propcache`.

The exported typed method `AiohttpClient.probe()` runs an in-process aiohttp
server and client round-trip, checks yarl URL building, frozenlist, propcache
and zstandard compression, exercises `cffi`, and checks AESGCM, SHA-256 and
Ed25519 through `cryptography`. It returns a version summary such as:

```text
aiohttp=3.14.5 multidict=7.3.0 yarl=1.25.1 frozenlist=1.8.0 propcache=0.5.4 zstandard=0.26.0 cffi=2.1.1 cryptography=51.0.1
```

The loopback service also exposes `/health` and bearer-protected
`/api/v1/probe`.

## Build

```bash
PYTHONPATH=. python3 -m droidpy preflight -p examples/aiohttp_core --abis arm64-v8a
PYTHONPATH=. python3 -m droidpy bind -p examples/aiohttp_core --abis arm64-v8a
```

The native wheels come from the bundled PEP 503 index
(`https://interset-wq.github.io/droidpy/simple/`); set
`DROIDPY_BUNDLED_INDEX_URL` to a local index directory for offline testing.

## Verified

Verified on 2026-12-31 with the 0.2.0-era runtime (CPython 3.14.8):

- `arm64-v8a` AAR 15,741,657 B; `tests/aiohttp-consumer` clean debug APK
  17,782,867 B on the Huawei DIO-AN00 (Android 12): probe PASS.
- `x86_64` AAR 15,875,846 B; clean debug APK 18,082,997 B on the `notes_test`
  emulator (API 36, software emulation): probe PASS.
- Probe output on both:
  `AIOHTTP_PROBE_RESULT: aiohttp=3.14.5 multidict=7.3.0 yarl=1.25.1
  frozenlist=1.8.0 propcache=0.5.4 zstandard=0.26.0 cffi=2.1.1
  cryptography=51.0.1`
  and `DROIDPY_TEST_RESULT: PASS`.

The eight native wheels (`aiohttp`, `frozenlist`, `multidict`, `propcache`,
`yarl`, `zstandard`, `cffi`, `cryptography`) were built from `recipes/` for
CPython 3.14 on both ABIs and accepted by `droidpy wheel verify`; `cffi` links
the static `libffi` library recipe and `cryptography` links the static
`openssl` library recipe. See [docs/wheel-recipes.md](../../docs/wheel-recipes.md).
