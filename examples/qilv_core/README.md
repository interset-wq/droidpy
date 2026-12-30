# qilv_core

Acceptance example for pymobile: a pure-Python (`http.server` + `sqlite3`)
core with the qilv-style service contract and a typed direct-call API.

## Build

```bash
PYTHONPATH=../.. python3 -m pymobile bind -p . --abis x86_64
```

The generated AAR contains:

- `QilvCore`: the loopback HTTP service bridge (`start`, `stop`, `version`);
- `QilvClient`: typed static methods for the exports in `[bind]`;
- `Track`, `TrackStatus`: dataclass and enum types used by the typed API;
- `TrackStore`: a class handle implementing `AutoCloseable`;
- `OnProgressCallback`, `MakeFormatterCallback`: generated callback interfaces;
- `PymobileException`: exception carrying the Python type, message and trimmed
  traceback;
- lifecycle/native helpers enabled by `[android.extras]`: `PymobileFiles` +
  `PymobileFileProvider`, `PymobileMedia`, `PymobilePermissions` and
  `PymobileForegroundService`. See
  [`docs/background-work.md`](../../docs/background-work.md).

## Python entry points

`src/qilv_core/service.py` keeps the original HTTP + SQLite service used by
`examples/qilv_core` consumers and host tests. `src/qilv_core/api.py` exposes
the same track store directly through typed functions and `TrackStore`:
`create_track`, `list_tracks`, `find_track`, `delete_track`,
`count_by_status`, `summarize_tracks`, `run_with_progress`, `make_formatter`,
`echo_bytes`, `fail_demo` and the `TrackStore` class.

`tests/android-consumer` drives both modes on device: HTTP service checks plus
typed list/create/find/delete, callbacks, async futures, exception mapping and
class handle lifecycle. See [`docs/bindings.md`](../../docs/bindings.md) for the
binding rules.
