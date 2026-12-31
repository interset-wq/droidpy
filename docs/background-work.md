# Background work and native helpers

`[android.extras]` generates optional Android glue into the core AAR so apps
do not hand-write FileProvider, MediaStore, permission or foreground-service
code. Every helper lives in the core's Android namespace and is enabled per
flag:

```toml
[android.extras]
files = true               # DroidpyFiles + DroidpyFileProvider
media_store = true         # DroidpyMedia
permissions = true         # DroidpyPermissions
foreground_service = true  # DroidpyForegroundService
recovery = true            # droidpy_recovery.py Python helper in the AAR
documents = true           # DroidpyDocuments (SAF picker + content copies)
clipboard = true           # DroidpyClipboard (clipboard + share text)
notifications = true       # DroidpyNotifications (channels + ids)
device = true              # DroidpyDevice (network/battery/app metadata)
```

The generated manifest fragment is merged into the consuming app: it declares
the provider, service and permissions needed by the enabled helpers. Each
core uses a unique provider authority (`<applicationId>.droidpy.<core>.files`)
so several cores can coexist in one app.

## Sharing and opening files (`files = true`)

`DroidpyFiles` serves read-only content URIs for files under the app's
`filesDir` or `cacheDir` through `DroidpyFileProvider`; paths outside those
directories are rejected.

```kotlin
val file = File(filesDir, "exports/report.pdf")
if (!DroidpyFiles.openFile(this, file, "application/pdf")) {
    // no viewer installed
}
if (!DroidpyFiles.shareFile(this, file, "application/pdf", "Report")) {
    // no share target
}
```

`DroidpyFileProvider` supports `openFile` (read mode), `query`
(`DISPLAY_NAME`, `SIZE`) and MIME type lookup from the file extension. Apps no
longer need `androidx.core.content.FileProvider`, `file_paths.xml` or a
per-app `<provider>` block. `PocketTube` (`openFile`/`shareFile`) and
`PicPocket` (`shareFile`) use this helper.

## Saving to the gallery (`media_store = true`)

`DroidpyMedia` copies a file into the device gallery and returns its
MediaStore URI:

```java
Uri uri = DroidpyMedia.saveImage(context, sourceFile, "photo.png", "PicPocket");
Uri videoUri = DroidpyMedia.saveVideo(context, videoFile, "clip.mp4", "PicPocket");
// or explicit MIME type:
Uri any = DroidpyMedia.save(context, file, "name.bin", "application/octet-stream", "Droidpy");
```

- API 29+ uses scoped MediaStore insert with `RELATIVE_PATH`
  (`Pictures/<album>` or `Movies/<album>`) and `IS_PENDING`; it needs no
  storage permission.
- API 24-28 writes into the public Pictures/Movies directory, asks
  MediaScanner to index it and inserts a MediaStore row. That legacy path
  needs the runtime `WRITE_EXTERNAL_STORAGE` permission (declared by the
  manifest with `maxSdkVersion="28"`); use `DroidpyPermissions` to request it.
  Both verification targets run API 31/36, so the legacy branch is not device
  verified yet.

## Runtime permissions (`permissions = true`)

`DroidpyPermissions` wraps `Activity.requestPermissions` with a callback and
remembers pending request codes until the activity forwards the result:

```java
DroidpyPermissions.request(this, Manifest.permission.POST_NOTIFICATIONS, 100,
        (permission, granted, permanentlyDenied) -> {
            // update UI / retry guidance
        });

@Override
public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
    DroidpyPermissions.handleResult(this, requestCode, permissions, grantResults);
    super.onRequestPermissionsResult(requestCode, permissions, grantResults);
}
```

- `has(context, permission)` checks the current grant state.
- Already-granted permissions invoke the callback synchronously.
- `permanentlyDenied` is true when a denied request should no longer show the
  system prompt.
- `requestPython(activity, permission, requestCode, droidpyObject)` delivers
  the result to a Python callable through a runtime `DroidpyObject` (for
  example one obtained from a typed binding callback or Python helper).
- Only one permission per request code; requesting an already-pending code
  throws.

## Foreground service (`foreground_service = true`)

`DroidpyForegroundService` is a generated concrete `Service` that shows a
low-importance persistent notification with a Cancel action and keeps the
process alive while Python work runs:

```kotlin
DroidpyForegroundService.setCancelListener { jobId ->
    // cancel the job in the core over the loopback API
}
val started = DroidpyForegroundService.start(
    applicationContext, jobId, "Downloading", "42% · 2 MB/s",
)
DroidpyForegroundService.update(applicationContext, jobId, "Downloading", "80%")
DroidpyForegroundService.stop(applicationContext)
```

- The manifest merges
  `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_DATA_SYNC`,
  `POST_NOTIFICATIONS`, the service declaration with
  `android:foregroundServiceType="dataSync"` and a per-core notification
  channel id.
- `start`/`update`/`cancel` return `false` instead of throwing when Android
  rejects a start or update.
- **Android 12+ background-start rules:** call `start` from a foreground
  activity or another allowed user-initiated path. Starting from the
  background without an exemption fails with
  `ForegroundServiceStartNotAllowedException` (reported as `false`). The
  service calls `startForeground` immediately in `onStartCommand`, uses the
  `dataSync` type on API 29+ and returns `START_NOT_STICKY` so the system does
  not resurrect a finished process; recovery handles process death instead.
- On Android 13+ request `POST_NOTIFICATIONS` with `DroidpyPermissions` so the
  notification is visible; the service still runs if the user denies it.
- `cancel(context, jobId)` triggers the same path as the notification Cancel
  action (useful for tests). `isRunning()` reflects service state.
- `setCancelListener` is process-global; the listener runs on the main thread
  and should hand work off to a worker.

### App pattern

PocketTube and PicPocket watch their active jobs returned by the core. When an
active download/search appears they call the native channel method
`startForeground` (which calls `DroidpyForegroundService.start` and asks for
`POST_NOTIFICATIONS` on Android 13+); when no job is active they call
`stopForeground`. PocketTube also forwards the notification Cancel action to
`POST /api/v1/jobs/<id>/cancel` using the loopback port and token.

Only start the service while the app is in the foreground; do not call
`startForeground` repeatedly from a background polling loop. Update the
notification from the foreground if needed.

## Task recovery (`recovery = true`)

`recovery = true` copies `droidpy_recovery.py` into the AAR's Python path.
`JobJournal` is a thread-safe JSON journal:

```python
from droidpy_recovery import JobJournal

journal = JobJournal(data_dir, filename="jobs.json")
journal.begin(job_id, kind="download", payload={"url": url}, state="queued")
journal.update(job_id, state="downloading", progress=0.4)
journal.finish(job_id, state="finished", progress=1.0)
interrupted = journal.recover()   # active states -> "interrupted"
```

`recover()` changes every job in `queued`, `extracting`, `downloading`,
`processing` or `searching` to `state="interrupted"` with error
`Interrupted when the app process stopped`. It is idempotent and persists the
journal atomically (write temp file, then replace).

The `ytdlp_core` example records download jobs in `jobs.json`, throttles
progress writes to once per second, persists every state transition, and calls
`journal.recover()` at `start()`. Jobs are loaded back into `/api/v1/jobs`;
PocketTube treats an `interrupted` job as needing attention and shows the error
text until dismissed.

Process death during a download therefore leaves a visible interrupted record
instead of a vanished job. The app can then offer a retry (submitting the same
URL again) or let the user dismiss it. `icrawler_core` search jobs are
ephemeral and not journaled because their result directories are temporary.

## SAF documents and content copies (`documents = true`)

`DroidpyDocuments` wraps `ACTION_OPEN_DOCUMENT` / `ACTION_CREATE_DOCUMENT`
with explicit app-chosen request codes and content-URI stream copies:

```kotlin
DroidpyDocuments.pickDocument(this, 1001, "text/plain") { uri, name, error ->
    // error == "cancelled" when the picker was dismissed
}
DroidpyDocuments.createDocument(this, 1002, "report.txt", "text/plain") { uri, name, error ->
    if (uri != null) {
        DroidpyDocuments.copyFromFile(this, File(filesDir, "report.txt"), uri)
    }
}

override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
    if (DroidpyDocuments.handleActivityResult(this, requestCode, resultCode, data)) return
    super.onActivityResult(requestCode, resultCode, data)
}
```

- Picked URIs take persistable read/write permission best-effort;
  `persistPermission` / `releasePermission` manage grants explicitly.
- `copyToFile(context, uri, file)` and `copyFromFile(context, file, uri)`
  copy content-URI streams to/from regular files under `filesDir`/`cacheDir`
  and return the byte count.
- No storage permission is needed for SAF or scoped MediaStore rows on
  API 29+.

## Clipboard, share text and metadata (`clipboard = true`, `device = true`)

```kotlin
DroidpyClipboard.copyText(this, "copied")
val text = DroidpyClipboard.getText(this) // null when unavailable
DroidpyClipboard.shareText(this, "hello", "Subject", "text/plain")

val network = DroidpyDevice.networkType(this) // wifi, cellular, vpn, none...
val battery = DroidpyDevice.batteryLevel(this) // 0-100 or -1
val charging = DroidpyDevice.isCharging(this)
val version = DroidpyDevice.appVersion(this)
val code = DroidpyDevice.appVersionCode(this)
val model = DroidpyDevice.deviceModel()
```

- Android 10+ only lets the foreground app read clipboard text; `getText`
  returns `null` otherwise.
- `DroidpyDevice.networkType` needs `ACCESS_NETWORK_STATE` (declared by the
  runtime manifest and by the extra's manifest fragment).

## Notification channels (`notifications = true`)

`DroidpyNotifications` creates channels and posts notifications with
explicit channel and notification ids:

```java
DroidpyNotifications.createChannel(context, "downloads", "Downloads", "low");
DroidpyNotifications.notify(context, "downloads", 2001, "Download", "42%");
DroidpyNotifications.cancel(context, 2001);
```

- `createChannel`/`hasChannel` require API 26+ and return `false` below it.
- Importance accepts `min`, `low`, `default` or `high`; a missing channel is
  created with low importance when `notify` runs.
- `DEFAULT_CHANNEL_ID` is `droidpy_<core-suffix>`; `DEFAULT_NOTIFICATION_ID`
  is a stable per-core hash. `notify` returns `areNotificationsEnabled()`;
  request `POST_NOTIFICATIONS` on Android 13+ for visible notifications.

## Limits

- MediaStore legacy API 24-28 path needs `WRITE_EXTERNAL_STORAGE` and was not
  exercised on a device in this milestone.
- The file provider is read-only and only serves `filesDir`/`cacheDir`.
- `DroidpyPermissions` handles one permission per request code and requires
  the activity to forward `onRequestPermissionsResult`.
- `DroidpyForegroundService` uses the `dataSync` type; other types (media
  playback, location, etc.) are out of scope.
- The journal does not retry jobs automatically; recovery only records and
  surfaces the interrupted state.
- On the Huawei DIO-AN00 (Android 12) test device `ContentResolver.delete`
  returned 0 for app-owned MediaStore rows even though the rows were removed;
  check removal with a follow-up query rather than trusting the delete count.

## Verification

`tests/android-consumer` exercises the helpers on the `x86_64` `notes_test`
emulator (Android 16) and the `arm64-v8a` Huawei DIO-AN00 (Android 12):
`DroidpyFiles` open/share via content URI, `DroidpyMedia` image and video
saves plus cleanup, `DroidpyPermissions` request callback,
`DroidpyForegroundService` start/update/cancel/stop, and the P3.1 additions
`DroidpyDocuments` (picker cancel via forwarded `onActivityResult`, content
copies to/from MediaStore downloads), `DroidpyClipboard`, `DroidpyNotifications`
and `DroidpyDevice`. Both targets log `DROIDPY_EXTRAS_RESULT: PASS`,
`DROIDPY_PLATFORM_RESULT: PASS metadata=ok clipboard=ok channels=ok copy=ok
picker=py-cancel+extra-cancel` and `DROIDPY_TEST_RESULT: PASS`.

End-to-end app checks on the Huawei device: PocketTube ran a throttled local
MP4 download after pressing Home with the `droidpy_jobs_ytdlpcore`
foreground notification active, then after `am force-stop` and relaunch showed
the job as `Interrupted when the app process stopped` in the Library tab;
PicPocket ran a Bing `cat` search in the background with the
`droidpy_jobs_icrawlercore` notification, which disappeared after the search
finished. The notification Cancel action itself was exercised by the consumer
cancel-listener check, not by tapping the notification in either app.
