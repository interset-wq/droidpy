# Python-to-Java platform layer

Status: implemented and wired into the production `runtime = "droidpy"`
backend in M6.5. Verified on the `arm64-v8a` Huawei DIO-AN00 (Android 12) and
the `x86_64` `notes_test` emulator (API 36).

With the self-hosted runtime there is no general Java bridge. Instead droidpy
exposes a small curated `droidpy_android` Python module backed by
`io.github.intersetwq.droidpy.runtime.DroidpyPlatform`.

## Decision: in-house JNI wrapper, not vendored pyjnius

Chosen: a small in-house JNI wrapper compiled into `libdroidpy_bridge.so`
and registered as the built-in Python module `droidpy_android`.

- The platform needs a fixed set of operations (context/dirs, connectivity,
  notifications, foreground service, file sharing, MediaStore, runtime
  permissions). Java-to-Python typed calls already go through generated
  bindings; Python-to-Java access does not need arbitrary Java classes.
- C calls fixed `DroidpyPlatform` static methods with method IDs cached at
  platform initialization. There is no Java reflection, no Java object
  proxy/GC layer, and no extra native dependency.
- Vendored `pyjnius` (MIT) was rejected: it would add a Cython / CPython /
  NDK build dependency, a much larger reflective surface, and Java object
  lifecycle machinery for capability the cores do not use. If a future core
  needs arbitrary Java APIs, that can be revisited as an explicit opt-in
  bridge rather than the default runtime.
- Trade-off: a new platform operation requires edits in `DroidpyPlatform`
  (Java), `droidpy_platform.c` (JNI), and this module's docs. That keeps the
  runtime auditable and small: the arm64 spike AAR grew by about 52 KB in
  M6.4 (to 9,948,244 B) and the production `hello_core` arm64 AAR is about 9 MB with
  the typed bridge, extras and platform layer included.

## Python API (`import droidpy_android`)

| Area | Functions |
| --- | --- |
| Context | `package_name() -> str`, `files_dir() -> str`, `cache_dir() -> str`, `sdk_int() -> int` |
| Connectivity | `is_network_connected() -> bool`, `network_type() -> str` |
| Device metadata | `battery_level() -> int`, `is_charging() -> bool`, `app_version() -> str`, `app_version_code() -> int`, `device_model() -> str` |
| Clipboard / share | `set_clipboard(text) -> bool`, `get_clipboard() -> str | None`, `share_text(text, title=None, mime=None) -> bool` |
| Host callbacks | `call_host(name, method, *args) -> object`, `has_host(name) -> bool`, `host_count() -> int` |
| Notifications | `notifications_enabled() -> bool`, `create_notification_channel(channel_id, name, importance="default") -> bool`, `notification_channel_exists(channel_id) -> bool`, `notify(title, text, channel_id=None, notification_id=None) -> bool`, `cancel_notification(notification_id=None) -> None` |
| Permissions | `has_permission(permission) -> bool`, `request_permission(permission, callback) -> bool` |
| Foreground service | `start_foreground(job_id, title, text) -> bool`, `update_foreground(job_id, title, text) -> bool`, `stop_foreground() -> None`, `is_foreground_running() -> bool`, `cancel_foreground() -> bool`, `set_foreground_cancel_listener(callback_or_none) -> None` |
| Files | `content_uri(path) -> str`, `open_file(path, mime=None) -> bool`, `share_file(path, mime=None, title=None) -> bool` |
| SAF documents | `pick_document(mime, callback) -> bool`, `create_document(display_name, mime, callback) -> bool`, `persist_uri_permission(uri, read=True, write=False) -> bool`, `release_uri_permission(uri) -> bool`, `copy_content_to_file(content_uri, path) -> int`, `copy_file_to_content(path, content_uri) -> int` |
| MediaStore | `save_to_gallery(path, display_name=None, mime=None, album=None) -> str` |

Semantics:

- `request_permission` invokes `callback(permission, granted,
  permanently_denied)`; already-granted permissions call back synchronously.
  An app forwards `Activity.onRequestPermissionsResult` to
  `DroidpyPlatform.handlePermissionResult(activity, requestCode,
  permissions, grantResults)` and must make an Activity current with
  `DroidpyPlatform.setActivity(activity)` (or initialize with an Activity).
- Foreground service uses the runtime `DroidpyPlatformService` data-sync
  service. The cancel listener runs on the service/main thread through a
  native callback under the GIL. Android 12+ background-start restrictions
  still apply: start it while the app has a foreground activity or another
  allowed exemption. `startForeground` failures inside the service are caught
  and stop the service instead of crashing, and on Android 15+ `onTimeout`
  dispatches the cancel listener and stops the service when the `dataSync`
  budget is exhausted. `notifications_enabled()` requires
  `POST_NOTIFICATIONS` on Android 13+ and app notifications enabled; the
  service still runs when it returns `False` but the notification may be
  hidden. Background-job recovery guarantees and the Android 14+/15 recipe
  are documented in `docs/background-work.md`.
- File functions accept only regular files under `filesDir` or `cacheDir`
  and validate canonical paths. Content URIs use the runtime
  `DroidpyFileProvider` with authority
  `<applicationId>.droidpy.runtime.files`.
- `save_to_gallery` uses scoped MediaStore on API 29+ and returns the
  content URI string; the API 24-28 legacy path needs
  `WRITE_EXTERNAL_STORAGE` and is not device verified.
- `pick_document` and `create_document` launch `ACTION_OPEN_DOCUMENT` /
  `ACTION_CREATE_DOCUMENT` (SAF) and invoke `callback(uri, name, error)`.
  Success passes URI and display-name strings with `error=None`; cancel passes
  `(None, None, "cancelled")`. Apps forward `Activity.onActivityResult` to
  `DroidpyPlatform.handleActivityResult(activity, requestCode, resultCode,
  data)` and must call `DroidpyPlatform.setActivity(activity)` so an Activity
  is available. Selected URIs have read/write persistable permission taken
  best-effort (`SecurityException` is ignored when a provider does not offer
  it). `persist_uri_permission` / `release_uri_permission` explicitly manage
  persisted grants and return `False` when the grant is unavailable.
- `copy_content_to_file(content_uri, path)` copies a content URI into a file
  under `filesDir`/`cacheDir` and returns the byte count;
  `copy_file_to_content(path, content_uri)` copies an app file into a writable
  content URI (a SAF create result or a scoped MediaStore row, for example).
- `get_clipboard` returns plain text or `None` when no text is available;
  Android 10+ only allows clipboard reads while the app has focus.
  `share_text` opens the system share chooser (`text/plain` by default).
- Notification channels require API 26+; `create_notification_channel` returns
  `False` below API 26. Importance accepts `min`, `low`, `default` or `high`.
  `notify` without arguments uses the default `droidpy_platform` channel and
  notification id; pass `channel_id` and/or `notification_id` for
  channel-aware notifications. A missing custom channel is created with low
  importance as a fallback. `cancel_notification()` cancels the default id;
  pass an id to cancel a specific notification.
- `network_type` returns `wifi`, `cellular`, `ethernet`, `vpn`, `bluetooth`,
  `other`, `none` or `unknown`; `battery_level` returns 0-100 or `-1` when
  unavailable.
- Host callbacks register explicit named handlers from Java/Kotlin
  (`DroidpyPlatform.registerHost(name, callback)` or with `mainThread=true`);
  Python invokes only those names with `call_host(name, method, *args)`.
  There is no class lookup, arbitrary reflection or Java object handle
  exposure. Unknown host or empty name/method raises `ValueError`, unusual
  handler argument errors follow the Java exception mapping below, and
  unsupported Python/Java values raise `TypeError`. Values convert as:
  `None <-> null`, `bool`, Python `int` <-> Java `Long` (64-bit),
  `float` <-> `Double`, `str`, `bytes` <-> `byte[]`, `list`/`tuple` <->
  `List`, `dict` <-> `Map`.
- `DroidpyPlatform` owns the callback reference: registering the same name
  twice raises `IllegalArgumentException`, `unregisterHost(name)` and
  `clearHosts()` drop the strong reference (safe while a callback is in
  flight because the call holds a local reference), and re-registering a name
  is allowed after removal. Handlers run synchronously on the Python caller
  thread unless registered with `mainThread=true`, which posts through the
  main `Looper` and waits up to 30 seconds (running inline when already on the
  main thread). The GIL is released while Java code runs, so a handler may
  re-enter Python through generated bindings; handlers may be called from
  several Python threads and should be thread-safe or use `mainThread=true`.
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
- `DroidpyFileProvider` (`exported=false`, `grantUriPermissions=true`)
  with authority `${applicationId}.droidpy.runtime.files`;
- `DroidpyPlatformService` (`exported=false`,
  `foregroundServiceType="dataSync"`).

`DroidpyBridge.initialize(context)` installs the stdlib payload, starts
Python, then calls `DroidpyPlatform.initialize(context)`; Python calls before
initialization raise `RuntimeError`. Android 13+ apps still need to request
`POST_NOTIFICATIONS` (via `request_permission`) before notifications are
visible; `notifications_enabled()` returns `False` until the permission is
granted, and the foreground service can run without it, but the notification
may be hidden. Generated extras services expose the same visibility check as
`DroidpyForegroundService.notificationsAllowed(context)` plus a
`TimeoutListener` for the Android 15 `dataSync` timeout.

## Host callbacks (Python to Java/Kotlin)

Apps can expose a narrow, explicit set of operations to Python cores without
vendoring pyjnius or opening reflective class lookup:

```java
DroidpyPlatform.registerHost("app", (method, args) -> {
    switch (method) {
        case "log":
            Log.i("MyApp", String.valueOf(args[0]));
            return null;
        case "add":
            return ((Number) args[0]).longValue() + ((Number) args[1]).longValue();
        default:
            throw new IllegalArgumentException("unknown method: " + method);
    }
});
DroidpyPlatform.registerHost("ui", (method, args) -> {
    // runs on the main Looper
    return "ok";
}, true);
```

```python
import droidpy_android as android

android.call_host("app", "log", "ready")       # None
value = android.call_host("app", "add", 20, 22)  # 42
android.call_host("ui", "refresh")             # main-thread dispatch
```

`DroidpyBridge.wrapCallback` remains the typed path used by generated
bindings for `Callable` parameters and return values; host callbacks are the
explicit named alternative for app services that Python needs to call
directly. Call `DroidpyPlatform.unregisterHost(name)` or `clearHosts()` when
the host object should no longer be reachable from Python.

The generated `[android.extras]` helpers remain available in each core's own
namespace (`DroidpyFiles`, `DroidpyMedia`, `DroidpyPermissions`,
`DroidpyForegroundService`, `DroidpyDocuments`, `DroidpyClipboard`,
`DroidpyNotifications`, `DroidpyDevice`) for app code that uses their Java or
Kotlin API. Their `DroidpyPermissions.requestPython` takes a runtime
`DroidpyObject`. `DroidpyDocuments` mirrors the SAF helpers with an explicit
app-chosen `requestCode` and Java `DocumentCallback`; forward
`onActivityResult` to `DroidpyDocuments.handleActivityResult(...)`.
`DroidpyClipboard`, `DroidpyNotifications` and `DroidpyDevice` mirror the
clipboard/share, channel/notification and metadata operations without
requiring the Python runtime to be started.

## Verified

`experiments/m6_runtime_spike/runtime/m6platform/m6platform.py` and the
production examples exercise the platform layer:

- context package/dirs/SDK, connectivity check, notifications enabled;
- permission granted check, rejected check, already-granted synchronous
  callback, and an async denied undeclared permission delivered through
  `Activity.onRequestPermissionsResult` forwarding;
- file URI generation, provider readback via `ContentResolver`, outside-path
  `ValueError`, and `share_file` chooser launch;
- PNG save to MediaStore (`Pictures/DroidpyTest`) and content readback and
  cleanup;
- foreground service start/update/cancel callback/stop/restart, plus
  notification active check and cancellation;
- P3.1 additions exercised by `tests/android-consumer` on both the arm64
  Huawei DIO-AN00 (Android 12) and x86_64 API 36 `notes_test` emulator on
  2026-12-31 (`DROIDPY_PLATFORM_RESULT: PASS metadata=ok clipboard=ok
  channels=ok copy=ok picker=py-cancel+extra-cancel`,
  `DROIDPY_TEST_RESULT: PASS`): network/battery/app metadata, clipboard
  write/read (including a non-BMP emoji, which also exposed and fixed
  Java-to-Python UTF-16 surrogate-pair conversion in the JNI bridge),
  notification channel creation and channel-aware notification ids, SAF stream
  copies between provider URIs and app files plus scoped MediaStore downloads,
  SAF picker cancel callbacks for both `droidpy_android` and
  `DroidpyDocuments`, and text sharing through both surfaces.
- P3.3 background checks on both targets: a journaled `running` background
  job kept `DroidpyForegroundService` foreground and the process alive after
  Home (heartbeat and notification updates continued), `notificationsAllowed`
  was false with `POST_NOTIFICATIONS` denied and true after granting it on
  API 36, and after `am force-stop` plus relaunch `JobJournal.recover()`
  reported `bg-job` as `interrupted` with progress and error preserved
  (`DROIDPY_BACKGROUND_RESULT: PASS job=bg-job state=interrupted
  progress=0.25 error=Interrupted when the app process stopped`). Android 15
  `onTimeout` handling is compile-verified; the 6-hour `dataSync` budget was
  not exhausted on hardware.

Spike results (2026-12-30):

- `arm64-v8a` Huawei DIO-AN00 (Android 12, SDK 31) and `x86_64` emulator
  (API 36): `DROIDPY_M6_PLATFORM_RESULT: PASS` with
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
