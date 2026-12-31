# droidpy development plan (post-0.2.0)

Status: draft, 2026-12-31. Scope: from the current `main` (tool version 0.2.0,
released on PyPI 2026-12-31) to a 1.0 release and the first post-1.0
compatibility track.

This plan assumes the existing architecture and constraints stay in place:
one self-hosted CPython runtime per app, 64-bit ABIs (`arm64-v8a`, `x86_64`),
`minSdk 24`, Linux build hosts, single-ABI builds, ASCII/English repository
sources, and the M6/M7 verification standard (offline tests, real AAR/app
builds, arm64 device and x86_64 emulator checks).

## Baseline (2026-12-31)

- Tool version: 0.2.0 released on PyPI 2026-12-31 (the earlier 0.1.0
  release used the legacy distribution name).
- Verified examples: `hello_core`, `fastapi_core`, `fastapi_v2`, `ytdlp_core`,
  `icrawler_core`, `trafilatura_core`, `aiohttp_core`.
- Verified apps: PocketTube (Flutter), PicPocket (Expo/React Native),
  ReadLater (Kotlin Jetpack Compose).
- Native wheel recipes: `orjson`, `pydantic-core`, `lxml`, `pillow`, `pyyaml`,
  `regex`, `aiohttp`, `frozenlist`, `multidict`, `propcache`, `yarl`,
  `zstandard`, `cffi`, `cryptography` (plus `zlib`, `libxml2`, `libxslt`,
  `libjpeg-turbo`, `libyaml`, `libffi`, `openssl` library recipes).
- Offline suite: 193 passed, 5 skipped. Live preflight: 16 passed.
- Known gaps:
  - pure-Python wheels are imported from `.whl` zip files by default, so
    libraries that read package data with `Path(__file__)` or
    `configparser.read()` need explicit workarounds unless the project opts
    into `[python] wheel_files = "extract"` (P1.1, now verified);
  - `DROIDPY_DEVICE_RUNNER_JSON` and `DROIDPY_EMULATOR_RUNNER_JSON` are not
    configured, so the self-hosted smoke workflows still skip;
  - generated bindings are Java only (usable from Kotlin, but not Kotlin-first);
  - platform extras cover a fixed JNI surface; arbitrary Java interop is not
    provided;
  - release builds are verified but not bit-for-bit reproducible;
  - AAR/APK builds and app compile checks run locally, while CI builds only
    `hello_core` for AARs and does not compile the Compose app.

## Priorities

Order is deliberate: release the verified work first, then remove the largest
library-compatibility blockers, then improve the Kotlin developer experience
and platform surface, then harden release engineering for 1.0.

| Phase | Outcome | Effort (indicative) |
| --- | --- | --- |
| P0 | 0.2.0 released and current example committed | 0.5 ew |
| P1 | Broader Python compatibility (zip data, recipes, index, split native libs) | 2.0 ew |
| P2 | Kotlin-first bindings and project templates | 1.5 ew |
| P3 | Platform extras, controlled Java callbacks and background reliability | 1.5 ew |
| P4 | Release engineering, CI expansion, performance and v1.0 | 1.5 ew |

Effort is in engineer-weeks at ~0.6 FTE; re-baseline at each phase gate.
External dependencies are called out per task.

## P0 - Finish and ship 0.2.0

- [x] Commit and push `trafilatura_core`, `readlater`, `recipes/regex`, tests
      and documentation (arm64 device and x86_64 API 36 emulator checks
      passed; 300 s app extraction timeout for the slow software emulator).
- [x] Finalize `CHANGELOG.md` 0.2.0 date, run the release checklist in
      `docs/release.md`, and verify the release artifacts locally.
- [x] Configure the PyPI Trusted Publisher for the new `droidpy` distribution
      project (the earlier 0.1.0 release used the legacy name).
- [x] Publish 0.2.0 to PyPI with the `publish` workflow from `main`
      (2026-12-31; wheel/sdist checksums verified).
- [ ] Tag `v0.2.0` / create a GitHub release only if needed; publishing a
      release re-runs `publish.yml` and would fail because 0.2.0 is already
      on PyPI.
- [ ] Register self-hosted runners and set `DROIDPY_DEVICE_RUNNER_JSON`
      (arm64 device) and `DROIDPY_EMULATOR_RUNNER_JSON` (KVM x86_64), so
      `device-smoke` and the API 29 + 36 `emulator-smoke` matrix actually run
      in CI. Owner: external CI/runner setup.
- [x] Add a `readlater`/`trafilatura_core` build script and document the
      manual release-gate command (`apps/readlater/scripts/build-android.sh`);
      a hosted CI job for the Compose example is still open.

Exit: `v0.2.0` is published (with approval), CI smoke workflows run instead
of skipping, and the tree is clean and green.

## P1 - Python ecosystem compatibility

### P1.1 Pure-wheel package-data compatibility

Problem: pure wheels live in `.whl` zip archives on `sys.path`; package data
reads through `os.path`/`Path`/`configparser.read()` fail inside a zip even
though `importlib.resources` works. This affects real libraries beyond
trafilatura.

- [x] Add an opt-in configuration mode `[python] wheel_files = "zip"` or
      `"extract"` (default stays `"zip"`):
  - on first start, extract pure-Python wheels into a versioned directory
    under `filesDir/droidpy/payloads/<payload_id>/site-packages` atomically
    (temp directory + rename), or reuse the extracted tree when the payload
    id matches;
  - add the extracted directory to `sys.path` instead of the `.whl` paths;
  - delete stale payload directories on upgrade or provide a cleanup bound;
  - keep the existing zip path as default/fallback and support shared-runtime
    feature AARs in both modes.
- [x] Add runtime unit tests for both modes, reuse/stale-temp cleanup, unsafe
      wheel rejection, and loader top-level pure-import safety. Device/emulator
      checks use `trafilatura_core` in extracted mode without the explicit
      `ConfigParser` workaround; the host loader check also covers a synthetic
      wheel that reads `Path(__file__)` package data and a real `pytz` zoneinfo
      check from an extracted tree.
- [x] Document startup/storage costs in `docs/benchmarks.md`, the config
      option in `README.md`/`docs/troubleshooting.md`, and update
      `CHANGELOG.md`.
- Verified 2026-12-31 on the arm64 device and `x86_64` API 36 emulator:
  - 14 wheels extracted into `site-packages` (7,353,756 B arm64 /
    7,353,742 B x86_64); arm64 fresh initialization 1,455 ms (699 ms
    extraction) and warm initialization 817 ms with 0 ms extraction;
  - x86_64 software-emulated fresh initialization 71.5 s (31.9 s
    extraction), warm initialization 16.3 s (128 ms extraction);
  - ReadLater offline sample passed on both (`READLATER_SAMPLE_RESULT: PASS
    title=The Quiet Craft of Reading on Paper chars=1959`) with unmodified
    trafilatura; offline suite 165 passed, 5 skipped.
  - Default `wheel_files = "zip"` regression: rebuilt `hello_core` and the
    arm64 consumer smoke passed (`DROIDPY_TEST_RESULT: PASS`).

Exit: with `wheel_files = "extract"`, trafilatura works unmodified and no
package-data path/`configparser` workaround is required; default mode
regression tests pass; verified on arm64 device and x86_64 emulator.

### P1.2 Recipe expansion and prebuilt index

- [ ] Add recipes in priority order, timeboxing each (one ABI at a time):
  - tier 1: `cryptography` (Rust + static OpenSSL recipe deps), `cffi`,
    `zstandard`, `aiohttp`/`multidict` (native extensions):
    - [x] `zstandard 0.26.0`, `aiohttp 3.14.5`, `multidict 7.3.0`,
      `frozenlist 1.8.0`, `propcache 0.5.4`, `yarl 1.25.1` built and verified
      on arm64 device and x86_64 emulator;
    - [x] `libffi 3.8.3` static library recipe and `cffi 2.1.1` built for both
      ABIs, accepted by `droidpy wheel verify`, and exercised through the
      `aiohttp_core` probe on arm64 device and x86_64 emulator;
    - [x] `cryptography 51.0.1` (Rust + static `openssl 3.5.10` recipe deps),
      built for both ABIs as `cp314-abi3` wheels, accepted by
      `droidpy wheel verify`, and exercised through the updated `aiohttp_core`
      probe (AESGCM, SHA-256, Ed25519) on the arm64 Huawei DIO-AN00 and
      `x86_64` `notes_test` emulator;
  - tier 2 (only after tier 1 is verified): `numpy` (with an explicit BLAS
    decision), `greenlet`, and any library requested by users.
    - [x] Reuse Flet's prebuilt Android index (`https://pypi.flet.dev`) through
      droidpy's custom-index path: accept platform-only shared-library wheels
      (`py3-none-android_24_*`), read `Requires-Dist` from custom-index wheel
      `METADATA` during preflight, and prefer the highest wheel build tag.
      `numpy 2.5.4` plus `flet-libcpp-shared` resolved from the Flet index and
      passed arm64-v8a device and x86_64 API 36 emulator runs (linalg/FFT plus
      preloaded `libc++_shared.so`); `pillow 13.0.0` resolves its four
      `flet-lib*` dependencies. See `docs/wheel-recipes.md`.
    - [ ] `greenlet` (available on the Flet index for `cp314`/`android_24`;
      not yet runtime-tested in a droidpy payload).
- [x] Extend `scripts`/workflows so `wheel-farm` builds all recipes for
      CPython 3.14 on `x86_64` and `arm64-v8a` sequentially and uploads
      wheels per ABI (`scripts/ci-wheel-farm.sh`, `max-parallel: 1`).
- [x] Publish the generated PEP 503 index to GitHub Pages (Pages enabled,
      `DROIDPY_DEPLOY_PAGES=true`; 13 projects live at
      `https://interset-wq.github.io/droidpy/simple/`), keep
      `bundled_index = true` in `fastapi_v2`/new examples, and verified a
      clean-cache `droidpy preflight` + `bind` resolves seven native wheels
      (`aiohttp`, `cffi`, `frozenlist`, `multidict`, `propcache`, `yarl`,
      `zstandard`) from that index with no local wheelhouse.
- [x] Add license/NOTICE entries automatically from the index build and keep
      GPL/AGPL rejection (`licenses.json` + `NOTICE` in the index).

Exit: at least three new native wheels verified on device and emulator;
a clean machine can bind an example using only `bundled_index = true`; README
and `docs/wheel-recipes.md` list verified versions/sizes.

### P1.3 Split shared-runtime native libraries

- [x] Replace the current blanket rejection of native wheels with extra
      shared libraries in `--shared-runtime` mode:
  - [x] namespace extra `.so` files as
    `jni/<abi>/libdroidpy_dep_<core>__<original>.so` and ship them in the
    feature AAR's `jniLibs` (full AARs share the same packaging path);
  - [x] preload dependencies with `RTLD_GLOBAL` from `nativeLibraryDir`
    before extension imports and reject cross-feature original-library-name
    collisions with a clear error at Python initialization;
  - [x] add host tests for collision rejection (`DroidpyNativeFinder`) and
    packaging tests for a wheel carrying an extra shared library
    (`tests/test_payload.py`); `droidpy wheel verify` accepts bundled
    libraries referenced by DT_NEEDED.
- [x] Verify a dual-core app (`hello_core` + a native feature with an extra
      bundled shared library) on arm64 and x86_64.
      Verified 2026-12-31 with a synthetic `sharedprobe` wheel whose extension
      needs `libdroidpy_probe_dep.so`: on the arm64 Huawei DIO-AN00 (Android
      12) and `notes_test` x86_64 emulator (API 36), Python initialized with
      `preloaded=1` and logged
      `DROIDPY_DUAL_RESULT: PASS hello=200 greet=true
      probe=sharedprobe=1.0.0 value6=45` plus `DROIDPY_TEST_RESULT: PASS`.

Exit: shared-runtime feature AARs support native wheels with extra shared
libraries; conflicting library names fail with a clear collision error
(cross-feature collisions are detected at Python initialization because each
feature AAR is built independently).

## P2 - Kotlin-first developer experience

### P2.1 Kotlin binding generation

- [x] Add `[bind] language = "java" | "kotlin" | "both"` (default `java` for
      compatibility); generate idiomatic Kotlin:
  - [x] `data class` POJOs, nullable types, default-friendly constructors;
  - [x] `suspend fun` wrappers (`*Await`) for exported functions/methods in
    addition to the existing `CompletableFuture` `*Async` API;
  - [x] handle wrappers implementing `AutoCloseable` usable with `use {}`;
  - [x] callback parameters exposed as Kotlin `fun interface` lambdas;
    `Flow`-based progress wrappers are not generated yet;
  - [x] `DroidpyException` with Python `pythonType`/`pythonMessage`/
    `pythonTraceback` properties.
- [x] Extend golden tests with Kotlin output and compile the generated Kotlin
      in a consumer app (`build-aar` compiles the Kotlin fixture; `language =
      "kotlin"` and `"both"` built for `x86_64`).
- [x] Migrate `apps/readlater` to the generated Kotlin client and keep the
      Java consumer tests green (arm64 device offline sample passed through
      `ReadClient.extractHtmlAwait` on 2026-12-31).

Exit: golden Kotlin files pass compile checks; `ReadLater` uses generated
Kotlin bindings and passes arm64 device verification.

### P2.2 Scaffolding and diagnostics

- [x] Add a project scaffolding command (for example
      `droidpy new <name> --template compose`) that creates a core module,
      `droidpy.toml`, a Compose activity and a build script following the
      `apps/readlater` structure (`droidpy/scaffold.py`; core package with
      stdlib `start`/`stop`/`version` plus `greet`, Kotlin bindings, Compose
      activity showing diagnostics, Gradle wrapper, `scripts/build-android.sh`,
      offline tests in `tests/test_scaffold.py`).
- [x] Add a diagnostics surface for app developers: a runtime health/version
      report (core version, Python version, loaded wheels/native modules,
      payload id), a way to display `DroidpyException` tracebacks in debug
      builds, and a `droidpy inspect`/doctor check for app integration
      (`DroidpyDiagnostics`, generated bridge `diagnostics()`, `DroidpyDebug`,
      `droidpy_loader` diagnostics state, `droidpy inspect --app`, `doctor`
      app check; offline tests in `tests/test_inspect.py`,
      `tests/test_runtime_loader.py`, `tests/test_runtime_artifact.py`).
- [x] Document the generated API, threading rules and debugging workflow in
      `docs/scaffolding.md`, `docs/bindings.md`, `docs/troubleshooting.md` and
      the root README.

Exit: the scaffolded project builds and runs on the arm64 device and x86_64
emulator; docs cover the workflow.

Verified 2026-12-31: `droidpy new scaffold-demo --template compose` built an
arm64-v8a release AAR (9,436,398 B) / APK (15,837,479 B) that ran on the
Huawei DIO-AN00 (Android 12, API 31) and logged
`SCAFFOLD_RESULT: PASS greeting=Hello, droidpy!` with diagnostics payload
`cp314-arm64-v8a-adcf211f2cd2`, CPython 3.14.8, wheel list and native modules;
the x86_64 debug AAR (9,692,392 B) / APK (19,122,775 B) ran on the API 36
`notes_test` emulator (`cp314-x86_64-ab9de85410f3`) and also produced a
debug Python traceback (`SCAFFOLD_RESULT: FAIL ValueError: name is required`)
and UI diagnostics card. Offline suite: 193 passed, 5 skipped.

## P3 - Platform extras and background reliability

### P3.1 Expand the curated platform API

- [x] Extend `droidpy_android` and generated Java/Kotlin extras with the
      most requested operations, each tested in `android-consumer`:
  - [x] SAF document picker/open/save helpers with persistent URI permission
    handling and stream/copy helpers (beyond the current private-file
    `DroidpyFiles`): `pick_document`, `create_document`,
    `persist_uri_permission`, `release_uri_permission`,
    `copy_content_to_file`, `copy_file_to_content`; generated
    `DroidpyDocuments`;
  - [x] clipboard read/write and share-text chooser: `set_clipboard`,
    `get_clipboard`, `share_text`; generated `DroidpyClipboard`;
  - [x] notification channels and channel-aware notifications:
    `create_notification_channel`, `notification_channel_exists`, optional
    channel/id for `notify`/`cancel_notification`; generated
    `DroidpyNotifications`;
  - [x] basic device/network metadata (network type, battery state, app
    version): `network_type`, `battery_level`, `is_charging`,
    `app_version`, `app_version_code`, `device_model`; generated
    `DroidpyDevice`.
- [x] Keep the fixed native surface auditable; every new operation updates
      `DroidpyPlatform`, the JNI C module, docs and tests.

Exit: new helpers pass consumer checks on arm64 and x86_64; manifest
permissions are documented; no arbitrary Java reflection is introduced.

Verified 2026-12-31: `tests/android-consumer` on the arm64-v8a Huawei
DIO-AN00 (Android 12) and the x86_64 API 36 `notes_test` emulator logged
`DROIDPY_PLATFORM_RESULT: PASS metadata=ok clipboard=ok channels=ok copy=ok
picker=py-cancel+extra-cancel` and `DROIDPY_TEST_RESULT: PASS` (existing
extras also passed). SAF picker open and create/cancel callbacks, clipboard
round-trip with a non-BMP emoji, channels and notification ids, MediaStore
content copies and text sharing were exercised through both `droidpy_android`
and the generated extras. Offline suite: 193 passed, 5 skipped.

### P3.2 Controlled Python-to-Java callbacks

- [x] Provide a narrow, explicit bridge for Python to invoke host-provided
      Java/Kotlin methods (for example generated callback interfaces or a
      registered host-object interface), instead of arbitrary class lookup or
      vendoring pyjnius: `DroidpyPlatform.registerHost(name, callback[,
      mainThread])`/`unregisterHost`/`hasHost`/`hostCount`/`clearHosts` and
      `droidpy_android.call_host(name, method, *args)`/`has_host`/`host_count`.
      Arguments/results use the existing JSON-like bridge values; the GIL is
      released while Java code runs so handlers may re-enter Python.
- [x] Define lifecycle rules (object ownership, main-thread dispatch,
      exceptions) and tests for callback reentrancy/leaks. The registry owns
      strong refs until unregister/clear, rejects duplicate names, keeps
      in-flight calls alive, supports optional main-Looper dispatch, maps
      Java exceptions to Python, and reports `javaCallbackRefs`/`hostCallbacks`
      in diagnostics plus `DroidpyBridge.liveCallbackRefCount()`.

Exit: a Python core can call an allowlisted host object on device; leak and
error paths are tested; no JNI global-reference leaks in a stress test.

Verified 2026-12-31: `tests/android-consumer` on the arm64-v8a Huawei
DIO-AN00 (Android 12) and x86_64 API 36 `notes_test` emulator logged
`DROIDPY_HOST_RESULT: PASS types=ok reenter=ok main=ok errors=ok stress=1000
callbackRefs=0->0` and `DROIDPY_TEST_RESULT: PASS`: value conversion,
re-entrant calls back into Python from both worker and main-thread handlers,
Java exception mapping, unknown host/method and bad argument/result errors,
1000 repeated `call_host` calls, 500 wrapped-callback create/release cycles
with zero leaked JNI global refs, and register/unregister churn. Offline
suite: 193 passed, 5 skipped.

### P3.3 Background execution

- [x] Evaluate and implement a WorkManager-compatible background helper or a
      documented foreground-service recipe for long-running jobs on Android
      14+ (including foreground-service type limits and notification
      permission rules). Decision: keep the AAR dependency-free and document
      the foreground-service recipe plus WorkManager-as-launcher integration
      in `docs/background-work.md`. Generated and runtime services catch
      rejected `startForeground` calls, handle Android 15 `onTimeout`
      callbacks, and expose `notificationsAllowed`/`notifications_enabled`
      with the Android 13+ `POST_NOTIFICATIONS` rule.
- [x] Extend recovery tests for process death during a background job and
      document the supported guarantees: `running` is an active journal
      state, stale temp files are ignored, unit tests cover interrupted
      preservation/idempotency/custom states, and `tests/android-consumer`
      start/recover modes verify background continuation after Home and
      `interrupted` recovery after `am force-stop`.

Exit: a long-running example job continues in the background with the
documented Android 14+/15 constraints and recovers/records interruption state
correctly after force-stop.

Verified 2026-12-31: on the arm64 Huawei DIO-AN00 (Android 12) and x86_64
API 36 `notes_test` emulator, the consumer background job stayed foreground
after Home (heartbeat and notification ticks continued), reported
`notifications=false` when `POST_NOTIFICATIONS` was denied and `true` after
granting it, and after force-stop plus relaunch logged
`DROIDPY_BACKGROUND_RESULT: PASS job=bg-job state=interrupted progress=0.25
error=Interrupted when the app process stopped`; normal consumer suites logged
`DROIDPY_TEST_RESULT: PASS`; offline suite: 195 passed, 5 skipped. Android 15
`onTimeout` is compile-verified; the 6-hour `dataSync` budget was not
exhausted on hardware.

## P4 - Release engineering, CI, performance and v1.0

- [x] **Reproducibility and signing**: document deterministic AAR inputs,
      verify two clean builds produce identical AAR/APK hashes where
      feasible, add app signing-config hooks for real release keys, and
      include `SHA256SUMS` for release artifacts.
      - [x] AARs are rewritten deterministically (sorted entries, fixed
        timestamps/permissions, normalized nested `classes.jar`) including
        runtime/feature metadata entries; `scripts/verify-reproducible.sh`
        compares two clean builds.
      - [x] App signing hooks in the Compose scaffold and
        ReadLater/PocketTube/PicPocket read `DROIDPY_RELEASE_KEYSTORE`,
        `DROIDPY_RELEASE_KEYSTORE_PASSWORD`, `DROIDPY_RELEASE_KEY_ALIAS` and
        `DROIDPY_RELEASE_KEY_PASSWORD` (env, Gradle properties or root
        `keystore.properties`) with debug fallback and clear incomplete-config
        errors; the hook was verified with a temporary certificate.
      - [x] `droidpy checksums` writes/verifies `SHA256SUMS`; the scaffold and
        ReadLater release scripts and the `build-aar` CI job use it.
      - Verified 2026-12-31: two clean `hello_core` AAR builds were
        bit-identical on both ABIs (`arm64-v8a`
        `0ea944a79f456694cde2ceb152a54f27ea37d2063a230e38f5ad9fadef11e3b8`,
        `x86_64`
        `52b0fdfd3ba619b58020cb76d64f07c7414d0ca1416d3e37e245b9a1d51073f6`);
        two clean `tests/android-consumer` debug APK builds were bit-identical
        (`10,974,262 B`, `464ed3c0dc9eb9d697fca0d1a9af0f3963b1a374673c6e06f3d03f5ce7adbfc2`);
        ReadLater arm64 release APK signed with the test keystore
        (`20,836,921 B`) verified with `apksigner` and its `dist/SHA256SUMS`
        verified with `droidpy checksums --verify`; offline suite: 199 passed,
        5 skipped.
- [x] **Supply chain**: generate SBOM (SPDX or CycloneDX) and license/NOTICE
      summaries from the selected wheels per artifact; add an offline CVE
      check to the release checklist or CI.
      - [x] `droidpy bind`/`runtime build` write deterministic CycloneDX 1.5
        `<stem>.cdx.json` SBOMs and `<stem>.NOTICE` license summaries from
        artifact metadata and selected wheel hashes; `droidpy sbom` regenerates
        them for existing artifacts.
      - [x] `droidpy audit <artifact> [--advisory-db FILE]` matches selected
        wheel versions against the bundled starter `droidpy/advisories.json`
        or a local export; `build-aar` runs it in CI and the release checklist
        requires refreshing the offline advisory database and auditing release
        artifacts.
      - Verified 2026-12-31: SBOM/NOTICE generated for the existing
        `trafilatura_core`, `aiohttp_core`, `icrawler_core`, `ytdlp_core` and
        `hello_core` artifacts; trafilatura SBOM has 14 components with
        deterministic serial; `droidpy audit` reported 13/13/14/2/0 packages
        checked and no matches against the 4 starter advisories; unit tests
        cover deterministic SBOM serials, wheel hash properties, NOTICE
        summaries, version matching, synthetic vulnerable versions, invalid
        databases and CLI exit codes; offline suite: 203 passed, 5 skipped.
- [x] **CI matrix**: compile at least one example app per UI stack (Flutter,
      Expo, Kotlin Compose) in hosted CI.
      - [x] Added `.github/workflows/app-builds.yml`: three hosted jobs build
        single-ABI `x86_64` release APKs through the existing scripts for
        PocketTube/Flutter (`ytdlp_core`), PicPocket/Expo/React Native
        (`icrawler_core`) and ReadLater/Kotlin Compose (`trafilatura_core`),
        verify each app `SHA256SUMS` with `droidpy checksums --verify`, run
        `droidpy audit` on the corresponding AAR, and upload the APK plus
        checksums. ReadLater uses setup-python 3.14/JDK 17/Android SDK 36/NDK
        28.2.13676358; PocketTube adds Flutter 3.50.1; PicPocket adds Node 24
        and Yarn cache and regenerates the Android project with Expo prebuild
        from a clean checkout.
      - Verified 2026-12-31 locally on `x86_64` release builds: ReadLater
        21,258,257 B APK, PocketTube 21,086,042 B APK, PicPocket 29,376,726 B
        APK (from a removed `android/` directory); all three `SHA256SUMS`
        verified and all three AARs audited with no advisory matches. Hosted
        GitHub Actions run `52939027409` passed all three jobs (ReadLater
        2m55s, PocketTube 4m48s, PicPocket 7m28s).
- [x] **Self-hosted app smoke**: added `scripts/ci-app-smoke.sh`, which
      builds one single-ABI app, clears app data, installs and launches it,
      verifies the startup core marker for PocketTube/PicPocket, and taps
      ReadLater's `Offline sample` via a UIAutomator dump/tap and requires
      `READLATER_SAMPLE_RESULT: PASS`. `device-smoke.yml` and
      `emulator-smoke.yml` now run ReadLater, PocketTube and PicPocket smoke
      sequentially after the consumer smoke (one ABI per build; timeouts
      raised to 75/60 minutes). Verified locally 2026-12-31 on the x86_64 API
      36 emulator for all three apps and on the arm64 Huawei DIO-AN00 for
      ReadLater (all `APP_SMOKE_RESULT: PASS`); the workflows still skip
      cleanly until `DROIDPY_DEVICE_RUNNER_JSON` and
      `DROIDPY_EMULATOR_RUNNER_JSON` self-hosted runners are registered.
- [x] **Performance**: record cold/warm start, payload extraction, bridge
      call and AAR size for new examples; optimize the startup hot path
      (payload copy, optional stdlib trimming) without regressing correctness;
      update `docs/benchmarks.md`.
      - [x] Added `scripts/benchmark-app-startup.sh` (cold/warm payload and
        Python-init extraction JSON from `DroidpyBridge` logcat) and a
        `--es benchmark 1` consumer mode for 2,000-call bridge throughput.
      - [x] Optimized the startup hot path: wheel extraction reads whole zip
        entries and caches created directories; CPython startup disables
        automatic `site`/user-site probing (`site_import = 0`). On the arm64
        Huawei DIO-AN00, ReadLater `trafilatura_core` extraction dropped from
        1,028 ms to 606 ms, cold initialization from 1,933 ms to 1,375 ms, and
        warm initialization from 819 ms to about 738 ms; measured payload copy
        remained 40-71 ms and warm verification 8-12 ms. Consumer smoke and
        ReadLater offline sample passed on arm64.
      - [x] Added opt-in `[python] stdlib_exclude` trimming (relative module
        paths, payload id updates; loader/runtime internals protected) with
        config/payload tests. Host measurements: excluding `unittest`,
        `xmlrpc`, `pydoc.py`, `doctest.py` saved 144,862 B (5.5% of
        `stdlib.zip`); four additional medium modules saved 302,103 B (11.4%);
        the default stdlib skip list remains unchanged.
      - Verified 2026-12-31: arm64 release APKs cold/warm benchmarks for
        ReadLater, PocketTube and PicPocket; x86_64 API 36 emulator single
        cold/warm runs and consumer bridge benchmark (58/57 us per call vs
        23/13 us on arm64, software emulation noisy); AAR sizes both ABIs;
        offline suite: 205 passed, 5 skipped. Details and measurement caveats
        are in `docs/benchmarks.md`.
      - Hosted CI run `52947256694` passed all app-builds jobs (tests,
        build-aar and emulator-smoke workflows also green for `f6dd7dd`).
- [x] **v1.0 readiness gate**: all examples and apps build and pass their
      verified flows on the arm64 device and x86_64 emulator API 29/36 as
      applicable; expand the self-hosted device/emulator smoke workflows to
      the app examples and run them; docs reflect verified vs unverified;
      release checklist and changelog complete; tag v1.0.0 only with explicit
      user approval.
      - [x] 2026-12-31 local verification: `hello_core` consumer smoke passed
        on arm64 Huawei DIO-AN00 and x86_64 API 29/36 emulators;
        `scripts/ci-app-smoke.sh` passed all three apps on arm64 and the
        x86_64 API 36 emulator (ReadLater offline sample + PocketTube/PicPocket
        core startup); ReadLater/PocketTube/PicPocket arm64 release builds
        succeeded. Hosted CI `app-builds`, `tests`, `build-aar` and
        `emulator-smoke` were green for `1c6c68d` and `f6dd7dd`.
      - [x] Rebuilt and offline-audited current tree AARs on both ABIs for
        `hello_core`, `fastapi_v2`, `ytdlp_core`, `icrawler_core`,
        `trafilatura_core` and `aiohttp_core`; offline suite 205 passed,
        5 skipped. `fastapi_core` still needs an external CPython 3.13 prefix
        and is documented as not rebuilt on this host; full PocketTube/
        PicPocket network/background UI flows and ReadLater API 29 were not
        re-run after P4.4 and are explicitly listed as unverified in README.
      - [x] Docs/checklist audit: README verified/unverified lists, release
        checklist (hosted + self-hosted smoke, checksums, SBOM/audit,
        reproducibility), benchmarks and CI runner notes updated.
      - [x] Final release action (approved by user 2026-12-31): bump
        `pyproject.toml`/`droidpy/__init__.py` to `1.0.0`, move
        `CHANGELOG.md` Unreleased to `## [1.0.0] - 2026-12-31`, run the
        offline suite and distribution build, push the release commit after
        hosted CI is green, tag `v1.0.0`, and create the GitHub release that
        triggers `publish.yml`. Release artifacts carry `SHA256SUMS`; the
        1.0.0 release includes the P4.1-P4.4 release engineering, supply
        chain, CI matrix, startup optimization and smoke coverage above.

Exit: v1.0.0 released with a green verification matrix, reproducible-enough
build notes, SBOM/checksums, and no known P0/P1 compatibility blockers.

## Post-1.0 backlog

- Evaluate additional Android ABIs only if there is clear demand (64-bit
  `arm64-v8a`/`x86_64` stay the supported set for 1.0).
- Automatic CPython 3.13 Android prefix build (3.14 already uses the official
  PEP 738 prefix) and newer CPython versions as they ship Android support.
- More wheel recipes driven by demand and an automated dependency-update bot.
- Streaming/socket bridge helpers and richer progress channels.
- [x] Optional built-in profiling/telemetry hooks for Python cores.
  `DroidpyProfiler` + `DroidpyDiagnostics` expose opt-in per-export call and
  error counts with total/avg/max timings in `report()` / `formatReport()`;
  disabled by default (skips timers and stats bookkeeping), with generated
  Java/Kotlin golden coverage and `DROIDPY_PROFILE_RESULT` consumer
  verification. See `docs/bindings.md#call-profiling`.

## Open decisions and external blockers

- **PyPI release**: `1.0.0` was explicitly approved and released 2026-12-31;
  future tags/releases still require explicit user approval (`publish.yml`
  publishes on release publication).
- **CI runners**: self-hosted arm64 device and KVM runners must be registered
  outside the repository; until then workflows skip cleanly.
- **GitHub Pages**: enabled with GitHub Actions publishing; `wheel-farm`
  deploys the index under `/simple/` when `DROIDPY_DEPLOY_PAGES=true`.
- **Default wheel mode**: stays `zip` until `extract` mode is verified on both
  ABIs; switching the default later is a separate decision with startup/storage
  measurements.
