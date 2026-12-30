# Python-to-Java platform layer

Status: implemented and wired into the production `runtime = "pymobile"`
backend in M6.5. Verified on the `arm64-v8a` Huawei DIO-AN00 (Android 12) and
the `x86_64` `notes_test` emulator (API 36).

With the self-hosted runtime there is no general Java bridge. Instead pymobile
exposes a small curated `pymobile_android` Python module backed by
`io.github.intersetwq.pymobile.runtime.PymobilePlatform`.

## Decision: in-house JNI wrapper, not vendored pyjnius

Chosen: a small in-house JNI wrapper compiled into `libpymobile_bridge.so`
and registered as the built-in Python module `pymobile_android`.

- The platform needs a fixed set of operations (context/dirs, connectivity,
  notifications, foreground service, file sharing, MediaStore, runtime
  permissions). Java-to-Python typed calls already go through generated
  bindings; Python-to-Java access does not need arbitrary Java classes.
- C calls fixed `PymobilePlatform` static methods with method IDs cached at
  platform initialization. There is no Java reflection, no Java object
  proxy/GC layer, and no extra native dependency.
- Vendored `pyjnius` (MIT) was rejected: it would add a Cython / CPython /
  NDK build dependency, a much larger reflective surface, and Java object
  lifecycle machinery for capability the cores do not use. If a future core
  needs arbitrary Java APIs, that can be revisited as an explicit opt-in
  bridge rather than the default runtime.
- Trade-off: a new platform operation requires edits in `PymobilePlatform`
  (Java), `pymobile_platform.c` (JNI), and this module's docs. That keeps the
  runtime auditable and small: the arm64 spike AAR grew by about 52 KB in
  M6.4 (to 9,948,244 B) and the production `qilv_core` arm64 AAR is 9.0 MB
  (9,449,346 B) with the typed bridge, extras and platform layer included.

## Python API (`import pymobile_android`)

| Area | Functions |
| --- | --- |
| Context | `package_name() -> str`, `files_dir() -> str`, `cache_dir() -> str`, `sdk_int() -> int` |
| Connectivity | `is_network_connected() -> bool` |
| Notifications | `notifications_enabled() -> bool`, `notify(title, text) -> bool`, `cancel_notification() -> None` |
| Permissions | `has_permission(permission) -> bool`, `request_permission(permission, callback) -> bool` |
| Foreground service | `start_foreground(job_id, title, text) -> bool`, `update_foreground(job_id, title, text) -> bool`, `stop_foreground() -> None`, `is_foreground_running() -> bool`, `cancel_foreground() -> bool`, `set_foreground_cancel_listener(callback_or_none) -> None` |
| Files | `content_uri(path) -> str`, `open_file(path, mime=None) -> bool`, `share_file(path, mime=None, title=None) -> bool` |
| MediaStore | `save_to_gallery(path, display_name=None, mime=None, album=None) -> str` |

Semantics:

- `request_permission` invokes `callback(permission, granted,
  permanently_denied)`; already-granted permissions call back synchronously.
  An app forwards `Activity.onRequestPermissionsResult` to
  `PymobilePlatform.handlePermissionResult(activity, requestCode,
  permissions, grantResults)` and must make an Activity current with
  `PymobilePlatform.setActivity(activity)` (or initialize with an Activity).
- Foreground service uses the runtime `PymobilePlatformService` data-sync
  service. The cancel listener runs on the service/main thread through a
  native callback under the GIL. Android 12+ background-start restrictions
  still apply: start it while the app has a foreground activity or another
  allowed exemption.
- File functions accept only regular files under `filesDir` or `cacheDir`
  and validate canonical paths. Content URIs use the runtime
  `PymobileFileProvider` with authority
  `<applicationId>.pymobile.runtime.files`.
- `save_to_gallery` uses scoped MediaStore on API 29+ and returns the
  content URI string; the API 24-28 legacy path needs
  `WRITE_EXTERNAL_STORAGE` and is not device verified.
- Java exceptions map to Python: `IllegalArgumentException` -> `ValueError`,
  `IOException` -> `OSError`, other Java exceptions -> `RuntimeError`.
  Optional string arguments may be omitted or `None`.
- Python-to-Java strings are converted as UTF-16, so non-BMP characters
  (for example emoji in notification titles) round-trip.

## Manifest and initialization

The runtime sources merged into a self-contained or runtime AAR declare:

- `INTERNET`, `ACCESS_NETWORK_STATE`, `FOREGROUND_SERVICE`,
  `FOREGROUND_SERVICE_DATA_SYNC`, `POST_NOTIFICATIONS`, and
  `WRITE_EXTERNAL_STORAGE` with `maxSdkVersion="28"`;
- `PymobileFileProvider` (`exported=false`, `grantUriPermissions=true`)
  with authority `${applicationId}.pymobile.runtime.files`;
- `PymobilePlatformService` (`exported=false`,
  `foregroundServiceType="dataSync"`).

`PymobileBridge.initialize(context)` installs the stdlib payload, starts
Python, then calls `PymobilePlatform.initialize(context)`; Python calls before
initialization raise `RuntimeError`. Android 13+ apps still need to request
`POST_NOTIFICATIONS` (via `request_permission`) before notifications are
visible; the foreground service can run without it, but the notification may
be hidden.

The generated `[android.extras]` helpers remain available in each core's own
namespace (`PymobileFiles`, `PymobileMedia`, `PymobilePermissions`,
`PymobileForegroundService`) for app code that uses their Java API. Their
`PymobilePermissions.requestPython` now takes a runtime `PymobileObject`.

## Verified

`experiments/m6_runtime_spike/runtime/m6platform/m6platform.py` and the
production examples exercise the platform layer:

- context package/dirs/SDK, connectivity check, notifications enabled;
- permission granted check, rejected check, already-granted synchronous
  callback, and an async denied undeclared permission delivered through
  `Activity.onRequestPermissionsResult` forwarding;
- file URI generation, provider readback via `ContentResolver`, outside-path
  `ValueError`, and `share_file` chooser launch;
- PNG save to MediaStore (`Pictures/PymobileTest`) and content readback and
  cleanup;
- foreground service start/update/cancel callback/stop/restart, plus
  notification active check and cancellation.

Spike results (2026-12-30):

- `arm64-v8a` Huawei DIO-AN00 (Android 12, SDK 31) and `x86_64` emulator
  (API 36): `PYMOBILE_M6_PLATFORM_RESULT: PASS` with
  `permissions=ok service=ok share=ok+launched provider=ok
  media_cleanup=ok notification=posted+cancelled`; typed and stress tests
  passed (`native_handles=4/4/4` arm64, `3/3/3` x86_64).
- MediaStore deletion on the Huawei device returned `0` even though the row
  was removed; the test checks that querying the URI returns zero rows.
- `open_file` chooser/viewer launch is not separately asserted (it shares URI
  resolution and provider readback with `share_file`); the legacy API 24-28
  gallery branch is not device verified; arbitrary Java interop is not
  provided.

Production M6.5 verification results and known limits are in the root
`README.md` and `ROADMAP.md`.
