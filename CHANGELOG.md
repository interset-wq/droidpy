# Changelog

All notable changes to `droidpy` are documented here. Artifact
versions of the examples and apps are independent of the tool version.

## [Unreleased]

### Added

- Opt-in bridge call profiling: generated Java/Kotlin clients record per-entry
  call/error counts and timing (`calls`, `errors`, `totalNanos`, `avgNanos`,
  `maxNanos`) through `DroidpyProfiler`, and `DroidpyDiagnostics` exposes
  `setProfilingEnabled`, `isProfilingEnabled`, `resetProfiling`,
  `profilingReport` plus a `profiling` section in `report()` /
  `formatReport()`. Profiling is disabled by default and skips timers and
  stats bookkeeping when off. Verified in `tests/android-consumer` on the
  arm64 Huawei DIO-AN00 (Android 12) and `x86_64` API 36 emulator
  (`DROIDPY_PROFILE_RESULT: PASS calls=3 errors=1 entries=2`,
  `DROIDPY_TEST_RESULT: PASS`), with host golden tests for generated Java and
  Kotlin and an `x86_64` Kotlin fixture AAR build; offline suite 209 passed,
  5 skipped.
- `examples/ytdlp_core` now showcases more droidpy surfaces: all curated
  `[android.extras]` are enabled (`media_store`, `documents`, `clipboard`,
  `notifications`, `device` in addition to `files`, `permissions`,
  `foreground_service` and `recovery`), typed Kotlin bindings expose
  `YtdlpClient.ytDlpVersion`, `extractorCount`, `searchExtractors` (returning
  the `ExtractorInfo` data class list) and `hostPing`, and the service supports
  `<data_dir>/cookies.txt` through `cookiefile` plus `/api/v1/cookies` and
  optional Python-to-Java host events.
- PocketTube gained an Engine tab showing generated runtime diagnostics,
  device/platform extras, SAF `cookies.txt` import/removal, the 1,755-entry
  yt-dlp extractor catalog via direct Kotlin bindings, a controlled
  Python-to-Java callback demo, diagnostics copy/share and a channel-aware
  status notification. Library files gained MediaStore/SAF export and source
  link copy; URL paste uses `DroidpyClipboard`. Verified on the arm64 Huawei
  DIO-AN00 and covered by host and Flutter tests.

## [1.0.0] - 2026-12-31

### Added

- Self-hosted app smoke expansion: `scripts/ci-app-smoke.sh` builds one
  single-ABI app APK, clears data, installs/launches it, waits for the
  PocketTube/PicPocket core-initialization marker, and for ReadLater locates
  and taps `Offline sample` through UIAutomator and requires
  `READLATER_SAMPLE_RESULT: PASS`. `device-smoke.yml` and
  `emulator-smoke.yml` now run ReadLater, PocketTube and PicPocket smoke after
  the `hello_core` consumer smoke (sequential one-ABI builds; timeouts raised
  to 75/60 minutes). Verified locally on the x86_64 API 36 emulator (all
  three apps) and the arm64 Huawei DIO-AN00 (ReadLater).
- Startup benchmarking helpers: `scripts/benchmark-app-startup.sh` captures
  cold/warm payload, Python-init and optional app-ready timings from
  `DroidpyBridge` logcat lines on an attached device/emulator; the Android
  consumer also accepts `--es benchmark 1` to measure `HelloCore.version()`
  and typed `HelloClient.greet` bridge-call throughput. First measurements
  and the startup-optimization before/after are recorded in
  `docs/benchmarks.md`.
- Optional stdlib trimming via `[python] stdlib_exclude = [...]` in
  `droidpy.toml`: relative module/directory paths are omitted from
  `stdlib.zip` (for example `unittest`, `xmlrpc`, `pydoc.py`), changing the
  payload id so upgrades replace the payload cleanly. The default already
  omits test suites, `idlelib`, `tkinter`, `venv`, `ensurepip`, `curses` and
  `lib2to3`; removing modules an app imports fails with `ImportError`.
- Hosted CI app-build matrix (`.github/workflows/app-builds.yml`): compiles
  single-ABI `x86_64` release APKs for all three UI stacks with the existing
  droidpy build scripts -- PocketTube (Flutter/ytdlp_core), PicPocket
  (Expo/React Native/icrawler_core) and ReadLater (Kotlin Compose/
  trafilatura_core) -- then verifies each `SHA256SUMS` file and audits the
  corresponding AAR against the offline advisory database.
- Kotlin-first typed bindings via `[bind] language = "java" | "kotlin" |
  "both"` (default `"java"`). `kotlin` emits Kotlin `object` clients with
  `suspend fun <name>Await(...)` wrappers alongside `CompletableFuture`
  `*Async` methods, `data class` POJOs with nullable types and defaults,
  `AutoCloseable` class handles, `fun interface` callback lambdas, and
  `DroidpyException` with `pythonType`/`pythonMessage`/`pythonTraceback`
  properties. `both` keeps the Java API and adds the Kotlin API in the
  `<namespace>.kt` subpackage. Generated projects rely on AGP 9 built-in
  Kotlin compilation and keep `com.android.library` as the only plugin.
  Golden Kotlin tests and a `build-aar` Kotlin compile job cover the output;
  `examples/trafilatura_core` and `apps/readlater` now use the generated
  Kotlin client and suspend extraction calls.
- Project scaffolding via `droidpy new <name> --template compose`: generates
  a stdlib core (`start`/`stop`/`version` plus typed `greet`), `droidpy.toml`
  with Kotlin bindings, a Kotlin Jetpack Compose activity that calls
  `greetAwait` and shows runtime diagnostics, Gradle 9.5.0 wrapper,
  low-memory `gradle.properties`, and `scripts/build-android.sh` (one ABI per
  invocation).
- Runtime diagnostics and debugging helpers: payload manifests record
  `droidpy_version`; `DroidpyDiagnostics.report()/reportJson()/formatReport()`
  report runtime/core/Python versions, payload id, wheel list/mode, loaded
  native modules, preloaded shared libraries and live handles; generated
  bridge classes expose `diagnostics()`; `DroidpyDebug.format(context, error)`
  adds Python tracebacks for `DroidpyException` only in debuggable builds.
- Controlled Python-to-Java host callbacks:
  `DroidpyPlatform.registerHost(name, callback[, mainThread])`,
  `unregisterHost`, `hasHost`, `hostCount` and `clearHosts` expose an explicit
  named handler to `droidpy_android.call_host(name, method, *args)` without
  arbitrary class lookup or Java object handles. Arguments/results convert
  through the existing JSON-like bridge value set; the GIL is released while
  Java code runs (allowing reentrant calls into Python), optional main-thread
  dispatch posts through the main `Looper`, and host registry ownership plus
  Java callback JNI global references are observable through
  `DroidpyDiagnostics` (`hostCallbacks`, `javaCallbackRefs`) and
  `DroidpyBridge.liveCallbackRefCount()` for lifecycle/leak checks.
- Expanded curated platform API (`droidpy_android` and `DroidpyPlatform`)
  with SAF document pick/open/create helpers, persistent URI permission and
  content-URI copy helpers, clipboard read/write and share-text chooser,
  notification channels with channel-aware notification ids, and device/
  network metadata (network type, battery level/charging, app version/code,
  device model). New `[android.extras]` flags `documents`, `clipboard`,
  `notifications` and `device` generate matching Java/Kotlin helper classes
  (`DroidpyDocuments`, `DroidpyClipboard`, `DroidpyNotifications`,
  `DroidpyDevice`) without requiring the Python runtime to start. Verified
  through `tests/android-consumer` on the arm64 device and x86_64 emulator.
- `droidpy inspect --app <dir> [--abi ABI]` checks app Gradle module, wrapper,
  `useLegacyPackaging`, `minSdk`, ABI filters, AAR references/ABIs, runtime
  layout and bridge class; `droidpy doctor` runs the same app check when
  `app/build.gradle(.kts)` exists. `docs/scaffolding.md` documents the
  generated API, threading rules and debugging workflow.
- Reuse prebuilt Android wheels from custom indexes such as Flet
  (`https://pypi.flet.dev`): platform-only shared-library wheels
  (`py3-none-android_24_*`, e.g. `flet-libjpeg`, `flet-libcpp-shared`) are
  accepted by preflight and `wheel verify`; preflight reads `Requires-Dist`
  from the selected index wheel's `METADATA` so Flet's support packages are
  resolved automatically; wheel builds are preferred by highest build tag.
  Verified with `numpy 2.5.4` from Flet on arm64 device and `x86_64` emulator
  (including `libc++_shared.so` preloading via the existing bundled-library
  pipeline).
- Opt-in pure-wheel extraction via `[python] wheel_files = "extract"` (the
  default remains `"zip"`). The payload manifest records the mode, payload ids
  include it, and the runtime atomically unpacks wheels into a versioned
  `site-packages` directory with reuse and cleanup so libraries that read
  package data through filesystem paths work unmodified.
- `examples/trafilatura_core` now uses extracted pure wheels and no longer
  needs the `ConfigParser`/`importlib.resources` workaround for trafilatura's
  `settings.cfg`.
- Native wheel recipes for CPython 3.14 (`aiohttp 3.14.5`, `frozenlist 1.8.0`,
  `multidict 7.3.0`, `propcache 0.5.4`, `yarl 1.25.1`, `zstandard 0.26.0`,
  `cffi 2.1.1`) plus a static `libffi 3.8.3` library recipe, the
  `examples/aiohttp_core` bundled-index example and `tests/aiohttp-consumer`;
  the probe also calls `libc.so` through `cffi` and passes on both ABIs.
- Native `cryptography 51.0.1` recipe with a static `openssl 3.5.10` library
  recipe and `openssl` library build backend. `droidpy wheel verify`, payload
  packaging and the runtime loader now support `.abi3.so` extensions; maturin
  builds prepare host `build_requires` (host `cffi` for cryptography) and pass
  `PYO3_PYTHON`, `--interpreter` and dependency `PKG_CONFIG_PATH`. The
  `aiohttp_core` probe now checks AESGCM, SHA-256 and Ed25519 with
  `cryptography` on device and emulator.
- `droidpy wheel index` now writes `licenses.json` and `NOTICE` from wheel
  metadata and rejects GPL/AGPL wheels; `wheel-farm` auto-discovers recipes and
  deploys the index to GitHub Pages (`DROIDPY_DEPLOY_PAGES=true`).
- Shared-runtime feature AARs now package extra shared libraries bundled in
  native wheels (`pkg.libs/*.so`) as namespaced
  `jni/<abi>/libdroidpy_dep_<core>__<lib>.so` files instead of rejecting them.
  `droidpy_loader.py` preloads them with `RTLD_GLOBAL` before extensions and
  rejects collisions when two features bundle the same original library name.
  `droidpy wheel verify` accepts bundled libraries referenced by DT_NEEDED.

- Supply-chain artifacts: every `droidpy bind`/`runtime build` now writes a
  deterministic CycloneDX 1.5 SBOM (`<stem>.cdx.json`) and license/NOTICE
  summary (`<stem>.NOTICE`) beside the metadata sidecar from the selected
  wheels, including wheel SHA-256 properties and runtime components. Added
  `droidpy sbom` (regenerate SBOM/NOTICE for existing artifacts) and
  `droidpy audit` (offline advisory matching against the bundled starter
  `droidpy/advisories.json` or `--advisory-db FILE`); the `build-aar` CI job
  audits each built AAR. Verified on the existing trafilatura/aiohttp/
  icrawler/ytdlp/hello artifacts (no advisory matches; CycloneDX SBOM and
  NOTICE generated).
- Release engineering for reproducible artifacts and signing:
  AARs emitted by `droidpy bind`/`runtime build` and stamped shared-runtime
  feature AARs are rewritten with sorted entries, fixed timestamps/permissions
  and normalized nested `classes.jar`, making two clean builds bit-identical;
  app signing hooks read `DROIDPY_RELEASE_KEYSTORE`,
  `DROIDPY_RELEASE_KEYSTORE_PASSWORD`, `DROIDPY_RELEASE_KEY_ALIAS` and
  `DROIDPY_RELEASE_KEY_PASSWORD` (environment, Gradle properties or root
  `keystore.properties`) with debug-key fallback for demos, added to the
  Compose scaffold and the ReadLater/PocketTube/PicPocket apps; new
  `droidpy checksums` command writes/verifies `SHA256SUMS` for AAR/APK
  artifacts (used by the scaffold/ReadLater release scripts and the
  `build-aar` CI job); `scripts/verify-reproducible.sh` compares two clean
  `hello_core` AAR builds. Verified arm64-v8a AAR and consumer debug APK
  hashes were bit-identical across clean builds.
- Background execution and recovery hardening for Android 14+/15:
  generated `DroidpyForegroundService` and runtime `DroidpyPlatformService`
  catch rejected `startForeground` calls, handle both `Service.onTimeout`
  overloads (Android 15 `dataSync` budget) by notifying listeners and stopping,
  and expose `notificationsAllowed(context)` / `notifications_enabled()` with
  the Android 13+ `POST_NOTIFICATIONS` rule. `JobJournal` now treats
  `running` as an active state, ignores stale temp files, and documents the
  process-death recovery guarantees; `tests/android-consumer` adds start and
  recover modes to verify a background job continues after Home and recovers
  as `interrupted` after force-stop. `docs/background-work.md` records the
  WorkManager evaluation and the dependency-free foreground-service recipe.

### Changed

- Startup hot-path optimization: `droidpy_loader.prepare_site_packages` now
  reads each wheel entry in one operation and caches created directories
  during extraction, and the CPython bridge skips automatic `site` import and
  user-site probing (`site_import = 0`) because droidpy owns `sys.path`.
  On the arm64 Huawei DIO-AN00, ReadLater first-start wheel extraction dropped
  from 1,028 ms to 606 ms, cold Python initialization from 1,933 ms to
  1,375 ms, and warm initialization from 819 ms to about 738 ms; the full
  arm64 consumer smoke and ReadLater offline sample stayed green.
- Full AAR payload wheel assets no longer duplicate `.so` files that are
  already packaged in `jniLibs`; only pure Python source/metadata remains in
  each wheel asset. This shrinks the `aiohttp_core` AAR by about 5.8 MB
  (arm64/x86_64) and the clean debug APK by about 5.8 MB, and avoids
  extracting unused native files under `wheel_files = "extract"`.

### Fixed

- JNI Java-to-Python string conversion now combines UTF-16 surrogate pairs
  into Unicode code points, so non-BMP text (for example emoji) round-trips
  between Java `String` values, callbacks and Python without
  `UnicodeEncodeError`.
- `scripts/ci-wheel-farm.sh` now passes discovered recipe paths (not recipe
  display names) to `find_recipe`, so recipes whose name casing differs from
  their directory (such as `PyYAML` in `recipes/pyyaml`) are built instead of
  skipped, and unknown recipe names fail with a clear error.

## [0.2.0] - 2026-12-31

### Added

- Self-hosted CPython runtime payload: `droidpy` packages the CPython
  runtime libraries, `stdlib.zip`, app/dependency wheels and native extension
  modules into a versioned payload with a SHA-256 manifest.
- Generated JNI bridge (`libdroidpy_bridge.so`) and typed Java bindings backed
  by `DroidpyBridge`, `DroidpyObject`, `DroidpyScope` and `PyException`.
- Curated Python-to-Java platform module `droidpy_android` and generated
  Android extras (`files`, `media_store`, `permissions`, `foreground_service`,
  `recovery`).
- Shared runtime feature AARs plus Maven publishing (`droidpy runtime build`,
  `droidpy bind --shared-runtime`, `droidpy publish`).
- `droidpy wheel build|verify|index` recipe pipeline and self-hosted PEP 503
  index support for `pydantic-core`, `orjson`, `lxml`, `Pillow`, `PyYAML` and
  `regex`.
- Dependency preflight and packaging for local `.whl` files, `wheelhouse`,
  configured indexes and PyPI, with SHA-256 verification, GPL/AGPL rejection
  and per-artifact license metadata.
- `NOTICE` license inventory and migration/reference docs for bindings,
  background work, platform APIs, shared runtime, wheel recipes and migration.
- Store `TMPDIR`/`tempfile.tempdir` under the app's private files directory.

### Fixed

- Release (non-debuggable) app installs now load the self-hosted runtime.
  Android extracts only `lib*.so` entries from APK `lib/<abi>/` for release
  installs, so extension modules are packaged as
  `libdroidpy_ext_<module><EXT_SUFFIX>.so`; `zlib` is preloaded as a builtin
  before Python initialization so the compressed stdlib zip works, and the
  loader maps module names to the lib-prefixed files.
- AARs now ship R8/ProGuard consumer rules that keep the JNI platform classes
  and generated callback/API names for minified release apps.
- PocketTube waits up to 180 s for the first `/health` response so cold starts
  on slow or emulated devices no longer fail at 60 s.

### Changed

- `[android] runtime = "droidpy"` is the only supported runtime; generated
  Gradle projects apply only `com.android.library` and compile the bridge with
  the Android NDK/CMake. The previous third-party runtime and its package index
  were removed.
- `icrawler_core` now targets CPython 3.14 with bundled Android wheels for
  `lxml`, `Pillow` and `PyYAML`.
- CI `build-aar` and `emulator-smoke` jobs install NDK 28.2.13676358 and
  CMake 3.22.1 explicitly; `emulator-smoke` runs the x86_64 consumer smoke as
  an API 29 + 36 matrix.
- Added `examples/trafilatura_core` (`trafilatura` + `lxml` + `regex`) and the
  Kotlin Jetpack Compose app `apps/readlater`, which calls the generated
  `ReadClient` typed bindings to extract article text on-device.
- Replaced the previous stdlib track example with the minimal `hello_core` example
  (loopback health/greetings HTTP service plus typed `greet`, `echoBytes` and
  `failDemo`). FastAPI examples now use their own package names, namespaces
  and `FastapiCore`/`FastapiV2Core` bridge classes.

### Known limitations

- No arbitrary Java interop from Python; use generated `[bind]` bindings or
  the curated `droidpy_android` API.
- Consumer apps must set `packaging.jniLibs.useLegacyPackaging = true`
  (Expo: `expo.useLegacyPackaging=true`).
- Native dependencies must be prebuilt Android wheels; droidpy does not build
  wheels from source during `bind`.
- CPython 3.13 requires an externally built Android prefix; 3.14 downloads the
  official PEP 738 prefix automatically.

## [0.1.0]

Initial PyPI release under the earlier distribution name: `droidpy.toml`
config validation, dependency preflight,
Gradle project generation, loopback service bridge, typed bindings, Android
extras and self-contained AAR packaging for the example cores.
