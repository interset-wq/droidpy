# droidpy

Turn a pure-Python service core into a self-contained Android AAR with one
command. `droidpy` packages the whole chain: project config, dependency
resolution, CPython payload, stdlib, wheels, native extensions, generated Java
bridge, and a self-hosted runtime.

- [FastAPI + pydantic v2](examples/fastapi_v2) on CPython 3.14 with local
  `pydantic-core` and `orjson` Android wheels.
- [`hello_core`](examples/hello_core): minimal stdlib-only HTTP service with a
  typed Java client.
- [`ytdlp_core`](examples/ytdlp_core) + Flutter app
  [`PocketTube`](apps/pockettube).
- [`icrawler_core`](examples/icrawler_core) + Expo/React Native app
  [`PicPocket`](apps/picpocket).
- [`trafilatura_core`](examples/trafilatura_core) + Kotlin Compose app
  [`ReadLater`](apps/readlater).
- [`aiohttp_core`](examples/aiohttp_core): `aiohttp` + `zstandard` + `cffi` +
  `cryptography` resolved from the bundled Android wheel index.

## Requirements

- Linux build host (Android only; iOS and desktop are out of scope)
- Host Python 3.11+ (stdlib only)
- Android SDK (`platforms/android-36`), NDK 28.x, CMake 3.22.1, JDK 17+
- A build-machine Python with `pip` matching `[android] python_version`
  (auto-detected; override with `[android] build_python` or
  `DROIDPY_BUILD_PYTHON`)
- A CPython Android prefix: 3.14 downloads automatically into
  `~/.cache/droidpy/wheel-build/pythons/`; 3.13 needs an existing prefix or
  `DROIDPY_PYTHON_PREFIX_3_13` (see [wheel recipes](docs/wheel-recipes.md))

## Quick start

```bash
pip install droidpy    # CLI and import package: droidpy
# or from a checkout: pip install -e .

cd examples/hello_core
python3 -m droidpy doctor
python3 -m droidpy bind -p . --abis arm64-v8a
```

Outputs in `dist/`:

- `hello_core-0.1.0-android.aar` - generated Java, CPython runtime, stdlib
  payload, app/dependency wheels, native libraries
- `hello_core-0.1.0-android.json` - metadata: ABIs, SHA-256, versions, bridge
  class, payload ids, licenses

Build one ABI per invocation (`arm64-v8a` for devices, `x86_64` for the
emulator). Single-ABI `hello_core` is about 9 MB.

Useful subcommands: `new`, `preflight`, `inspect`, `doctor`, `wheel`,
`runtime`, and `publish` (`python3 -m droidpy --help`). Pass `--verbose` to
stream Gradle output.

Start a new Kotlin Jetpack Compose project with a stdlib core, generated
`suspend` bindings, diagnostics screen and single-ABI build script:

```bash
droidpy new my-app --template compose
cd my-app
./scripts/build-android.sh arm64 release
```

See [docs/scaffolding.md](docs/scaffolding.md) for the generated layout,
diagnostics API (`DroidpyDiagnostics`, generated `diagnostics()`), debug
traceback formatting (`DroidpyDebug`) and `droidpy inspect --app .` checks.

## `droidpy.toml`

```toml
[package]
name = "hello_core"
version = "0.1.0"
module = "hello_core"                 # package under src/

[service]
start = "start"                       # start(data_dir: str, token: str) -> int
stop = "stop"                         # optional
version = "version"                   # optional

[bind]                                # optional typed Java API
exports = ["hello_core.api.greet", "hello_core.api.echo_bytes"]
client_class = "HelloClient"

[android]
runtime = "droidpy"                  # only supported runtime
namespace = "io.github.intersetwq.droidpy.hellocore"
java_class = "HelloCore"
abis = ["arm64-v8a", "x86_64"]        # 64-bit only, minSdk 24
compile_sdk = 36
python_version = "3.14"

[python]
requirements = ["requests==2.32.3"]
# wheelhouse = "wheels"               # local Android wheels
# index_url = "index/simple"          # PEP 503 index (dir or URL)
# wheel_files = "zip"                 # "zip" (default) or "extract"
# stdlib_exclude = ["unittest"]       # optional opt-in stdlib trimming
```

`[python] wheel_files` controls how pure-Python wheels are imported. The
default `zip` keeps `.whl` archives on `sys.path`; `extract` atomically unpacks
them on first start into the versioned payload directory
(`filesDir/droidpy/payloads/<payload_id>/site-packages`), so libraries that
read package data with `Path(__file__)` or `configparser.read()` work
unmodified. Upgrades remove stale payload directories; see
[docs/troubleshooting.md](docs/troubleshooting.md) and
[docs/benchmarks.md](docs/benchmarks.md).

`[python] stdlib_exclude` is an opt-in list of relative stdlib paths (top-level
modules/directories or nested paths such as `xmlrpc` or `email/mime`) to omit
from `stdlib.zip` when artifact size matters more than having every stdlib
module available. The default already omits test suites, `idlelib`, `tkinter`,
`ensurepip`, `venv` and similar build-time modules; excluding a module that
your code imports will fail at runtime with `ImportError`.

Full options for typed bindings, extras, and the platform layer are in
[docs/bindings.md](docs/bindings.md), [docs/background-work.md](docs/background-work.md),
and [docs/platform.md](docs/platform.md).

## Using the AAR

The AAR is self-contained; no Python Gradle plugin or Maven runtime repository
is needed.

```groovy
// app/build.gradle
android {
    defaultConfig {
        ndk { abiFilters 'arm64-v8a' }
    }
    packaging {
        jniLibs { useLegacyPackaging = true }  // required
    }
}
dependencies {
    implementation files("libs/hello_core-0.1.0-android.aar")
}
```

The library manifest merges `INTERNET`; allow loopback HTTP in your app with
`android:usesCleartextTraffic="true"`.

```kotlin
import io.github.intersetwq.droidpy.hellocore.HelloCore

val port = HelloCore.start(applicationContext, dataDir, token)
val version = HelloCore.version()
HelloCore.stop()
```

When `[bind]` exports are configured, the same AAR also provides a typed
direct-call client (no HTTP or JSON). Set `[bind] language = "kotlin"` (or
`"both"`) for idiomatic Kotlin bindings with `suspend fun` wrappers,
`data class` POJOs, `AutoCloseable` handles and lambda callbacks:

```kotlin
import io.github.intersetwq.droidpy.hellocore.HelloClient

HelloClient.initialize(applicationContext)
val greeting = HelloClient.greet("Android")
val bytes = HelloClient.echoBytes(byteArrayOf(1, 2, 3))
```

Both modes share one Python runtime. Python exceptions surface as
`PyException` (or generated `DroidpyException` with `pythonType`,
`pythonMessage` and `pythonTraceback`). Call the generated bridge's
`diagnostics()` or `DroidpyDiagnostics.formatReport()` for a runtime
health/version report, and `DroidpyDebug.format(context, error)` to include
Python tracebacks only in debug builds. For performance work, opt-in bridge
call profiling records per-export call/error counts and timing:
`DroidpyDiagnostics.setProfilingEnabled(true)`, run the generated client,
then read the `profiling` section of `report()` (or `profilingReport()` and
`resetProfiling()`). Profiling is disabled by default. A complete plain-Java
consumer lives in [`tests/android-consumer`](tests/android-consumer).

Background and platform helpers are opt-in via `[android.extras]` (`files`,
`media_store`, `permissions`, `foreground_service`, `recovery`, `documents`,
`clipboard`, `notifications`, `device`). The Python `droidpy_android` module
also exposes SAF document picker/open/save helpers with content copies,
clipboard and share-text, notification channels with channel-aware ids,
network/battery/app metadata, and explicit named host callbacks
(`DroidpyPlatform.registerHost` + `droidpy_android.call_host`, with optional
main-thread dispatch). The foreground-service recipe covers Android 14+
`dataSync` type/permission rules, `POST_NOTIFICATIONS` visibility checks and
Android 15 `onTimeout` handling, with `JobJournal` recovery after process
death; see [docs/background-work.md](docs/background-work.md) and
[docs/platform.md](docs/platform.md).

## Shared runtime

One CPython runtime AAR can host several feature AARs in the same app:

```bash
droidpy runtime build --python 3.14 --abis arm64-v8a -o dist
droidpy bind -p examples/hello_core --abis arm64-v8a --shared-runtime \
  --runtime-aar dist/droidpy-runtime-0.1.0-cp314-arm64-v8a.aar -o dist/hello
droidpy publish dist/hello/hello_core-0.1.0-android.aar --repo-dir dist/maven
```

The runtime AAR carries CPython, stdlib, `libdroidpy_bridge.so`, the platform
layer and `DroidpyRuntimeHost`; feature AARs carry generated Java, pure-Python
`.imy` payloads and native wheel `.so` modules. `publish` writes a Maven
layout with POMs, properties and checksums. See
[docs/shared-runtime.md](docs/shared-runtime.md).

## Examples and apps

| Path | What it shows |
| --- | --- |
| [`examples/hello_core`](examples/hello_core) | Minimal stdlib service, typed bindings, loopback HTTP |
| [`examples/fastapi_core`](examples/fastapi_core) | FastAPI + pydantic v1 (Python 3.13, local prefix) |
| [`examples/fastapi_v2`](examples/fastapi_v2) | FastAPI + pydantic v2 + local `pydantic-core`/`orjson` wheels (3.14) |
| [`examples/ytdlp_core`](examples/ytdlp_core) | `yt-dlp` packaged from pure-Python requirements |
| [`examples/icrawler_core`](examples/icrawler_core) | `icrawler` with bundled 3.14 `lxml`/`pillow`/`pyyaml` wheels |
| [`examples/trafilatura_core`](examples/trafilatura_core) | `trafilatura` article extraction with bundled 3.14 `lxml`/`regex` wheels, typed `ReadClient` |
| [`apps/pockettube`](apps/pockettube) | Flutter app consuming `ytdlp_core` (feature-frozen reference; active development in [interset-wq/pockettube](https://github.com/interset-wq/pockettube)) |
| [`apps/picpocket`](apps/picpocket) | Expo/React Native app consuming `icrawler_core` |
| [`apps/readlater`](apps/readlater) | Kotlin Compose app consuming `trafilatura_core` typed bindings |
| [`tests/dual-core-consumer`](tests/dual-core-consumer) | One runtime + two feature AARs |
| [`tests/aiohttp-consumer`](tests/aiohttp-consumer) | aiohttp/multidict/yarl/frozenlist/propcache/zstandard/cffi probe app |

Native wheels come from local `.whl` files, a `wheelhouse`, a configured PEP
503 index, or PyPI. `droidpy wheel build|verify|index` implements the recipes
in [`recipes/`](recipes/) and writes a self-hosted index; CPython 3.13 and
3.14 are supported. droidpy never builds wheels from source during `bind`.
Prebuilt Android wheels from Flet (`https://pypi.flet.dev`, including numpy,
pillow, pandas, scipy and their `flet-lib*` shared-library packages) can be
reused directly with `index_url = "https://pypi.flet.dev"`. Recipe details,
Flet reuse notes and the package compat list are in
[docs/wheel-recipes.md](docs/wheel-recipes.md).

## Verified

Current state (2026-12-31); full logs and historical results are in
[`ROADMAP.md`](ROADMAP.md).

- Offline test suite: 209 passed, 5 skipped. Live preflight: 16 passed.
- PyPI: `droidpy` 1.0.0 released 2026-12-31 via the GitHub release /
  `publish` flow (wheel SHA-256
  `3599f47334255a678d8de9f5bcbefc145131abb3264c71355fecc0455ee8532b`,
  sdist `4da8b58d417d9468646b519a7f1e2706de6fe98a6a77bf1cdbbf66ba56da7ae6`);
  the previous 0.2.0 release (wheel SHA-256 `7811d3b64544...`, sdist
  `b1bbb29fc9ed...`) was published earlier the same day.
- arm64 device (Huawei DIO-AN00, Android 12): `hello_core` (typed API,
  extras, HTTP), `fastapi_core`, `fastapi_v2`, `ytdlp_core`, `icrawler_core`,
  `trafilatura_core` (typed `ReadClient`, offline HTML and a real URL fetch),
  and shared-runtime `dual-core-consumer` all pass.
- x86_64 emulator (API 29 and 36): `hello_core` consumer smoke,
  `dual-core-consumer` (shared runtime + `fastapi_v2`), `aiohttp_core`, and the
  `icrawler_core` consumer pass; PocketTube and PicPocket release APKs boot and
  complete a local MP4 download / Bing `cat` search on both API levels. On
  API 36, the ReadLater release APK also passes offline sample extraction
  through the typed `ReadClient` (first extraction ~93 s under software
  emulation).
- Self-hosted index path verified by binding `fastapi_v2` with only a local
  PEP 503 `index_url`; the public GitHub Pages index
  `https://interset-wq.github.io/droidpy/simple/` (13 projects, including
  `cffi` and `pyyaml`) is deployed by `wheel-farm`, and a clean-cache
  `preflight` + `bind` of `aiohttp_core` resolved all seven native wheels from
  it with no local override or wheelhouse.
- Shared-runtime P1.3: a dual-core app (`hello_core` + a native feature
  whose extension needs a bundled shared library) preloaded the
  namespaced `libdroidpy_dep_*` library on arm64 and x86_64 and passed with
  `preloaded=1` / `DROIDPY_TEST_RESULT: PASS`; unit tests cover packaging,
  collision rejection and the DT_NEEDED-accepting wheel verifier.
- Flet prebuilt wheels: `numpy 2.5.4` + `flet-libcpp-shared` resolved from
  `https://pypi.flet.dev` built a scaffolded Compose probe and passed on the
  arm64 device and x86_64 API 36 emulator (`SCAFFOLD_RESULT: PASS
  greeting=Hello, droidpy! numpy=2.5.4 det=1.000 fft0=10.0`); `pillow 13.0.0`
  resolves four `flet-lib*` support wheels through preflight.
- P4.3/P4.4: hosted `app-builds` compiles single-ABI `x86_64` release APKs for
  PocketTube (Flutter), PicPocket (Expo) and ReadLater (Kotlin Compose) with
  `SHA256SUMS` verification and offline advisory audit; startup optimization
  reduced ReadLater arm64 first-start wheel extraction from 1,028 ms to
  606 ms and cold Python initialization from 1,933 ms to 1,375 ms; opt-in
  `[python] stdlib_exclude` trimming and `scripts/benchmark-app-startup.sh`
  are available. Measurements are in [`docs/benchmarks.md`](docs/benchmarks.md).
- PocketTube feature showcase (2026-12-31, arm64 release APK 20.7 MB):
  Engine tab diagnostics (droidpy 1.0.0, payload id, Python 3.14.8, wheels,
  native modules, host callback count), device/platform info, SAF
  `cookies.txt` import, typed Kotlin catalog of 1,755 yt-dlp extractors,
  Python-to-Java host ping, channel-aware status notification (id 5501),
  clipboard paste/copy and MediaStore export of a downloaded MP4 to
  `Movies/PocketTube` all passed on the Huawei DIO-AN00.
- P4.5 local verification (2026-12-31): `hello_core` consumer smoke passed on
  the arm64 Huawei DIO-AN00 and x86_64 API 29 and 36 emulators; the expanded
  `scripts/ci-app-smoke.sh` passed for all three apps on the arm64 device and
  x86_64 API 36 emulator (ReadLater taps `Offline sample` and logs
  `READLATER_SAMPLE_RESULT: PASS`; PocketTube/PicPocket verify core startup).
  Current-code AAR builds and offline audit passed for `hello_core`,
  `fastapi_v2`, `ytdlp_core`, `icrawler_core`, `trafilatura_core` and
  `aiohttp_core` on both ABIs.
- Expanded platform layer and generated extras (`documents`, `clipboard`,
  `notifications`, `device`): `tests/android-consumer` passed on the arm64
  Huawei DIO-AN00 and x86_64 API 36 emulator with
  `DROIDPY_PLATFORM_RESULT: PASS metadata=ok clipboard=ok channels=ok copy=ok
  picker=py-cancel+extra-cancel`.
- Native wheel recipes: `orjson`, `pydantic-core`, `lxml`, `pillow`, `pyyaml`,
  `regex`, `aiohttp 3.14.5`, `frozenlist 1.8.0`, `multidict 7.3.0`,
  `propcache 0.5.4`, `yarl 1.25.1`, `zstandard 0.26.0` and `cffi 2.1.1` build
  for CPython 3.14 on both ABIs; `libffi 3.8.3` is built as a static library.
  On arm64 the `aiohttp_core` AAR is 12,754,312 B with debug consumer APK
  14,363,298 B (x86_64: 13,371,674 B / 15,045,349 B), and both ABIs log
  `AIOHTTP_PROBE_RESULT: aiohttp=3.14.5 multidict=7.3.0 yarl=1.25.1
  frozenlist=1.8.0 propcache=0.5.4 zstandard=0.26.0 cffi=2.1.1` plus
  `DROIDPY_TEST_RESULT: PASS`.
- M6.5 release APKs (non-debuggable, 0.2.0 AARs) on the arm64 device:
  - PocketTube 20.6 MB (R8 minified): analyzes a local MP4, streams live
    progress/speed/ETA, keeps downloading in the background with the
    `droidpy_jobs_ytdlpcore` notification, completes into Saved files, opens
    and shares through the generated `DroidpyFiles` helpers, deletes with
    confirmation, persists across force-stop, cancels from both the in-app
    button and the notification CANCEL action, and marks a force-stopped job
    as `Interrupted when the app process stopped` on relaunch.
  - PicPocket 35.0 MB: Bing `cat` search streams results with the
    `droidpy_jobs_icrawlercore` notification, completes in the background,
    clears the notification/service on completion, cancels partial results
    (`22 of 24`), saves to the Collection, opens the system share chooser,
    removes with confirmation, and persists the Collection across force-stop.
  - ReadLater 26.6 MB arm64 (Kotlin Compose, `trafilatura_core` 20.2 MB
    arm64 / 20.9 MB x86_64 + `regex` recipe wheel): initializes CPython,
    extracts the bundled offline sample HTML (`1959` chars) through
    `extractHtmlAsync`, and fetches/extracts `https://www.people.com.cn/`
    through `extractAsync` (`1840` chars); the Compose UI shows metadata,
    tags and body text.

Development plan for post-0.2.0 work:
[docs/development-plan.md](docs/development-plan.md).

Not yet verified:

- `fastapi_core` (the external CPython 3.13 prefix / pydantic v1 arm64
  example) on the x86_64 emulator or rebuilt with the current tree (no 3.13
  prefix is configured on this host; earlier arm64 verification stands).
- ReadLater on the API 29 emulator, and full PocketTube/PicPocket network and
  background UI flows after the P4.4 startup changes (their core-startup smoke
  passed on both ABIs and ReadLater's offline sample passed on arm64/API 36;
  the full M6.5/M7 UI flows were verified on the 0.2.0-era builds).
- CI-hosted runs of the emulator matrix and device smoke: the workflows define
  the API 29 + 36 matrix, arm64 device smoke and app smoke sequence, but hosted
  runners have no KVM or device; self-hosted `DROIDPY_EMULATOR_RUNNER_JSON` and
  `DROIDPY_DEVICE_RUNNER_JSON` runners are not registered yet, so those jobs
  skip with a notice.

## Limitations

- 64-bit ABIs only (`arm64-v8a`, `x86_64`), `minSdk 24`, Linux hosts only.
- One runtime per app: one self-contained AAR or one shared runtime AAR plus
  feature AARs. Consumer apps must set
  `packaging.jniLibs.useLegacyPackaging = true` (Expo:
  `expo.useLegacyPackaging=true`).
- Native dependencies must be prebuilt Android wheels matching target Python,
  ABI, and `min_sdk`; wheels that bundle extra `.so` libraries are supported in
  full and shared-runtime feature AARs (the libraries are namespaced per core
  and preloaded from `nativeLibraryDir`; two features shipping the same
  original library name fail at runtime with a collision error).
- No arbitrary Java interop from Python; use `[bind]` or the curated platform
  API in [docs/platform.md](docs/platform.md).
- CPython 3.13 needs an external prefix; 3.14 downloads automatically.
- Runtime constraints: no subprocesses, limited `multiprocessing`, no console,
  GIL, private app storage as `HOME`, bundled certifi CA set. Pure-Python
  wheels are imported from zip archives by default, so package data must be
  read through `importlib.resources`; opt into `[python] wheel_files =
  "extract"` to unpack them on first start and read data through filesystem
  paths (see `examples/trafilatura_core` and
  [docs/troubleshooting.md](docs/troubleshooting.md)).
- GPL/AGPL dependencies are rejected. License inventory: [`NOTICE`](NOTICE).
- `droidpy` 1.0.0 is published on PyPI (`pip install droidpy`, 2026-12-31);
  0.2.0 was the prior release, and the earlier 0.1.0 release predates M5/M6.5
  and used the legacy distribution name. See [`CHANGELOG.md`](CHANGELOG.md)
  and [docs/release.md](docs/release.md).
- A single-ABI AAR is roughly 9+ MB before app wheels.

## Repository layout

```
droidpy/       # CLI, config, bindings, payload, runtime, wheel pipeline
  runtime/      # CPython loader, JNI bridge, platform Java/C sources
examples/       # hello_core, fastapi_core, fastapi_v2, ytdlp_core, icrawler_core, trafilatura_core
apps/           # PocketTube (Flutter), PicPocket (Expo), ReadLater (Kotlin Compose)
recipes/        # native wheel recipes + C libraries
docs/           # bindings, background-work, platform, shared-runtime,
                # wheel-recipes, migration, release, troubleshooting, benchmarks
tests/          # unit tests + android-consumer + dual-core-consumer
.github/workflows/  # tests, preflight-live, build-aar, app-builds,
                    # emulator-smoke, device-smoke, wheel-farm, publish
```

Pipeline: `droidpy.toml` + `src/<module>/` -> `droidpy bind` ->
`.droidpy/android/` (generated `com.android.library` project, AGP 9.3.1,
Gradle 9.5.0, NDK/CMake) -> `dist/<name>-<version>-android.aar`.

## Development

```bash
python3 -m unittest discover -s tests     # offline suite
./scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64
```

CI workflows: `tests` (host tests on 3.12/3.14, CJK check, Flutter unit/analyze
checks, Expo typecheck), `preflight-live` (network tests), `build-aar`
(`hello_core` single-ABI builds), `app-builds` (single-ABI x86_64 release APK
builds for PocketTube/Flutter, PicPocket/Expo and ReadLater/Kotlin Compose with
checksum and offline-advisory verification), `emulator-smoke` (skipped on
runners without KVM; set
`DROIDPY_EMULATOR_RUNNER_JSON` for a self-hosted KVM runner),
`device-smoke` (nightly and release-gate arm64 device check; set
`DROIDPY_DEVICE_RUNNER_JSON` for a self-hosted runner with a device),
`wheel-farm`, and `publish`. Both smoke workflows run the `hello_core`
consumer and then `scripts/ci-app-smoke.sh` for ReadLater, PocketTube and
PicPocket when a self-hosted runner is available.

Release notes live in [`CHANGELOG.md`](CHANGELOG.md) and the release process
is in [docs/release.md](docs/release.md). Performance/size measurements are in
[docs/benchmarks.md](docs/benchmarks.md), and common failures are covered in
[docs/troubleshooting.md](docs/troubleshooting.md).

See [`ROADMAP.md`](ROADMAP.md) for milestones, gates, and the detailed
verification record.
