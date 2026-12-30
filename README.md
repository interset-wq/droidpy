# pymobile

Turn a pure-Python service core into a self-contained Android AAR with **one command** — a Python counterpart to `gomobile bind` (v0.1, Android first).

`pymobile` packages the whole chain — project config → dependency resolution → CPython payload + stdlib + wheels + native extensions + generated Java bridge → self-contained AAR — behind one CLI. Since M6.5 the runtime and packaging are self-hosted: pymobile builds the CPython payload from the official PEP 738 Android prefix (or a cached 3.13 prefix), compiles its own JNI bridge, and ships the generated Java/C runtime and payload inside each AAR. See the [migration note](docs/migration.md) for changes from the earlier third-party plugin backend.

The acceptance example is [`examples/qilv_core`](examples/qilv_core): a pure-Python (`http.server` + `sqlite3`) reimplementation of qilv's `backend/mobile/core.go` contract, verified on a physical device. [`examples/fastapi_core`](examples/fastapi_core) and [`examples/fastapi_v2`](examples/fastapi_v2) verify FastAPI stacks, the latter with locally built `pydantic-core` and `orjson` Android wheels.

[`examples/ytdlp_core`](examples/ytdlp_core) packages `yt-dlp` into an AAR, and [`apps/pockettube`](apps/pockettube) is a complete Flutter app using it: paste a link, analyze formats, download, track progress, and open or share the result.

[`examples/icrawler_core`](examples/icrawler_core) packages the `icrawler` image crawler (Bing and Baidu image search) into an AAR, and [`apps/picpocket`](apps/picpocket) is an Expo (React Native) app built on it: search images on-device, preview them, save a collection, and share or remove saved images. PocketTube (Flutter) and PicPocket (Expo) are intentionally different UI stacks.

The tool is published on PyPI as [`pymobile-toolchain`](https://pypi.org/project/pymobile-toolchain/) (`pip install pymobile-toolchain`; the import package and CLI remain `pymobile`). The current PyPI release is `0.1.0` (M0-M4); shared runtime, Maven support and the self-hosted runtime (M5-M6.5) are on `main` and will be included in the next release.

## Quick start

Requirements:

- Host Python 3.11+ (stdlib only, no third-party dependencies)
- Android SDK (`platforms/android-36` or the configured `compile_sdk`), Android NDK 28.x, CMake 3.22.1, JDK 17+
- A build-machine Python with `pip`, matching the major.minor of `[android] python_version` (used by the dependency resolver and payload packager). `pymobile` auto-detects one; if missing, install one with `uv python install 3.14` or point `[android] build_python` / `PYMOBILE_BUILD_PYTHON` at it.
- A CPython Android prefix for the target Python/ABI. CPython 3.14.8 downloads automatically from the configured mirror into `~/.cache/pymobile/wheel-build/pythons/`; CPython 3.13 uses an existing prefix there or `PYMOBILE_PYTHON_PREFIX_3_13` (see [`docs/wheel-recipes.md`](docs/wheel-recipes.md)).

```bash
# Install from PyPI (distribution name: pymobile-toolchain; the import package and CLI remain pymobile)
pip install pymobile-toolchain
# Or install from a checkout: pip install -e . (otherwise use PYTHONPATH)
cd examples/qilv_core
PYTHONPATH=../.. python3 -m pymobile doctor
PYTHONPATH=../.. python3 -m pymobile bind -p . --abis arm64-v8a
```

Outputs:

```
dist/qilv_core-0.1.0-android.aar     # self-contained: generated Java + CPython runtime + stdlib payload + wheels + native libs
dist/qilv_core-0.1.0-android.json    # metadata: ABIs, SHA-256, versions, bridge class, payload ids, licenses
```

A single `arm64-v8a` AAR is 9.0 MB (9,449,172 B for qilv_core with typed bindings and extras). Build one ABI at a time with `--abis`; the generated runtime project compiles only the selected ABI's native libraries.

Other commands:

```bash
python3 -m pymobile preflight -p .                              # dependency preflight only
python3 -m pymobile inspect dist/qilv_core-0.1.0-android.aar    # summarize AAR contents
python3 -m pymobile bind -p . --abis arm64-v8a                  # build one ABI
python3 -m pymobile bind -p . --verbose                         # stream the full Gradle log
python3 -m pymobile bind -p . --skip-preflight                  # skip the pre-build report (packaging still resolves wheels)
```

## Using the AAR in an Android app

The generated AAR is self-contained; the app module does **not** need a Python Gradle plugin:

```groovy
// app/build.gradle
android {
    defaultConfig {
        ndk { abiFilters 'arm64-v8a' }   // pick the ABI(s) you need
    }
    packaging {
        jniLibs { useLegacyPackaging = true }
    }
}
dependencies {
    implementation files("libs/qilv_core-0.1.0-android.aar")
}
```

```xml
<!-- The library manifest already merges INTERNET; allow loopback HTTP in the app -->
<application android:usesCleartextTraffic="true" ... />
```

```kotlin
import io.github.intersetwq.pymobile.qilvcore.QilvCore

val port = QilvCore.start(applicationContext, dataDir, token)
val version = QilvCore.version()
// GET http://127.0.0.1:$port/health
// GET http://127.0.0.1:$port/api/v1/tracks  (Authorization: Bearer $token)
QilvCore.stop()
```

`QilvCore.start` can be called from a background thread; repeated calls return the port returned by the Python `start()` function. Python exceptions surface in Java as `PyException`.

When `[bind]` exports are configured, the same AAR also contains a typed direct-call client in the same namespace (no HTTP or JSON):

```kotlin
import io.github.intersetwq.pymobile.qilvcore.QilvClient
import io.github.intersetwq.pymobile.qilvcore.TrackStatus
import io.github.intersetwq.pymobile.qilvcore.TrackStore

QilvClient.initialize(applicationContext)
val track = QilvClient.createTrack(dataDir, "Hello", TrackStatus.DONE)
val tracks = QilvClient.listTracks(dataDir)
QilvClient.runWithProgress(3) { percent, message -> Log.i(TAG, "$percent $message") }
TrackStore(dataDir).use { store -> store.createTrack("Typed", TrackStatus.PENDING) }
```

Both modes share one Python runtime and can be used together. See [`docs/bindings.md`](docs/bindings.md) for the supported type subset, callbacks, handle lifecycle, exception mapping and threading rules.

A complete runnable consumer is in [`tests/android-consumer`](tests/android-consumer) (plain Java activity + `HttpURLConnection` + typed client checks, no Flutter or Kotlin dependency). Build `arm64-v8a` by default, or pass `-Pabi=x86_64`.

## Continuous integration

GitHub Actions workflows live in `.github/workflows/`:

- `tests.yml` - host unit tests on Python 3.12 and 3.14 plus the CJK source check; a `flutter` job runs `flutter pub get`, `dart format --output=none --set-exit-if-changed`, `flutter analyze` and `flutter test` for PocketTube; an `expo` job runs `yarn install --frozen-lockfile` and `yarn typecheck` for PicPocket.
- `preflight-live.yml` - nightly and manually dispatched `PYMOBILE_LIVE_TESTS=1` preflight tests against PyPI and configured indexes (Python 3.13 and 3.14 installed; needs network).
- `build-aar.yml` - `qilv_core` preflight and `pymobile bind` for `x86_64` and `arm64-v8a` in separate single-ABI jobs; uploads the AAR and metadata JSON as artifacts.
- `emulator-smoke.yml` - builds the `x86_64` AAR and the consumer debug APK, boots an API 36 `x86_64` AVD with `reactivecircus/android-emulator-runner`, then runs `scripts/ci-emulator-smoke.sh --skip-build --abi x86_64`. The script installs the APK, launches `MainActivity` and waits for `PYMOBILE_TEST_RESULT: PASS` in logcat; `build/ci-smoke/` (logcat, emulator log, failure screenshot) is uploaded on every run.
- `publish.yml` - builds the sdist and wheel, smoke-tests the installed wheel (`pymobile --version` plus gradle-wrapper presence), and publishes to PyPI through Trusted Publishing on GitHub releases or manual dispatch (`pymobile-toolchain` is live as `0.1.0`; bump `[project] version` before the next release because PyPI versions are immutable).

The emulator job runs on `ubuntu-latest` by default. GitHub-hosted Linux runners do not expose KVM and the API 36 `x86_64` emulator refuses software CPU emulation, so on hosted runners the job records a notice and skips the emulator steps (host tests, Flutter/Expo checks, live preflight and AAR builds still run). To run the emulator smoke test in CI, point the repository variable `PYMOBILE_EMULATOR_RUNNER_JSON` at a self-hosted Linux runner with KVM:

```bash
gh variable set PYMOBILE_EMULATOR_RUNNER_JSON --body '["self-hosted","linux","x64","kvm"]'
```

The self-hosted runner must give its user read/write access to `/dev/kvm` (for example by adding it to the `kvm` group); the workflow installs platform-tools, the emulator, the API 36 platform/build-tools and the `google_apis` `x86_64` system image on that runner.

Run the same smoke test locally (boots an AVD headless, builds, installs, checks logcat, then stops the emulator):

```bash
./scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64
./scripts/ci-emulator-smoke.sh --serial emulator-5554 --skip-build   # reuse a running emulator
```

Only one ABI is built per job and per invocation, matching the single-ABI build rule.

## Project conventions

### `pymobile.toml`

```toml
[package]
name = "qilv_core"          # artifact name, default Java class source
version = "0.1.0"
module = "qilv_core"        # importable package under src/
description = "..."

[service]
start = "start"             # start(data_dir: str, token: str) -> int (required)
stop = "stop"               # stop() -> None (optional; remove the key to omit)
version = "version"         # version() -> str (optional)

[bind]
exports = [                                  # optional: typed Java API entry points
  "qilv_core.api.create_track",
  "qilv_core.api.list_tracks",
  "qilv_core.api.TrackStore",
]
# client_class = "QilvClient"                 # optional; defaults to <java_class>Client

[android]
namespace = "io.github.intersetwq.pymobile.qilvcore"  # package of the generated Java class
java_class = "QilvCore"     # optional; defaults to UpperCamelCase(name)
abis = ["arm64-v8a", "x86_64"]   # 64-bit ABIs only
min_sdk = 24
compile_sdk = 36
python_version = "3.14"     # 3.14 uses the official PEP 738 prefix; 3.13 uses a local prefix
# build_python = "/path/to/python3.14"   # optional: build-machine Python with pip

[python]
requirements = ["requests==2.32.3"]      # pure-Python / native requirements resolved by pymobile
# requirements_file = "requirements.txt"  # optional: -r file
# wheelhouse = "wheels"                  # optional: local wheel directory (pip --find-links)
# index_url = "index/simple"             # optional: PEP 503 index (local dir or https URL) checked first
# extra_index_urls = ["https://..."]     # optional: more indexes checked before PyPI
# bundled_index = true                   # optional: also consult pymobile's shared index
```

Configuration is validated statically before `bind`: package directory, `__init__.py`, service functions declared in `[service]`, `[bind]` export syntax and annotated binding code, local wheel existence, wheelhouse existence, and ABI names.

### Python service interface

```python
def start(data_dir: str, token: str) -> int:
    """Start the service and return the loopback port on 127.0.0.1. Repeated calls return the same port."""

def stop() -> None:
    """Stop the service; safe to call when already stopped."""

def version() -> str:
    """Return the core version."""
```

The service bridge covers qilv's architecture: a tiny bridge surface, while business logic talks over localhost HTTP + token, so React Native/Flutter/Kotlin/Swift needs no Python knowledge. Projects can additionally declare typed `[bind]` exports; `pymobile bind` then generates Java functions, data classes, enum types, class handles, exceptions and callbacks from statically parsed annotations without importing project code. See [`docs/bindings.md`](docs/bindings.md) for the supported subset and limits.

### Generated Java bridge

```java
public final class QilvCore {
    public static synchronized int start(Context context, String dataDir, String token);
    public static synchronized void stop();
    public static synchronized String version();
}
```

Internally the first call runs `PymobileBridge.initialize(context.getApplicationContext())` (installing/starting the embedded CPython payload), then `PymobileBridge.module("qilv_core").callAttr("start", dataDir, token).toLong()` inside a deterministic `PymobileScope`.

## Verified

- M6.5 production runtime port, backend removal and license audit (2026-12-30, arm64 device `ADAD6R2805004487` + `x86_64` `notes_test` emulator):
  - `[android] runtime = "pymobile"` is now the only supported/generated backend. Generated Gradle projects apply only `com.android.library`, compile `libpymobile_bridge.so` with NDK/CMake, and package CPython runtime libs, stdlib zip, app/dependency wheels, the Java `PymobileBridge`/`PymobileObject`/`PymobilePayload`/`PymobilePlatform` layer and generated bindings; there is no third-party Python Gradle plugin, runtime Maven repository or package index lookup. Migration steps and changed behavior are in [`docs/migration.md`](docs/migration.md).
  - Dependency resolution still runs before Gradle (`preflight`) against local `.whl`s, `wheelhouse`, configured `index_url`/`extra_index_urls` and PyPI; selected wheels are downloaded (SHA-256 verified when published), rejected if GPL/AGPL, and recorded with their METADATA license rows in the generated metadata JSON. The self-hosted index path was exercised by generating a PEP 503 index from `examples/fastapi_v2/wheels`, configuring a copy with only `index_url`, and binding a `fastapi_v2` AAR successfully (15,653,350 B).
  - Loader fix verified on device: the stdlib bootstrap now points `TMPDIR`/`tempfile.tempdir` at a writable directory under `filesDir` (Android has no writable `/tmp`), which `certifi`/`importlib.resources` needs. `ytdlp_core` `/health` reports `python 3.14.8` and `yt_dlp 2026.12.12` after the fix; without it the import failed with `No usable temporary directory`.
  - Migrated examples on the arm64 Huawei DIO-AN00 (Android 12) and x86_64 emulator (API 36):
    - `qilv_core`: `PYMOBILE_TYPED_RESULT: PASS`, `PYMOBILE_EXTRAS_RESULT: PASS`, `PYMOBILE_TEST_RESULT: PASS` on both targets (typed API, callbacks, handles, HTTP service, FileProvider/MediaStore/permissions/foreground service); AARs 9,449,346 B (`arm64-v8a`) and 9,705,137 B (`x86_64`).
    - `fastapi_core`: `/health` returned `200 {"status":"ok","version":"0.1.0","python":"3.13.16"}` on arm64 (`PYMOBILE_TEST_RESULT: PASS`; AAR 9,453,334 B).
    - `fastapi_v2`: `/health` returned `200 {"status":"ok","version":"0.1.0","python":"3.14.8","orjson":"3.13.0"}` on arm64 (`PYMOBILE_TEST_RESULT: PASS`); AAR 15,653,352 B (`arm64-v8a`).
    - `ytdlp_core`: `/health` returned `200 {"status":"ok","version":"0.1.0","python":"3.14.8","yt_dlp":"2026.12.12","files":0,"ffmpeg":false}` on arm64 (`PYMOBILE_TEST_RESULT: PASS`); AAR 12,677,037 B (`arm64-v8a`).
    - `icrawler_core`: migrated to CPython 3.14 and bundled `lxml` 6.2.1 / `pillow` 13.0.0 / `pyyaml` 6.0.5 Android wheels (AAR 21,202,298 B arm64; x86_64 AAR built at 21,725,573 B); `/health` reported `python 3.14.8`, `icrawler 0.6.10`, engines `bing, baidu`, and a Bing `cat` search (`limit 1`) reached `state=finished, found=1` (`PYMOBILE_TEST_RESULT: PASS`).
  - Shared runtime and multi-core (M5 artifacts now self-hosted): `pymobile runtime build --python 3.14 --abis arm64-v8a` produced a 9,408,530 B runtime AAR containing CPython + stdlib payload + `libpymobile_bridge.so` + runtime Java/platform classes; feature AARs `qilv_core` (47,182 B) and uniquely named `fastapi_v2_core` (3,774,851 B) carry pure-Python `.imy` files and native wheel `.so` modules in `jni/arm64-v8a/`. `tests/dual-core-consumer` logged `PYMOBILE_DUAL_RESULT: PASS qilv=200 echo=true fastapi_v2=200` and `PYMOBILE_TEST_RESULT: PASS` on arm64 device and (with 9,664,331 B runtime, 47,180 B / 3,992,679 B features) on the x86_64 emulator.
  - License audit: [`NOTICE`](NOTICE) inventories pymobile (MIT), CPython/OpenSSL/SQLite/zlib/expat/bzip2/XZ/zstd/libffi and the example Python wheels (MIT, BSD-3-Clause, Apache-2.0, PSF-2.0, MIT-CMU, Unlicense, MPL-2.0 for `orjson`/`certifi`). Payload packaging rejects GPL/AGPL classifiers/SPDX terms; no GPL/AGPL or closed-source dependency was found in the example artifacts.
  - Known regressions/limits in M6.5: arbitrary Java interop from Python is intentionally not available (use generated bindings or the curated `pymobile_android` API); consumer apps must set `packaging.jniLibs.useLegacyPackaging = true` (Expo: `expo.useLegacyPackaging=true`) so native modules are in `nativeLibraryDir`; native wheels must be Android wheels in a wheelhouse/index/local `.whl` (no on-the-fly source builds and no legacy remote index); split-mode native wheels that bundle extra shared libraries are rejected; CPython 3.13 has no official PEP 738 tarball so `PYMOBILE_PYTHON_PREFIX_3_13`/a cached built prefix is required; full PocketTube/PicPocket UI flows were not re-run against M6.5 AARs.

- Host unit tests (M6.5 offline suite): config parsing, runtime payload packaging (stdlib zip, app wheel, native module layout, manifest/hash checks, forbidden-license rejection), bridge/template rendering, shared-runtime helpers, AAR inspection, preflight wheel compatibility / report formatting, and example service behavior (start, 401 auth, 201 create, 200 list, persistence across restart, idempotent stop). Default offline run: **140 passed, 5 skipped**. With `PYMOBILE_LIVE_TESTS=1`: preflight tests pass, including pinned FastAPI stack, latest FastAPI flagged for missing `pydantic-core`, `examples/fastapi_v2` resolved through the wheelhouse, and a local `pymobile wheel` index supplying a native wheel.
- Build: `pymobile bind` with AGP 9.3.1 + Gradle 9.5.0 produces a 9.0 MB single-ABI `arm64-v8a` AAR for the stdlib example with the M6.5 self-hosted runtime.
- Pure-Python dependency: adding `requirements = ["idna==3.10"]` is resolved by pymobile preflight and packaged into the payload wheels directory.
- Native wheels built from source for CPython 3.14 / Android:
  - `pydantic-core 2.50.5`: `pydantic_core-2.50.5-cp314-cp314-android_24_arm64_v8a.whl` (2.3 MB) and `..._android_24_x86_64.whl` (2.5 MB)
  - `orjson 3.13.0`: `orjson-3.13.0-cp314-cp314-android_24_arm64_v8a.whl` (about 287 KB) and `..._android_24_x86_64.whl` (about 295 KB)
  - Both export their `PyInit_*` symbols and depend on `libpython3.14.so`; all live in `examples/fastapi_v2/wheels/` and resolve through `wheelhouse = "wheels"`.
- FastAPI (pure-Python stack): `examples/fastapi_core` (`fastapi==0.120.0` + `pydantic==1.10.24` + `uvicorn==0.34.0`, Python 3.13) builds a 12.5 MB single-ABI AAR and passes on device: Python 3.13.16 runtime, routes return 200/401/201/200, `PYMOBILE_TEST_RESULT: PASS`.
- FastAPI (latest + pydantic v2): `examples/fastapi_v2` (`fastapi==0.170.2` + `pydantic==2.14.4` + `pydantic-core 2.50.5` + `orjson==3.13.0` + `uvicorn==0.58.0`, Python 3.14) builds a 26.3 MB dual-ABI AAR, verified on both targets:
  - Physical device (Huawei DIO-AN00, Android 12, `arm64-v8a`): `/health` returns `200 {"status":"ok","version":"0.1.0","python":"3.14.8","orjson":"3.13.0"}`, no token → `401`, `POST` → `201`, `GET` → `200`, `PYMOBILE_TEST_RESULT: PASS`.
  - Emulator (`notes_test` AVD, Android 16, `x86_64`): building the consumer with `-Pabi=x86_64` produces the same PASS with the same `/health` payload.
- Consumer app: `tests/android-consumer` adds the AAR only via `implementation files("...aar")` and builds successfully.
- yt-dlp core + PocketTube app (`examples/ytdlp_core`, `apps/pockettube`), verified on the physical device (Huawei DIO-AN00, Android 12, `arm64-v8a`):
  - `pymobile preflight` resolves `yt-dlp==2026.12.12` and `certifi==2026.11.20` as `pure pypi`; `pymobile bind --abis arm64-v8a` builds a 17.5 MB AAR (24.6 MB dual-ABI) with the generated `YtdlpCore` bridge.
  - Release APK is 26.5 MB; app boots into Flutter, starts the embedded core (`YtdlpCore.start`) and the About sheet reports yt-dlp `2026.12.12`, Python `3.14.8`, core `0.1.0`, ffmpeg `not bundled`.
  - Direct media URLs served through `adb reverse`: analyze, download, live progress (`13%`, `567 KB of 4.3 MB · 133 KB/s · 28s left`), completion and library persistence all work; a 400 KB mp4 and two 4.3 MB mp4 files were saved and listed.
  - Bilibili (`BV1GJ411x7h7`): analyze lists 3 audio-only formats (204/103/44 kbps) and 12 merge-only formats are hidden with the ffmpeg notice; downloading the 44 kbps `.m4a` appears in the library as `M4A · 44 kbps · 1.1 MB` (the same service path run on the host produces a 1,167,163-byte AAC file, confirmed with `ffprobe`).
  - AcFun (`ac35457073`): analyze lists 6 single-file HLS video formats with estimated sizes; starting the smallest showed live progress; cancelling moved the job to "Needs attention" (`Download cancelled.`) with a working Dismiss action.
  - Library actions: `openFile` resolves to an external app chooser via `FileProvider`, share opens the system share sheet, delete asks for confirmation and removes the file, and the library survives app restarts.
  - Tests: 49 host tests pass (4 network-gated skipped), `flutter analyze` is clean, 10 Flutter tests pass.

- icrawler core + PicPocket Flutter app (`examples/icrawler_core`, `apps/picpocket`), verified on the same device (Huawei DIO-AN00, Android 12, `arm64-v8a`); historical results before the Expo conversion:
  - `pymobile preflight` (Python 3.13) resolves `icrawler==0.6.10` and its pure-Python dependencies from PyPI plus `lxml 5.3.0`, `pillow 11.0.0` and `pyyaml 6.0.3` as native wheels from the previous runtime index; `pymobile bind --abis arm64-v8a` built a 15.9 MB AAR with the generated `IcrawlerCore` bridge.
  - Release APK is 24.8 MB; the app boots, `IcrawlerCore.start` launches CPython 3.13.16 + icrawler 0.6.10, and the About sheet reports `icrawler_core 0.1.0`, `icrawler 0.6.10`, `Python 3.13.16`, `Bing, Baidu`, `60 per search`.
  - Bing search for `cat` (24 requested): live status card with progress and Cancel, then 23 images (one slow host failed) rendered in the grid; opening the sleeping-cat image shows the viewer with `Bing · 1280 × 851 · 357 KB`. Saving shows the `Saved to collection` snackbar, switches the bookmark to filled teal and adds a saved badge to the grid tile.
  - Baidu search for `cat` (12 requested): 12/12 images downloaded and displayed in about 15 seconds; the job reports `finished` as soon as the requested count arrives (the status card disappears immediately) instead of waiting for slow image hosts to time out in icrawler's downloader threads.
  - Cancel: a 48-image Bing search for `mountain sunrise` cancelled mid-flight shows `Search cancelled — showing 12 of 48 images.` with the partial grid kept on screen.
  - Collection: saved images appear newest first with dimension badges (observed `910 × 388`, `626 × 544`, `1080 × 1080`); tapping opens the viewer with Share and Remove from collection. Share opens the system share sheet (Honor chooser) for the `FileProvider` URI; Remove asks for confirmation, deletes the copy, shows `Removed from collection` and falls back to the `Nothing saved yet` empty state with a `Discover images` button.
  - Persistence: after `am force-stop` and relaunch, saved images are still listed in the Collection tab (two-image collection during the first pass; the Baidu-saved image on the final build).
  - Tests: 67 host tests pass (4 network-gated skipped), `flutter analyze` is clean, 7 Flutter tests pass. (This was the Flutter PicPocket implementation, before the Expo conversion described below.)

- icrawler core + PicPocket Expo app (current, verified on the Huawei DIO-AN00, Android 12, `arm64-v8a`):
  - PicPocket was converted from Flutter to Expo/React Native to cover a second UI stack alongside the Flutter PocketTube app. `modules/icrawler` is a local Expo native module wrapping the generated `IcrawlerCore`, `PymobileFiles` and `PymobileForegroundService` classes; `android/` is generated by `yarn expo prebuild --platform android --no-install` and the AAR comes from `examples/icrawler_core`.
  - The `arm64-v8a` release APK is 30 MB (single ABI, one `libpython3.13.so`, one `assets/index.android.bundle`). It builds within an 8 GB machine using the config plugin/script overrides (Gradle `-Xmx1536m`, Kotlin daemon `-Xmx768m`, `org.gradle.parallel=false`, `workers.max=2`, release R8 minify off).
  - Verified on device: the app boots and `/health` reports `icrawler_core 0.1.0`, `icrawler 0.6.10`, Python `3.13.16`, engines `bing, baidu`; a Bing `cat` search streams 24 images into the grid, shows the generated foreground notification with a Cancel action, keeps running after Home, and clears the notification after the app resumes and polls the completed job; Collection save, Share via the `PymobileFiles` content URI, Remove confirmation, empty state, and persistence across `am force-stop`/restart all work.
  - UI fixes verified on device: `react-native-safe-area-context` keeps the header, bottom tabs and modal viewer controls clear of the status/navigation bars, and the global `expo-status-bar` light style keeps status icons readable on the dark theme.
  - Build: `cd apps/picpocket && ./scripts/build-android.sh arm64` (or `x86_64`); `yarn typecheck` passes for TypeScript strict mode. Not yet verified: the Expo app on `x86_64` emulator, iOS, or other Android versions.

- Shared runtime, dual-core and Maven (M5), verified on emulator and physical device:
  - `pymobile runtime build --python 3.14 --abis arm64-v8a` produced an 11.9 MB runtime AAR (`cp314-arm64-v8a`; `x86_64` 12.8 MB) containing `PymobileRuntimeHost`; `pymobile bind --shared-runtime` produced a 57 KB `qilv_core` feature AAR (typed bindings + extras) and a 4.9 MB `fastapi_v2_core` feature AAR (`pydantic-core`/`orjson` recipe wheels), both with only `classes.jar`, manifest/metadata and one `assets/pymobile/cores/<core>.imy`.
  - `tests/dual-core-consumer` built a 27 MB debug APK with one runtime AAR and both features; the APK contains exactly one `libpython3.14.so` and one previous-runtime bootstrap asset (pre-M6.5), plus both feature assets. It logged `PYMOBILE_DUAL: qilv 200 {"python":"3.14.8"}`, `PYMOBILE_DUAL: fastapi_v2 200 {"python":"3.14.8","orjson":"3.13.0"}`, `PYMOBILE_DUAL_RESULT: PASS qilv=200 echo=true fastapi_v2=200` and `PYMOBILE_TEST_RESULT: PASS` on the `arm64-v8a` Huawei DIO-AN00 (Android 12).
  - `pymobile publish` wrote all six AAR/POM/checksum sets (runtime/qilv/fastapi for `arm64-v8a` and `x86_64`) to a local Maven repository; the same consumer resolved the two feature POMs and transitive runtime from that Maven repository with Gradle on `arm64-v8a` (Huawei device) and `x86_64` (`notes_test` emulator, API 36), logging the same PASS on both.
  - Tests: offline suite 130 passed, 5 skipped, including `tests/test_runtime_artifact.py` and `tests/test_publish.py`.
- Lifecycle and native helpers (M4), verified on emulator and physical device:
  - `[android.extras]` generates `PymobileFiles` + `PymobileFileProvider`, `PymobileMedia`, `PymobilePermissions` and `PymobileForegroundService` in each core's namespace and auto-merges their manifest entries. `pymobile_recovery` adds `JobJournal`, which marks active jobs `interrupted` after process death.
  - `examples/qilv_core` enables all extras; `examples/ytdlp_core` enables files, permissions, foreground service and recovery (persisting jobs in `jobs.json` and exposing interrupted jobs through `/api/v1/jobs`); `examples/icrawler_core` enables files, MediaStore, permissions and foreground service.
  - `tests/android-consumer` ran with the extended all-extras AAR on the `x86_64` `notes_test` emulator (Android 16) and the `arm64-v8a` Huawei DIO-AN00 (Android 12): both logged `PYMOBILE_TYPED_RESULT: PASS`, `PYMOBILE_EXTRAS_RESULT: PASS files=ok, media=image+video, permissions=ok, service=started+cancelled`, and `PYMOBILE_TEST_RESULT: PASS`.
  - Both apps were migrated (PicPocket was Flutter at this point and was later converted to Expo): no `androidx.core` or per-app `FileProvider`/`file_paths.xml`; the foreground service syncs with active jobs, requests notification permission, and PocketTube forwards cancel actions and renders `interrupted` jobs as needing attention. At M4 `flutter analyze` was clean and Flutter tests passed (10 PocketTube, 7 PicPocket).
  - PocketTube `arm64-v8a` release APK (26.5 MB) built with the migrated AAR and ran on the physical device: the core answered `/health`, `/api/v1/jobs`, `/api/v1/files` (200); a throttled local MP4 download started the foreground service (`pymobile_jobs_ytdlpcore` notification titled `Downloading`, `isForeground=true`); pressing Home kept the process and job polling alive; after `am force-stop` and relaunch the library showed `Needs attention` with `Interrupted when the app process stopped`, confirming the recovery path end to end.
  - Flutter PicPocket `arm64-v8a` release APK (24.8 MB) built with the migrated AAR and ran on the physical device: the core answered `/health` and `/api/v1/library` (200); starting a Bing `cat` search showed the foreground notification (`pymobile_jobs_icrawlercore`, `Searching cat`, `isForeground=true`); pressing Home kept the process alive while polling/downloading results continued, and the notification disappeared when the search finished.
  - Tests: offline suite 122 passed, 5 skipped, including `tests/test_extras.py` (config, manifest merge, generated helpers, recovery) and the updated `tests/test_ytdlp_core.py`. Cookbook: [`docs/background-work.md`](docs/background-work.md).

- Native wheel pipeline + index (2026-12-30, verified on device and emulator with a local PEP 503 index):
  - `pymobile wheel build` built 16 wheels from `recipes/`: `orjson 3.13.0` and `pydantic-core 2.50.5` (CPython 3.14, maturin), `lxml 6.2.1`, `pillow 13.0.0` and `pyyaml 6.0.5` (CPython 3.14 and 3.13, setuptools) for `x86_64` and `arm64-v8a`, against static `zlib`, `libxml2`, `libxslt`, `libjpeg-turbo` and `libyaml` built by CMake library recipes. All pass `pymobile wheel verify` (tags, ELF machine, 16 KB pages, `PyInit_*`, allowed `DT_NEEDED`).
  - `pymobile wheel index` turned them into a local PEP 503 index; `pymobile preflight` on a copy of `examples/fastapi_v2` without a wheelhouse reported `pydantic-core` and `orjson` as `native index <path>`, and `examples/icrawler_core` on Python 3.13 reported `lxml 6.2.1`, `pillow 13.0.0` and `pyyaml 6.0.5` as `native index <path>` for both ABIs.
  - G1 closure: `pymobile bind` on a `fastapi_v2` copy with only `index_url` (no `wheelhouse`) produced a 27.6 MB dual-ABI AAR whose `pydantic-core` and `orjson` came from the local index. A minimal Java consumer logged `HTTP 200 {"status":"ok","version":"0.1.0","python":"3.14.8","orjson":"3.13.0"}` and `PYMOBILE_TEST_RESULT: PASS` on the `arm64-v8a` Huawei DIO-AN00 (Android 12) and the `x86_64` `notes_test` emulator (Android 16, API 36).
  - `pymobile bind --abis arm64-v8a` on an `icrawler_core` copy with only `index_url` produced a 21.0 MB AAR using `lxml 6.2.1`, `pillow 13.0.0` and `pyyaml 6.0.5` from the local index. A minimal consumer health check reported `python 3.13.16` / `icrawler 0.6.10`, and a Bing search for `cat` (`limit 1`) reached `state=finished, found=1` with a decoded 284x177 image (`PYMOBILE_TEST_RESULT: PASS`) on the Huawei device. The earlier `x86_64` `icrawler_core` index build (20.4 MB) packaged into PicPocket (29.8 MB release APK) on the `notes_test` emulator launched, returned 200 for `/health` and `/api/v1/library`, and served images 0-21+ for a Bing `cat` search.
  - Still open: the public GitHub Pages index deploy (Pages configuration + `PYMOBILE_DEPLOY_PAGES=true`) has not been run; the CMake/Meson stretch recipe is not started.
  - App fix found during M1 baseline checks: `MainActivity` kept `corePort`/`coreToken` as instance fields while the Python service keeps its token in process state, so activity recreation/retry could get 401s; both apps now keep the executor, port and token in a process-wide companion object and wait up to 60 s for `/health` on slow cold starts. Verified by the PicPocket `x86_64` emulator run above.
  - Tests: offline suite 90 passed, 5 skipped; live preflight suite 16 tests pass; `flutter analyze` clean and Flutter tests pass for both apps after the fix. Details and recipe reference: [`docs/wheel-recipes.md`](docs/wheel-recipes.md). CI: `.github/workflows/wheel-farm.yml` was exercised with manual dispatch for `orjson` on CPython 3.14 (both ABIs): both build jobs and the index job succeeded and uploaded `wheels-x86_64`, `wheels-arm64-v8a` and `wheel-index` artifacts; the Pages deploy job stays skipped until `PYMOBILE_DEPLOY_PAGES=true`.

- M6.1 clean-runtime spike (2026-12-30, verified on the `arm64-v8a` Huawei DIO-AN00 and the `x86_64` `notes_test` emulator):
  - `experiments/m6_runtime_spike` replaces the previous runtime in a minimal app with the cached official CPython 3.14.8 PEP 738 Android prefix, a 9 KB `libpymobile_bridge.so`, and a Java `PymobileRuntime.start/call` API over an extracted stdlib zip. It builds a single-ABI AAR and debug APK per target.
  - Size: the spike AAR is 9,635,492 B (9.19 MiB) on `arm64-v8a` vs 12,479,913 B (11.90 MiB) for the M5 baseline runtime AAR (-2.71 MiB), and 9,907,077 B (9.45 MiB) vs 12,754,428 B (12.16 MiB) on `x86_64` (-2.72 MiB). All `.so` `PT_LOAD` segments in both ABIs are 16 KB aligned (`0x4000`) and `zipalign -c -P 16 4` passes on both APKs.
  - Device: fresh launch 778 ms vs 563 ms for the baseline (1.38x, gate 1.5x; extraction 534 ms, Python start 68 ms, first call 176 ms); warm restart 287 ms vs 460 ms (0.62x); warm call average 4 us. `platform.python_version()` returns `3.14.8`, `json.loads` returns a dict, and `JSONDecodeError` maps to `IllegalArgumentException`.
  - Emulator: functional checks pass on both apps; Python start is 551 ms fresh / 502-1374 ms warm vs baseline 4271-5192 ms fresh / 3391 ms warm, but stdlib extraction on the software emulator takes 8.7-10.7 s and dominates first launch. Gate G3 is **GO for M6.2**, conditional on reducing first-start payload extraction; details in `experiments/m6_runtime_spike/README.md`.
  - Not verified in the spike: rebuilding CPython from source in this experiment, native extension wheels/`ssl`/`sqlite3` under the new bridge, multi-core sharing, or production `pymobile` integration.

- M6.2 clean-runtime payload and loading (2026-12-30, verified on the `arm64-v8a` Huawei DIO-AN00 and the `x86_64` `notes_test` emulator):
  - `experiments/m6_runtime_spike` now packages a versioned payload under `assets/pymobile/<payload_id>/` with a compressed `stdlib.zip` (2.64 MB, `pymobile_loader.py` at the zip root), a pure-Python `m6probe` wheel and the native `orjson` wheel; 52 non-test stdlib `lib-dynload` `.so` modules and flattened `orjson.orjson` `.so` are in `jniLibs`.
  - `PymobilePayload` verifies SHA-256 while copying assets into a temp directory, writes a `.complete` stamp, renames atomically into `filesDir/pymobile/payloads/<payload_id>/`, reuses verified installs, repairs damaged ones (`reused=false repaired=true`), cleans stale payload/temp/legacy directories, and reports missing assets or SHA-256 mismatches without leaving temp files. A custom meta-path finder loads extension modules from `nativeLibraryDir` (Android 10+ W^X; consumer sets `useLegacyPackaging=true`).
  - Device results: fresh payload install 55 ms; Python start 211 ms; first call 360 ms; total 626 ms vs 563 ms baseline (1.11x). Warm payload reuse 17 ms; warm restart PASS. Error tests and stale cleanup (`stale_removed=3`) PASS.
  - Emulator results: fresh payload install 1447 ms, Python start 2149 ms, first call 1460 ms; total 5056 ms vs baseline 4271-5192 ms, resolving M6.1's 9.2-12.0 s extraction cost. Warm restart PASS.
  - `m6probe.selftest()` passes on both targets: `ssl` OpenSSL 3.5.9, `sqlite3` 3.53.4, `_lzma`, `_bz2`, `ctypes` libc `getpid`, `hashlib` SHA-256, `orjson` native module, and the pure-Python wheel loaded from its `.whl` path. M6.2 spike AAR is 9.44 MiB (`arm64-v8a`) and 9.70 MiB (`x86_64`), still below the M5 baseline runtime AAR. Gate G3 stays PASS; next is M6.3.
  - Not verified in M6.2: a full APK-to-APK upgrade with a different payload id (stale/upgrade paths were simulated directly), native wheels beyond `orjson`, and production `pymobile` integration.

- M6.3 clean-runtime native bridge and typed codegen (2026-12-30, verified on the `arm64-v8a` Huawei DIO-AN00 and the `x86_64` `notes_test` emulator):
  - `generate_bindings(config, runtime="jni")` generates the same M3 typed Java API (POJOs, enums, containers, Optional, async futures, handles, callbacks, `PymobileException`) against `io.github.intersetwq.pymobile.runtime.*`; the default golden output was updated to the pymobile backend and tests cover both the default and legacy `runtime="jni"` alias.
  - `PymobileBridge`/`PymobileObject` implement a JNI handle table with deterministic `PymobileScope` release of temporaries, persistent class handles, callback bridging (JNI env attach/detach), Python traceback propagation via `PyException`, and per-call `PyGILState` handling. `experiments/m6_runtime_spike/typed-app` packages `qilv_core` as a wheel and runs the same typed verification as the M3 consumer with no Android/Java changes.
  - Results: M3 typed API PASS on arm64 and x86_64; stress PASS (`concurrent=160 reentrant=5 exceptions=200 handle_cycles=100`, native handles `4/4/4` on arm64 and `3/3/3` on x86_64), including re-entrant callbacks and `openHandleCount()==0`. M6.2 spike regression PASS after moving `PymobilePayload` into the runtime package.

- M6.4 clean-runtime platform layer (2026-12-30, verified on the `arm64-v8a` Huawei DIO-AN00 and the `x86_64` `notes_test` emulator):
  - Added the built-in `pymobile_android` Python module (static JNI in `libpymobile_bridge.so`) over `PymobilePlatform`, `PymobilePlatformService` and `PymobileFileProvider`: context/dirs/SDK, connectivity, notifications, runtime permissions with callbacks, foreground service start/update/cancel/stop, FileProvider URIs/open/share, MediaStore export, and runtime manifest permissions/provider/service. Java `IllegalArgumentException`/`IOException` map to `ValueError`/`OSError`.
  - Decision: curated in-house JNI wrapper instead of vendored `pyjnius` (MIT) - no Java reflection or extra native dependency, about 52 KB added to the arm64 spike AAR (9,948,244 B, 9.49 MiB). API and rationale: [`docs/platform.md`](docs/platform.md).
  - Results: `PYMOBILE_M6_PLATFORM_RESULT: PASS` on both targets, covering permission granted/sync and async-denied callbacks through `Activity.onRequestPermissionsResult`, foreground cancel callback, FileProvider readback and outside-path rejection, `share_file` chooser launch, MediaStore PNG save/read/cleanup, and notification post/active/cancel; typed bridge and stress tests still pass (`4/4/4` arm64, `3/3/3` x86_64) and the M6.2 spike regression passes. Not verified: `open_file` launch separately (shares the tested FileProvider path), MediaStore API 24-28 legacy branch, arbitrary Java interop (not provided). M6.5 then completed the production port and removed the earlier backend.

- Typed bindings and callbacks (2026-12-30, verified on emulator and physical device):
  - `[bind]` exports in `examples/qilv_core/pymobile.toml` generate `QilvClient`, POJO `Track`, enum `TrackStatus`, `AutoCloseable` handle `TrackStore`, callback interfaces `OnProgressCallback` / `MakeFormatterCallback`, and `PymobileException` alongside the existing `QilvCore` HTTP bridge. Parsing is AST-only (project code is never imported) and unsupported syntax fails before Gradle with `path:line` errors.
  - `pymobile bind --abis x86_64` and `--abis arm64-v8a` each built a 12.5 MB `qilv_core` AAR (typed metadata recorded); the consumer debug APK is 23.6 MB on `x86_64`.
  - `tests/android-consumer` ran on the `x86_64` `notes_test` emulator (Android 16) and the `arm64-v8a` Huawei DIO-AN00 (Android 12): HTTP checks (`/health` 200, no-token 401, create 201, list 200) plus typed create/list/find/delete, dataclass/enum/list/dict/bytes/Optional conversions, callbacks in both directions, `CompletableFuture` wrappers, `ValueError`/`TypeError` mapping via `PymobileException` (type, message, traceback), and a `TrackStore` handle (constructor, methods, properties, debug leak report, idempotent close, use-after-close rejection) all passed. Both targets logged `PYMOBILE_TYPED_RESULT: PASS` and `PYMOBILE_TEST_RESULT: PASS`.
  - Tests: offline suite 115 passed, 5 skipped, including golden Java output and validation-error tests in `tests/test_bindings.py`; `tests/test_config.py` covers `[bind]` parsing. Guide: [`docs/bindings.md`](docs/bindings.md).

M6.5 not verified: x86_64 emulator runs of `fastapi_core`, `fastapi_v2` and `icrawler_core` (M6.5 x86_64 verification covered `qilv_core` and the shared dual-core app; all five examples were built/run on arm64, and earlier runtime versions verified the other x86_64 paths); split-mode native wheels that bundle extra shared libraries outside `jniLibs`; GitHub Packages uploads and GPG signing in `pymobile publish` (only local Maven layout, POM and checksums were exercised); the MediaStore API 24-28 legacy save path (verification targets run API 31/36); the foreground-service Cancel notification action through the UI on device (the helper cancel listener is exercised by `tests/android-consumer`; PocketTube wires it to `/api/v1/jobs/<id>/cancel` and PicPocket's search is too short to test reliably); Kotlin usage of the generated extras snippets as standalone compiled samples (PocketTube and PicPocket call the helpers from Kotlin, but the README/build-time snippets are illustrative); full PocketTube/PicPocket UI runs against M6.5 AARs (the AARs/consumer checks were rebuilt; earlier app UI runs are marked historical); Android versions/OEM ROMs beyond the two targets above; pinch-to-zoom gestures by an automated test (the Expo PicPocket viewer intentionally has none); typed bindings outside the documented subset in [`docs/bindings.md`](docs/bindings.md); `open_file` chooser/viewer launch and the MediaStore API 24-28 legacy branch as noted in [`docs/platform.md`](docs/platform.md).

## Dependency preflight

`pymobile bind` runs dependency preflight before Gradle, turning a slow packaging failure into a readable report in seconds. The pre-build report can be skipped with `bind --skip-preflight` (packaging still resolves the wheels it needs); run standalone with `pymobile preflight`.

Preflight resolves the full transitive graph of `requirements` / `requirements_file` for the target Python version, `min_sdk` and ABI, classifying each package as:

- `pure`: pure-Python wheel from PyPI;
- `native`: Android wheel matching the target (PyPI `android_*` tag, configured index, local `.whl`, or `wheelhouse`);
- problems: no usable wheel (sdist only / desktop wheels only / partial ABI coverage / version conflict), with the dependency chain and a fix hint.

Sample output for latest FastAPI without a `pydantic-core` wheel:

```
Dependency preflight (Python 3.13, minSdk 24, ABIs arm64-v8a)
  ok      fastapi            0.170.2  pure    pypi
  ...
Problems (1):
  - pydantic-core (required by: fastapi 0.170.2 -> pydantic 2.14.4)
      version 2.50.5 has no wheel compatible with CPython 3.13 on Android (arm64-v8a); ...
      hint: pydantic v2 requires this Rust extension and no Android wheel exists. Pin pydantic==1.10.24 together with a FastAPI release that supports pydantic v1 (for example fastapi==0.120.0).
Preflight result: problems found; payload packaging would fail.
```

Implementation notes:

- The worker (`pymobile/_preflight_worker.py`) runs under the build-machine Python and reuses pip's vendored `packaging` for PEP 508 parsing, version specifiers and marker evaluation; the main tool stays dependency-free.
- Results are cached in `<project>/.pymobile/cache/preflight/` for 24 hours (subsequent runs are sub-second). The worker prefers IPv4 and uses gzip to stay usable on broken-IPv6 / slow networks.
- Network/worker failures report `skipped` in standalone `preflight`; `bind` needs a resolved wheel list and stops with an error when resolution cannot complete (a local wheelhouse/index with only local files works offline).
- Exact pins (e.g. `pydantic-core==2.50.5`) fetch only that release's metadata instead of huge full indexes.
- **Local `.whl`**: paths in `requirements` (relative to project root or absolute) are validated and their `Requires-Dist` metadata feeds the graph; they show as `native local`, with a warning when incompatible with the target.
- **Wheelhouse**: `[python] wheelhouse = "wheels"` is scanned by preflight and selected wheels are copied directly into the runtime payload; preflight matches each wheel against the target Python / ABI / `min_sdk` and shows selected ones as `native wheelhouse`. Multiple ABIs of the same package in one directory cover multi-ABI builds automatically.
- Preflight is an approximate resolver (no full backtracking solver); it catches "definitely unbuildable" graphs early, and payload packaging re-checks wheel compatibility and SHA-256 digests.

## Notable libraries and FastAPI

What can be guaranteed depends on whether the package contains native extensions:

- **Pure-Python packages** (`py3-none-any` or pure wheel on PyPI): install and package normally; still worth a device import smoke test per package.
- **Native packages**: usable when an Android wheel comes from a configured `pymobile wheel` index, a local `.whl`/`wheelhouse`, or a wheel published with an Android platform tag. pymobile packages binary Android wheels only and never builds from source during `bind`. The recipes in `recipes/` cover `orjson`, `pydantic-core`, `lxml`, `Pillow` and `PyYAML`; preflight reports missing native wheels with a recipe hint.

### FastAPI results

| Stack | Result |
| --- | --- |
| `fastapi==0.170.2` + `pydantic==2.14.4` + local `pydantic-core 2.50.5` + `orjson==3.13.0` + `uvicorn==0.58.0` (Python 3.14) | **Works; verified on device and x86_64 emulator** (`examples/fastapi_v2`) |
| `fastapi==0.120.0` + `pydantic==1.10.24` (pure Python) + `uvicorn==0.34.0` (Python 3.13) | **Works; verified on device** (`examples/fastapi_core`) |
| Latest `fastapi` without a `pydantic-core` wheel | Rejected by preflight with a `pydantic-core` recipe/index hint; pymobile packages binary Android wheels only |

pydantic v1 is in maintenance mode; new projects should follow `examples/fastapi_v2`. The local `pydantic-core`/`orjson` wheels currently cover `arm64-v8a` + `x86_64` on CPython 3.14 only.

### Native wheels: recipes and the `pymobile wheel` index

Native dependencies are built from declarative recipes in [`recipes/`](recipes/) with `pymobile wheel`; the old standalone PyO3 shell scripts were replaced by these recipes. Recipe format, backends, CPython prefix setup and index rules are documented in [`docs/wheel-recipes.md`](docs/wheel-recipes.md).

```bash
python3 -m pymobile wheel build lxml --python 3.14 --abis x86_64
python3 -m pymobile wheel verify dist/wheels/lxml-*.whl --python 3.14 --abis x86_64
python3 -m pymobile wheel index dist/wheels --output index/simple
```

What the pipeline provides:

- **Library recipes** build static C libraries with CMake (or autotools) per ABI into a sysroot and prune shared objects so wheels link them in: `zlib 1.3.1`, `libxml2 2.13.5` (iconv/ICU/zlib/lzma disabled), `libxslt 1.1.43` (profiler enabled for lxml), `libjpeg-turbo 3.0.4`, `libyaml 0.2.5`.
- **Python recipes** build wheels with `maturin` (Rust/PyO3: `orjson 3.13.0`, `pydantic-core 2.50.5`) or `setuptools` (C/C++ extensions: `lxml 6.2.1`, `pillow 13.0.0`, `pyyaml 6.0.5`) using a target sysconfig shim, NDK clang and `-Wl,-z,max-page-size=16384`. CPython 3.14 uses the official python.org Android embeddable prefix; CPython 3.13 uses a prefix built from the CPython 3.13 source tree (`Android/android.py`, NDK 28.2, API 24).
- **`pymobile wheel verify`** checks wheel tags against Python / ABI / minSdk, ELF machine type, 16 KB page alignment, exported `PyInit_*` symbols and allowed `DT_NEEDED` libraries (system libraries plus `libpython`).
- **PEP 503 index**: `pymobile wheel index` writes `index.html`, `<project>/index.html` and copies wheels to the index root with `#sha256=` links. Projects use it through `[python] index_url`, `extra_index_urls` and `bundled_index = true`. Preflight checks local `.whl`/wheelhouse first, then configured indexes, then PyPI, and shows `index <url>` as the source; `bind` downloads the selected wheels directly into the runtime payload.
- **CI wheel farm**: [`.github/workflows/wheel-farm.yml`](.github/workflows/wheel-farm.yml) builds and verifies selected recipes per ABI (weekly schedule or manual dispatch), assembles the index artifact and can deploy it to GitHub Pages when the repository variable `PYMOBILE_DEPLOY_PAGES` is `true`.

Verified on 2026-12-30 from the recipes on this machine (`x86_64` + `arm64-v8a`): all five Python wheels build for CPython 3.14 and pass `wheel verify`; `lxml`, `pillow` and `pyyaml` also build for CPython 3.13 (against a CPython 3.13.16 prefix built from source) on both ABIs.

| Package | Wheel size `x86_64` / `arm64-v8a` | Native dependencies in `.so` |
| --- | --- | --- |
| `orjson 3.13.0` | 289 KB / 280 KB | `libpython3.14.so`, `libdl.so`, `libc.so` |
| `pydantic-core 2.50.5` | 2.4 MB / 2.2 MB | `libpython3.14.so`, `libm.so`, `libdl.so`, `libc.so` |
| `lxml 6.2.1` | 6.0 MB / 5.8 MB | `libpython3.14.so`, `libz.so`, `libm.so`, `libdl.so`, `libc.so` (libxml2/libxslt static) |
| `pillow 13.0.0` | 1.4 MB / 1.5 MB | `libpython3.14.so`, `libz.so`, `libm.so`, `libdl.so`, `libc.so` (libjpeg-turbo static) |
| `pyyaml 6.0.5` | 266 KB / 262 KB | `libpython3.14.so`, `libm.so`, `libdl.so`, `libc.so` (libyaml static) |

CPython 3.13 wheel sizes: `lxml` 5.9 MB (`x86_64`) / 5.7 MB (`arm64-v8a`), `pillow` 1.4 MB / 1.5 MB, `pyyaml` 264 KB / 260 KB. Known limits of the first recipes: `lxml`'s libxml2 is built without iconv, so only its built-in encodings (UTF-8/UTF-16/ISO-8859-1/ASCII) are available; Pillow is built with JPEG and zlib only (no WebP/TIFF/Freetype/AVIF); CPython 3.13 wheels need a locally built CPython 3.13 Android prefix (built by `pymobile` itself only in M6).

### Common libraries cheat sheet (based on dependency type)

- Expected to work (pure Python; verify per package on device): `flask`, `requests`, `httpx`, `starlette`, `uvicorn` (base), `jinja2`, `SQLAlchemy` (pure-Python mode), `Django` (pure Python + stdlib `sqlite3`).
- Native wheels in `recipes/` cover `orjson`, `pydantic-core`, `lxml`, `Pillow` and `PyYAML` for the configured Python versions/ABIs; other native packages need a compatible Android wheel added to the configured index or wheelhouse.
- Built by `pymobile wheel` recipes: `pydantic-core 2.50.5`, `orjson 3.13.0`, `lxml 6.2.1`, `Pillow 13.0.0`, `PyYAML 6.0.5` (`arm64-v8a` + `x86_64`; CPython 3.14; CPython 3.13 for lxml/Pillow/PyYAML).
- Still unavailable without a recipe: `curl-cffi`, `pandas`, `torch`, `tensorflow`, and anything depending on subprocesses / a JS runtime (for example yt-dlp's full YouTube support).

## yt-dlp and the PocketTube app

[`examples/ytdlp_core`](examples/ytdlp_core) shows that a well-known pure-Python package works through the same pipeline with no new native wheels:

```toml
[package]
name = "ytdlp_core"
module = "ytdlp_core"

[android]
namespace = "io.github.intersetwq.pymobile.ytdlpcore"
java_class = "YtdlpCore"
abis = ["arm64-v8a"]
python_version = "3.14"

[python]
requirements = ["yt-dlp==2026.12.12", "certifi==2026.11.20"]
```

- `pymobile preflight` classifies both requirements as `pure pypi`; no local wheel or wheelhouse is needed.
- `pymobile bind -p examples/ytdlp_core --abis arm64-v8a` produces a 17.5 MB single-ABI AAR (24.6 MB for both ABIs).
- The generated `YtdlpCore` bridge starts a stdlib `ThreadingHTTPServer` on 127.0.0.1 with Bearer-token auth. The Python side drives yt-dlp in background threads: `POST /api/v1/info` returns metadata and classified formats, `POST /api/v1/download` starts a job, and `/api/v1/jobs`, `/api/v1/jobs/<id>/cancel`, `/api/v1/files`, `/api/v1/files/<id>/content` and `DELETE /api/v1/files/<id>` cover progress, cancellation and the persisted file library (`library.json`).

[`apps/pockettube`](apps/pockettube) is a Flutter app built on that AAR:

- **Download tab**: paste a link, analyze it, inspect title/thumbnail/metadata, pick a single-file video+audio format or an audio-only format. Formats that need ffmpeg to merge separate streams are hidden and reported in a notice.
- **Library tab**: live progress cards (percent, bytes, speed, ETA, cancel), failed/cancelled cards with yt-dlp's message, and saved files that can be opened through the generated `PymobileFiles` helper, shared via the system share sheet, or deleted. `library.json` survives restarts, and unfinished jobs are marked `interrupted` on the next launch through `pymobile_recovery`. A generated foreground service keeps active downloads alive in the background with a cancel action; the notification is shown only while jobs are active.
- **Build**: `cd apps/pockettube && ./scripts/build-android.sh arm64` (or `x86_64`) builds the AAR, copies it into `android/app/libs/`, and produces a 26.5 MB release APK one ABI at a time.
- **Engine limits** (also shown in the app's About sheet): no ffmpeg, so split DASH/HLS video+audio streams cannot be merged (Bilibili video formats are hidden and only its audio-only formats download; AcFun's single-file HLS formats are offered); no JavaScript runtime, so yt-dlp's YouTube challenge solving is disabled and the site was not reachable from the test network; pure-Python dependencies only (no `curl-cffi`, `brotli` or `pycryptodomex` extras); no subprocesses.

## icrawler and the PicPocket app

[`examples/icrawler_core`](examples/icrawler_core) shows the other dependency path: a library with native dependencies satisfied by the bundled `wheels/` wheelhouse (built with the repository recipes).

```toml
[package]
name = "icrawler_core"
module = "icrawler_core"

[android]
runtime = "pymobile"
namespace = "io.github.intersetwq.pymobile.icrawlercore"
java_class = "IcrawlerCore"
abis = ["arm64-v8a", "x86_64"]
python_version = "3.14"

[python]
wheelhouse = "wheels"
requirements = ["icrawler==0.6.10"]
```

- `icrawler` 0.6.10 (MIT, last release 2025-02) is an image-crawler framework with built-in Bing, Baidu and Google image search crawlers. It depends on `requests`, `beautifulsoup4`, `lxml`, `Pillow` and `PyYAML`.
- Targeting **Python 3.14** uses the official PEP 738 prefix plus the bundled `wheels/` wheelhouse: `pymobile preflight` reports `lxml 6.2.1`, `pillow 13.0.0` and `pyyaml 6.0.5` as `native wheelhouse` (and the pure-Python packages from PyPI).
- `pymobile bind -p examples/icrawler_core --abis arm64-v8a` produces a 21,202,298 B (20.2 MiB) AAR with the generated `IcrawlerCore` bridge and the self-hosted runtime payload.
- The Python core (`icrawler_core.service`) runs icrawler's Bing/Baidu crawlers in a worker thread, subclasses `ImageDownloader` to report every completed file and to honour cancellation, and keeps search results in an ephemeral cache. `POST /api/v1/search` starts a job, `GET /api/v1/search/<id>` returns the growing image list, `POST /api/v1/search/<id>/cancel` stops it, and `/api/v1/library` (`POST`, `GET`, `DELETE`, `.../content`) manages saved copies persisted in `library.json`. Starting a new search cancels the old one and clears its cache.

[`apps/picpocket`](apps/picpocket) is the Expo (React Native) app built on that AAR, with a local Expo native module (`modules/icrawler`) wrapping `IcrawlerCore`, `PymobileFiles` and `PymobileForegroundService`:

- **Discover tab**: keyword search with a Bing/Baidu switch and a 12/24/36/48 result picker; live status card with progress and Cancel; a 3-column grid that fills in as images arrive; tap for a full-screen viewer with a Save to collection button. Active searches start the generated foreground service notification.
- **Collection tab**: saved images in a grid with dimension badges; Share opens the Android share sheet through the generated `PymobileFiles` helper, Remove asks for confirmation and deletes the file; empty, loading and error states included. The collection survives restarts. The AAR enables `PymobileMedia`, currently exercised by the consumer verification app rather than the UI.
- **About**: core, icrawler and Python versions from `/health`, plus engines and limits.
- **Build**: `cd apps/picpocket && ./scripts/build-android.sh arm64` (or `x86_64`) builds the AAR, copies it into `modules/icrawler/android/libs/`, runs `yarn install --frozen-lockfile`, `yarn expo prebuild --platform android --no-install`, and builds the release APK with Gradle one ABI at a time.
- **UI stack coverage**: PocketTube stays Flutter; PicPocket is Expo/React Native. See [`apps/picpocket/README.md`](apps/picpocket/README.md) for the module layout and verification.
- **Limits**: results are scraped from public Bing/Baidu image search pages, so page changes or captchas surface as zero results or an error message; icrawler's Bing parser only extracts `.jpg` URLs; searches run in the app process (kept alive by the foreground service while active) and stop if Android kills it; files stay in app-private storage (`filesDir/icrawler/`) and leave the app via Share.

## Background work and native helpers

Both example apps migrated from hand-written Android glue to `[android.extras]` in `pymobile.toml`. A core opts in to generated helpers that ship inside its AAR:

```toml
[android.extras]
files = true               # PymobileFiles + self-contained PymobileFileProvider
media_store = true         # PymobileMedia (save images/videos to MediaStore)
permissions = true         # PymobilePermissions (Java/Python callbacks)
foreground_service = true  # PymobileForegroundService (dataSync, cancel action)
recovery = true            # pymobile_recovery.py JobJournal in the AAR
```

`pymobile bind` merges the helper manifest fragment (provider, service, permissions), copies `pymobile_recovery.py` into the AAR when `recovery` is enabled, and emits helper classes in the core's Java namespace. See [`docs/background-work.md`](docs/background-work.md) for the cookbook: sharing/opening files through read-only `filesDir`/`cacheDir` URIs, saving to the gallery, runtime permission callbacks, foreground-service lifecycle and Android 12+ start restrictions, and the JSON job journal/recovery pattern.

## Shared runtime and Maven

`pymobile` can split the runtime from feature cores so one CPython runtime serves several AARs in an app:

```bash
pymobile runtime build --python 3.14 --abis arm64-v8a -o dist
pymobile bind -p examples/qilv_core --abis arm64-v8a --shared-runtime \
  --runtime-aar dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar -o dist/qilv
pymobile publish dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar --repo-dir dist/maven
pymobile publish dist/qilv/qilv_core-0.1.0-android.aar --repo-dir dist/maven
```

The runtime AAR carries CPython, the stdlib payload, `libpymobile_bridge.so`, the platform layer and `PymobileRuntimeHost`; feature AARs carry the generated Java classes plus `assets/pymobile/cores/<core>.imy` (pure app/dependency files) and native wheel `.so` modules in `jni/<abi>/`. At runtime the host extracts each feature to `filesDir/pymobile/cores/<core>/<sha256>/` and prepends it to the shared interpreter's `sys.path`. `pymobile publish` writes Maven layout with AAR, POM, metadata properties (`pymobile.python.version`, `pymobile.abi`, `pymobile.runtime.version`) and checksums; feature POMs depend on the matching `pymobile-runtime-<classifier>` artifact. `--url`/`--username`/`--password` target a remote Maven repository such as GitHub Packages and `--gpg-key` adds detached `.asc` signatures. Conflict rules, upgrade notes, limits and verified results are in [`docs/shared-runtime.md`](docs/shared-runtime.md); the verification app is [`tests/dual-core-consumer`](tests/dual-core-consumer).

## Scope and limitations

- **Android only; guaranteed scope is pure Python + stdlib plus native wheels from recipes, configured indexes, or local `.whl` files.** `sqlite3`, `ssl`, `ctypes` and other CPython stdlib C modules come from the self-hosted CPython runtime and are verified (`sqlite3`/`http.server`). Third-party native packages need a compatible Android wheel; pymobile never builds from source during `bind`.
- **Native wheels must match the target**: Python major.minor, ABI and `min_sdk` must match `[android]`; wheels built by `pymobile wheel` target API 24 and rely on `libpython3.14.so` (or `libpython3.13.so` for 3.13). The recipe pipeline currently covers `pydantic-core`, `orjson`, `lxml`, `Pillow` and `PyYAML`; `icrawler_core` resolves its native wheels from its bundled wheelhouse.
- **No iOS**: needs `Python-Apple-support` + Swift bridge + `.so` → signed framework post-processing, plus in-process adapters (no subprocess, JavaScriptCore, certifi). Planned for a later version.
- **One self-contained runtime per app**: either embed one self-contained AAR or one shared runtime AAR plus multiple feature AARs; do not embed two self-contained runtime AARs in the same app. Set `packaging.jniLibs.useLegacyPackaging = true` so native extension modules are visible in `nativeLibraryDir`.
- **Size floor**: stdlib + CPython + OpenSSL/SQLite runtime means roughly 10+ MB per ABI; heavy local wheels add more (fastapi_v2 dual-ABI AAR is 26.3 MB). Not comparable to a 2 MB Go hello world; single-ABI plus stdlib trimming helps.
- **Runtime constraints** (inherited from CPython on Android): GIL; no subprocesses; most of `multiprocessing` unavailable (use `multiprocessing.dummy`); `HOME` is the app's private directory; SSL uses the bundled certifi CA set instead of the system store; no console/TTY.
- **Network needed for builds**: first build downloads AGP/NDK/CMake from Google/Maven, the CPython 3.14 prefix for the configured ABI, and requirements from PyPI/configured indexes; preflight/wheel recipes need PyPI/index access.
- **Tooling versions**: generated projects are pinned to AGP 9.3.1 + Gradle 9.5.0 + Java 17; change constants in `pymobile/__init__.py` and templates to upgrade.
- **Licenses**: [`NOTICE`](NOTICE) inventories the PSF, MIT, BSD, Apache, ISC/HPND and MPL-2.0 components; each metadata JSON records the exact Python package license rows read from wheel metadata. GPL/AGPL classifiers and SPDX terms are rejected during packaging. See [`docs/migration.md`](docs/migration.md) for the backend migration and [`docs/platform.md`](docs/platform.md) for the curated platform API.

## Repository layout

```
pymobile/
├── pymobile/
│   ├── cli.py            # bind / preflight / inspect / doctor
│   ├── config.py         # pymobile.toml parsing and static validation
│   ├── bindings.py       # AST annotation parser and typed Java code generator
│   ├── extras.py         # generated Android helpers: files/media/permissions/service
│   ├── runtime_artifact.py # shared runtime AAR build, feature split, runtime host
│   ├── publish.py        # Maven layout, POM/properties, checksums, remote PUT hooks
│   ├── runtime/pymobile_recovery.py  # JobJournal copied into AARs with recovery=true
│   ├── templates.py      # Gradle project + Java bridge generation
│   ├── android.py        # build pipeline, Gradle invocation, AAR inspection
│   ├── preflight.py      # preflight orchestration and report rendering
│   ├── _preflight_worker.py  # dependency resolver worker (runs under build Python)
│   ├── wheel.py          # wheel build (maturin/setuptools), native library builds, verify, index
│   ├── wheel_recipes.py  # recipe.toml loading and validation
│   ├── elf.py            # minimal ELF64 inspector for wheel verification
│   └── templates/gradle-wrapper/   # Gradle 9.5.0 wrapper (from the standard distribution)
├── examples/qilv_core/   # acceptance example: qilv-style pure-Python service core
├── examples/fastapi_core/ # FastAPI with pydantic v1 (pure Python, Python 3.13)
├── examples/fastapi_v2/  # latest FastAPI + pydantic v2 + local pydantic-core/orjson wheels
├── examples/ytdlp_core/  # yt-dlp downloader service core (loopback HTTP API, stdlib + yt-dlp)
├── examples/icrawler_core/ # icrawler image search core (Bing/Baidu, Python 3.13 + bundled native wheels)
├── apps/pockettube/      # Flutter Android app consuming the ytdlp_core AAR
├── apps/picpocket/       # Expo/React Native app consuming the icrawler_core AAR
├── recipes/              # wheel recipes: orjson, pydantic-core, lxml, pillow, pyyaml + C libraries
├── docs/wheel-recipes.md # recipe format, backends, CPython prefix setup, index rules
├── docs/bindings.md     # typed bindings config, type mapping, callbacks, limits
├── docs/background-work.md # foreground service, recovery, file/media/permission helpers
├── docs/shared-runtime.md # shared runtime, multi-core and Maven guide
├── scripts/ci-emulator-smoke.sh  # local/CI single-command x86_64 emulator smoke test
├── .github/workflows/    # tests, preflight-live, build-aar, emulator-smoke, wheel-farm
├── tests/
│   ├── test_config.py
│   ├── test_bridge.py
│   ├── test_inspect.py
│   ├── test_preflight.py
│   ├── test_service_host.py
│   ├── test_extras.py    # extras config, manifest merge, generated helpers, recovery
│   ├── test_runtime_artifact.py # shared runtime ids, split AAR, split codegen
│   ├── test_publish.py   # Maven layout, POM dependency, checksums
│   ├── test_ytdlp_core.py # format classification + ytdlp_core HTTP service (fake yt-dlp)
│   ├── test_icrawler_core.py # validation + icrawler_core HTTP service (fake icrawler)
│   ├── test_wheel.py     # recipes, index, wheel verify, CLI, config index options
│   ├── android-consumer/ # minimal Android app consuming an AAR (device/emulator verification)
│   └── dual-core-consumer/ # one runtime + qilv_core + fastapi_v2_core (M5 verification)
├── pyproject.toml
├── ROADMAP.md            # milestones, schedule, gates, and exit criteria
└── README.md
```

Pipeline:

```
pymobile.toml + src/<module>/
        │  pymobile bind
        ▼
<project>/.pymobile/android/          # generated Gradle project (pymobile-core library module)
        │  pymobile payload builder + AGP 9.3.1 + Gradle 9.5.0 + NDK/CMake
        ▼
dist/<name>-<version>-android.aar     # classes.jar (bridge + runtime) + assets/pymobile + jni/<abi>/
```

## Roadmap

The full plan, schedule, gates, and exit criteria are in [`ROADMAP.md`](ROADMAP.md). In short:

1. **M1 - CI spine**: host tests plus an `x86_64` emulator smoke test on every push.
2. **M2 - Native wheel pipeline and own index**: manifest-driven recipes (`lxml`, `Pillow`, `PyYAML`, `pydantic-core`, `orjson`, then C/C++/Rust packages), a self-hosted PEP 503 wheel index, and preflight/bind resolution from it.
3. **M3 - Typed bindings and callbacks**: generated Java APIs (handles, dataclasses, exceptions, callbacks) so cores can be called directly, gomobile-style, alongside the loopback HTTP mode.
4. **M4 - Lifecycle and native helpers**: foreground service, task recovery, share/file/MediaStore/permission templates so apps stop hand-writing Android glue.
5. **M5 - Shared runtime, multi-core, Maven**: one CPython per app hosting several cores, plus versioned Maven artifacts (implemented: `pymobile runtime build`, `pymobile bind --shared-runtime`, `pymobile publish`).
6. **M6 - Runtime independence**: our own CPython-for-Android payload, packaging, JNI bridge and curated platform layer; the third-party plugin/runtime dependency is removed (M6.5 in progress: production port and audit).
7. **M7 - Device matrix and 1.0**: automated arm64 device plus x86_64 emulator regression, release engineering, v1.0.0.

Beyond 1.0: iOS and desktop targets from the same `pymobile.toml`.
