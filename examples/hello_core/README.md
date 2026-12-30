# hello_core

Minimal pymobile example: a standard-library loopback HTTP service plus a
three-function typed Java API. Use it as the starting point for a new core.

## Build

```bash
PYTHONPATH=../.. python3 -m pymobile bind -p . --abis arm64-v8a
```

The generated AAR contains:

- `HelloCore`: loopback HTTP service bridge (`start`, `stop`, `version`);
- `HelloClient`: typed static methods `greet`, `echoBytes` and `failDemo`;
- `PymobileException`: Python exception type, message and traceback;
- extras enabled by `[android.extras]`: `PymobileFiles` +
  `PymobileFileProvider`, `PymobileMedia`, `PymobilePermissions`,
  `PymobileForegroundService` and recovery helpers. See
  [`docs/background-work.md`](../../docs/background-work.md).

## Python entry points

- `service.py`: `start(data_dir, token) -> port`, `stop()`, `version()`.
  `GET /health` is public; `GET/POST /api/v1/greetings` require
  `Authorization: Bearer <token>` and store greetings in memory.
- `api.py`: `greet(name) -> str`, `echo_bytes(data) -> bytes` and
  `fail_demo(kind)`.

`tests/android-consumer` drives both modes on device. See
[`docs/bindings.md`](../../docs/bindings.md) for the binding rules.
