# droidpy roadmap

Status: active. Last updated: 2026-12-31. Distribution `droidpy`
0.2.0 is published on PyPI (2026-12-31 via `publish.yml` workflow_dispatch;
`main` includes M5-M6.5); the earlier 0.1.0 release used the legacy
distribution name. Repository `interset-wq/droidpy`; `publish.yml` uses PyPI
Trusted Publishing with no GitHub environment.

This document is the execution plan for turning droidpy from a working
self-hosted packaging tool into a self-contained Python-to-Android
toolchain. Milestones are ordered, each has a measurable exit criterion, and
every milestone keeps the existing examples building and verified.

## Direction

**Goal (v1.0):** `droidpy` owns the whole path from `droidpy.toml` to an
Android AAR - dependency resolution, native wheel builds, runtime packaging,
generated typed bindings, lifecycle helpers, and a shared per-app runtime -
without depending on the previous third-party runtime, and with device verification automated.

**Layering decision.** The earlier bootstrap runtime has been MIT-licensed
since 12.0.1 (the closed-source versions are 12.0.0 and older), so the 17.2.0
stack carried no commercial license requirement. It was kept as a bootstrap
backend while the layers above and below it were replaced. M6.5 completes the
clean runtime we build and package ourselves; the previous backend is removed
from generated projects (history: `docs/migration.md`).

### Decision record

| ADR | Decision | Status |
| --- | --- | --- |
| ADR-001 | The previous runtime 17.2.0 is MIT (no commercial license). Keep it as the bootstrap backend until the replacement runtime passes gate G3. | Accepted (superseded by M6.5) |
| ADR-002 | Replace layer by layer (wheels, bridge, packaging, runtime) instead of a big-bang rewrite. Existing examples stay green after every milestone. | Accepted |
| ADR-003 | Typed bindings cover a documented subset only: explicit `[bind]` exports, statically parsed annotations, generated Java, no dynamic FFI. | Accepted |
| ADR-004 | Android wheel tags follow PEP 738 (`cp3XX-cp3XX-android_<api>_<abi>`), built with NDK and 16 KB page alignment. | Proposed |
| ADR-005 | One CPython runtime per app; feature cores never embed their own runtime once M5 lands. | Accepted (target state) |
| ADR-006 | 64-bit only: `arm64-v8a` for devices, `x86_64` for the emulator; `minSdk 24`. | Accepted |
| ADR-007 | Clean-room runtime (ours) over forking the previous runtime. Previous runtime code may be referenced or vendored under MIT only if a gate shows the clean build is not viable. M5 G2 kept the shared runtime on 17.2 until the M6 clean-room runtime passed G3. | Accepted (superseded by M6.5) |

### Non-goals for v1.0

- iOS, desktop, web, or 32-bit targets; Android is the only supported platform.
- 32-bit ABIs.
- Arbitrary Python object graphs, decorators, generators, `*args`/`**kwargs`,
  or untyped dynamic FFI.
- Supporting every PyPI package; the wheel index grows on demand.
- Windows or macOS build hosts (Linux is the supported build host).

### Definition of done (every milestone)

1. `python3 -m unittest discover -s tests` passes; live preflight tests pass
   under `DROIDPY_LIVE_TESTS=1` when dependency logic is touched.
2. `droidpy preflight` and `droidpy bind` are exercised for real, including
   at least one `arm64-v8a` build and one `x86_64` build where applicable.
3. The touched path is verified on the physical `arm64-v8a` device
   (Huawei DIO-AN00, Android 12) and, for runtime/bridge work, on the
   `x86_64` emulator (`notes_test`).
4. README, example READMEs, and this file are updated with what was verified
   and what remains unverified. Sources, docs, and comments stay ASCII/English.
5. Single ABI per build; Gradle/Flutter builds are never run in parallel.
6. Committed on `main` and pushed; working tree clean.

## Schedule

Effort is in engineer-weeks (ew). Windows assume roughly 3 focused days per
week (~0.6 FTE); at full-time the same plan takes about 7-8 months. Dates are
indicative and are re-baselined at every gate.

| Milestone | Outcome | Effort | Indicative window | Status |
| --- | --- | --- | --- | --- |
| M0 Foundations | Roadmap, ADRs, baseline documented | 1 ew | 2026-12-30 - 2027-01-08 | Done |
| M1 CI spine | Host tests + x86_64 emulator smoke on every push | 2 ew | 2027-01-11 - 2027-02-05 | In progress |
| M2 Native wheels + own index | Build common C/Rust wheels; resolve from our index | 5 ew | 2027-02-08 - 2027-04-09 | Done (G1 met; optional stretch open) |
| M3 Typed bindings + callbacks | Generated Java API like `gomobile bind` | 5 ew | 2027-04-12 - 2027-06-11 | Done (device + emulator) |
| M4 Lifecycle + native helpers | Foreground service, recovery, share/file/permission templates | 3 ew | 2027-06-14 - 2027-07-16 | Done (device + emulator) |
| M5 Shared runtime + Maven | One CPython for N cores; published artifacts | 4 ew | 2027-07-19 - 2027-09-03 | Done (device + emulator + Maven) |
| M6 Runtime independence | Own CPython + JNI runtime, previous backend removed | 11 ew | 2027-09-06 - 2028-01-14 | Done (M6.1-M6.5) |
| M7 Device matrix + 1.0 | Automated arm64 + x86_64 regression, v1.0.0 | 3 ew | 2028-01-17 - 2028-02-25 | Planned |

Total: ~34 engineer-weeks. M1 must land first because every later milestone
adds checks to it. Beyond M1, M2 and M3 are independent and may run in
parallel if capacity allows; M6 starts only after M5.

### Gates

- **G1 (end of M2):** our index serves at least `lxml`, `Pillow`, `PyYAML`
  for CPython 3.13 and `pydantic-core`, `orjson` for CPython 3.14, on both
  ABIs, and `icrawler_core` + `fastapi_v2` resolve and run without
  the legacy package index. If not met, cut recipe scope and re-plan M6.
- **G2 (end of M5):** a single app embeds two cores sharing one interpreter
  and one runtime payload. Choose clean runtime (M6) or a maintained
  previous-runtime fork for packaging; record the decision in ADR-007.
- **G3 (end of M6.1 spike):** clean runtime cold-starts within 1.5x of the
  baseline and adds at most 2 MB per ABI, passes the 16 KB page-size
  check, and runs a Python function on both targets. No-go keeps the forked
  previous runtime and defers M6.

## M0 - Foundations (1 ew, done)

- [x] Record the previous runtime licensing fact (MIT since 12.0.1) and the
      layer-by-layer replacement strategy.
- [x] Document the milestone plan, gates, and non-goals in this file.
- [x] Link the roadmap from `README.md`; keep the existing baseline
      (67 host tests, 4 examples, 2 apps) as the starting point.
- [x] Add `NOTICE`/third-party license inventory (carried into M6.5).

## M1 - CI spine and x86_64 emulator smoke (2 ew)

Goal: every push runs host tests and an Android smoke test without a human
touching a device. This is the safety net for all later work.

- [x] Add GitHub Actions workflows:
  - `tests`: host unit tests on Python 3.12 and 3.14 plus the CJK source
    check; `dart format`/`flutter analyze`/`flutter test` for both apps.
  - `preflight-live`: `DROIDPY_LIVE_TESTS=1` on a schedule or manual
    dispatch (network dependent).
  - `build-aar`: build `hello_core` for `x86_64` and `arm64-v8a` in separate
    single-ABI jobs with Gradle caches; upload AARs as artifacts.
  - `emulator-smoke`: boot an `x86_64` API 36 AVD, install
    `tests/android-consumer` with `-Pabi=x86_64`, run the smoke script, and
    upload diagnostics. Hosted runners have no KVM, so the job skips with a
    notice unless `DROIDPY_EMULATOR_RUNNER_JSON` points at a self-hosted
    KVM runner.
- [x] Make the emulator check a script (`scripts/ci-emulator-smoke.sh`) that
      can also run locally.
- [x] Document CI layout and how to reproduce a failing job locally.
- [x] Verify PocketTube and PicPocket x86_64 emulator smoke once (manual is
      fine) so later milestones know the baseline works.
  - PocketTube `x86_64`: built a 17.7 MB AAR and 27.0 MB release APK. On a
    warm launch the shell loads and `/health`, `/api/v1/jobs` and
    `/api/v1/files` return 200. The first cold launch on the emulator took
    longer than the app's 15 s health timeout (`TimeoutException after
    0:00:15.000000: Future not completed`), and tapping Try again produced
    401 on authenticated calls until a fresh app launch.
  - PicPocket `x86_64`: built a 16.3 MB AAR (native wheels for
    `lxml`, `Pillow`, `PyYAML`) and 25.5 MB release APK. It installs, starts
    the core (`/health` 200), and the Discover UI is present in the
    uiautomator hierarchy (About, 24 images, Bing/Baidu, search field,
    suggestion chips, both tabs). `adb screencap` returned a black frame
    under SwiftShader while the hierarchy was present (emulator GPU capture
    quirk, not an app failure). Activity recreation produced the same 401
    token mismatch as below.
  - Follow-up bug found by both checks (app side, not CI): `corePort` and
    `coreToken` were `MainActivity` instance fields while the Python service
    keeps its token in process-global module state. If Android recreated the
    activity without killing the process, a new token was generated and the
    existing Python server kept the old one, so authenticated calls returned
    401 until the process restarted. Fixed in both apps (static executor +
    port/token in the companion object; `/health` timeout raised to 60 s) and
    verified by the PicPocket `x86_64` emulator run recorded under M2.

Status (2026-12-30): `tests`, `build-aar`, `emulator-smoke` and
`preflight-live` workflows are live and green on commit `8bcef02` (live
preflight ran manually: 15 tests OK; `build-aar` uploaded both single-ABI
AARs; hosted Linux runners have no KVM, so `emulator-smoke` records a notice
and skips its emulator steps). `scripts/ci-emulator-smoke.sh` was verified
locally on the `x86_64` `notes_test` AVD (boot, install, launch,
`DROIDPY_TEST_RESULT: PASS`; boot took about 80 s on this machine). Both
apps' `x86_64` builds were checked manually as noted above.

Remaining to close M1: register a KVM-enabled self-hosted Linux runner
(`[self-hosted, linux, x64, kvm]`) and set the repository variable
`DROIDPY_EMULATOR_RUNNER_JSON` so the emulator job actually runs the
emulator steps in CI; fix the app bootstrap token/timeout follow-up before
M7's device matrix.

Exit: a pull request runs host tests and an x86_64 emulator check
automatically; failures publish logs and artifacts.

## M2 - Native wheel pipeline and self-hosted index (5 ew)

Goal: build native Android wheels from a recipe instead of one-off scripts,
and resolve them from an index we control.

- [x] Design the recipe format (`recipes/<name>/recipe.toml` + patches):
      package source, build backend, native dependencies, target Pythons,
      ABIs, minSdk, test import (`droidpy/wheel_recipes.py`).
- [x] Implement `droidpy wheel build <recipe>`:
  - cross toolchain environment: NDK clang per target, target sysconfig
    shim (crossenv-style), `-Wl,-z,max-page-size=16384`, API level from
    `minSdk`;
  - backends: setuptools C extensions, PyO3/maturin (replaced
    `scripts/build-pyo3-wheel-android.sh`), CMake and autotools for
    libraries; Meson is not implemented yet (no recipe needs it);
  - dependency recipes for bundled system libraries: `zlib`,
    `libjpeg-turbo`, `libxml2`, `libxslt`, `libyaml` (no `libpng` yet; not
    required by the current recipes).
- [x] Define the Android wheel tag (`cp3XX-cp3XX-android_<api>_<abi>`) and a
      `droidpy wheel verify` command (ABI, `PyInit_*`, page alignment,
      `DT_NEEDED` check) with pure-Python ELF inspection (`droidpy/elf.py`).
- [x] First recipes (priority order):
  - [x] `lxml`, `Pillow`, `PyYAML` for CPython 3.13 and 3.14, both ABIs
        (3.13 built against a CPython 3.13.16 source-built Android prefix;
        3.14 against the official 3.14.8 Android prefix).
  - [x] migrate `pydantic-core` and `orjson` onto generic recipes (the
        hand-written scripts and their patch were deleted; CPython 3.14
        wheels verified on both ABIs).
  - [ ] one CMake/Meson-based package such as `pandas` or `curl-cffi`
        (timeboxed; G1 stretch item) - not started.
- [x] `droidpy wheel index`: generate a PEP 503 simple index with hashes
      from a directory of wheels; CI publishes it as an artifact and can
      deploy to GitHub Pages when `DROIDPY_DEPLOY_PAGES=true`.
- [x] Config and preflight: `[python] index_url` (plus `extra_index_urls`)
      consulted before PyPI; `bundled_index` option; report shows
      the index source per wheel (`index <url>`).
- [x] CI job "wheel farm" (`.github/workflows/wheel-farm.yml`) builds
      selected recipes per ABI on a schedule or manual dispatch and
      assembles the index artifact. Manual dispatch `orjson` / 3.14 passed on
      GitHub (both ABI build jobs, `wheel-index` artifact; Pages deploy
      skipped without `DROIDPY_DEPLOY_PAGES`).
- [x] Docs: recipe authoring guide and index usage are in
      `docs/wheel-recipes.md`; the G1 report (device/emulator import checks)
      is recorded below.

Status (2026-12-30): recipe pipeline, `wheel build/verify/index` and index
support in config/preflight/templates are implemented and covered by host
tests (`tests/test_wheel.py`; offline suite 90 passed, 5 skipped). CPython
3.14 wheels for `orjson`, `pydantic-core`, `lxml`, `pillow` and `pyyaml`
were built and verified for `x86_64` and `arm64-v8a`; CPython 3.13 `lxml`,
`pillow` and `pyyaml` were built and verified for both ABIs from a CPython
3.13.16 source prefix. Preflight against local generated indexes reports
`index <path>` for `pydantic-core`/`orjson` (`fastapi_v2`) and for
`lxml`/`pillow`/`pyyaml` (`icrawler_core`, Python 3.13, `x86_64`).
`droidpy bind --abis x86_64` on the `icrawler_core` copy with `index_url`
installed `lxml 6.2.1`, `pillow 13.0.0` and `pyyaml 6.0.5` from the local
index through the previous build backend and produced a 20.4 MB AAR. That AAR was
packaged into PicPocket (`x86_64` release APK 29.8 MB) and run on the
Android 16 `notes_test` emulator: app launch, `/health` 200,
`/api/v1/library` 200 and a Bing image search for `cat` serving images
0-21+ with HTTP 200 were observed. The app-side bootstrap bug from M1 was
fixed in the same pass (process-wide port/token/executor, 60 s health
timeout). G1 closure (2026-12-30, index-only builds, local PEP 503 index at
`/tmp/opencode/wheels-index/simple`; pure-Python dependencies still come from
PyPI, native wheels come from the local index):

- `fastapi_v2` copy with `index_url` only (no `wheelhouse`) preflighted
  `pydantic-core` and `orjson` as `native index <path>` and built a 27.6 MB
  dual-ABI stdlib example AAR. A minimal consumer logged `HTTP 200
  {"status":"ok","version":"0.1.0","python":"3.14.8","orjson":"3.13.0"}` and
  `DROIDPY_TEST_RESULT: PASS` on the `arm64-v8a` Huawei DIO-AN00 (Android 12)
  and the `x86_64` `notes_test` emulator (Android 16, API 36).
- `icrawler_core` copy with `index_url` only preflighted `lxml`, `pillow` and
  `pyyaml` as `native index <path>` for Python 3.13 and built a 21.0 MB
  `arm64-v8a` AAR. Its minimal consumer logged `/health` 200 with
  `python 3.13.16`, `icrawler 0.6.10` and a Bing search for `cat` (`limit 1`)
  reached `state=finished, found=1` with a decoded 284x177 image, then
  `DROIDPY_TEST_RESULT: PASS` on the Huawei device. The earlier PicPocket
  `x86_64` emulator run already exercised the same index wheels through a
  search.

Still open as optional stretch / deployment work: the CMake/Meson package
recipe was not started, and the public GitHub Pages index deploy
(`DROIDPY_DEPLOY_PAGES=true` plus Pages configuration) has not been run;
G1 is met with the local PEP 503 index artifact.

Exit (G1): `icrawler_core` on Python 3.13 and `fastapi_v2` on Python 3.14
resolve all native wheels from the droidpy index, build, and pass import
checks on the device and emulator. Met.

## M3 - Typed bindings and callbacks (5 ew)

Goal: `droidpy bind` generates a typed Java API (function-level, handles,
data objects, exceptions, callbacks) alongside the existing loopback
service mode.

- [x] Config and validation: `[bind] exports = ["mod.func", "mod.Class"]`;
      statically parse annotations from the AST (no importing project code);
      reject unsupported syntax at bind time with file/line errors.
- [x] Supported type subset and conversions:
      `bool`, `int`, `float`, `str`, `bytes`, `list[T]`, `dict[str, T]`,
      `Optional[T]`, `@dataclass` -> POJO, `Enum`, exceptions.
- [x] Class handles: generated wrapper classes implementing `AutoCloseable`,
      handle registry, constructors, methods, properties; deterministic
      release and leak diagnostics in debug builds.
- [x] Exception mapping: Python exception type/message/trimmed traceback
      surfaced as a generated Java runtime exception.
- [x] Callbacks: generated Java interfaces; Java implementation passed to
      Python; Python callable exposed to Java through a proxy.
- [x] Threading rules documented: calls hold the GIL; main-thread rule;
      optional `CompletableFuture` wrappers for long-running functions.
- [x] Codegen tests (golden Java output, validation failures) and a device
      check: add a typed client API to the stdlib example and drive
      list/create from a sample activity without HTTP/JSON.
- [x] Docs: binding guide, supported subset, limits, service-mode vs direct
      call guidance.

Exit: the stdlib example is usable from Java/Kotlin through generated typed methods
and callbacks, verified on the device and emulator; existing HTTP service
examples and tests remain green.

Status (2026-12-30): implemented in `droidpy/bindings.py` and wired into
config (`[bind]`), CLI validation, AAR generation (`droidpy/android.py`) and
the early stdlib example (typed client, models and class handle,
`OnProgressCallback`, `MakeFormatterCallback`, `DroidpyException`).
Generated Java is compiled by the consumer app and verified on both targets:

- `x86_64` `notes_test` emulator (Android 16, API 36) and `arm64-v8a`
  Huawei DIO-AN00 (Android 12) both ran `tests/android-consumer`: HTTP
  `/health` 200 / 401 / 201 / 200 plus typed create/list/find/delete,
  dataclass/enum/list/dict/bytes/Optional conversions, Java->Python and
  Python->Java callbacks, `CompletableFuture` wrappers, `DroidpyException`
  (`ValueError` type/message/traceback), and a `TrackStore` handle
  (constructor, methods, properties, leak report, idempotent close,
  use-after-close rejection). Both logged `DROIDPY_TYPED_RESULT: PASS` and
  `DROIDPY_TEST_RESULT: PASS`.
- `droidpy bind --abis x86_64` and `--abis arm64-v8a` built 12.5 MB AARs
  (debug consumer APK 23.6 MB on x86_64); metadata records the typed client
  and exports.
- Tests: offline suite 115 passed, 5 skipped; `tests/test_bindings.py` has a
  golden Java snapshot for a fixture project plus validation/error cases and
  a CLI rejection test; `tests/test_config.py` covers `[bind]` parsing.
- Notes and limits: [`docs/bindings.md`](docs/bindings.md) documents the
  subset, callbacks, handles, exceptions, async wrappers and thread-affinity
  caveats (fixed in the example via `check_same_thread=False` + lock). The
  Kotlin snippet in the README was not compiled; verification used the Java
  consumer. Default argument values are not reflected in generated Java
  signatures, and callbacks/containers follow the documented subset only.

## M4 - Lifecycle and native helper templates (3 ew)

Goal: stop rewriting Android glue in every app.

- [x] Foreground service template: generated base class / manifest merge for
      a long-running Python job (notification channel, persistent
      notification with cancel action, start/stop binding, Android 12+
      background-start rules and required permissions).
- [x] Task recovery pattern: Python runtime helper that journals jobs and
      marks unfinished work as interrupted after process death; sample in
      `icrawler_core` or `ytdlp_core`.
- [x] Native helpers AAR/module generated on demand (`[android.extras]`):
  - `FileProvider` + share/open helpers (replace hand-written code in both
    apps);
  - save-to-MediaStore helper for images/videos;
  - runtime permission request helper with callback into Python/Java.
- [x] Migrate both apps (at least one path each) to the templates; keep
      behavior verified on device.
- [x] Docs: "background work" cookbook (`docs/background-work.md`).

Exit: a long-running download/search keeps progressing with the app in the
background via the template; killing the process leaves an "interrupted"
state that the app can recover; sharing no longer needs per-app
`FileProvider` code.

Status (verified): `[android.extras]` generates `DroidpyFiles` +
`DroidpyFileProvider`, `DroidpyMedia`, `DroidpyPermissions` and
`DroidpyForegroundService` with merged manifest entries; `droidpy_recovery`
adds `JobJournal` and is integrated into `ytdlp_core` (persisted transitions,
interrupted recovery, exposed through `/api/v1/jobs`). Both apps migrated and
no longer declare a FileProvider or `androidx.core`. `tests/android-consumer`
passed all extras checks on the `x86_64` emulator and `arm64-v8a` device
(`DROIDPY_EXTRAS_RESULT: PASS`, `DROIDPY_TEST_RESULT: PASS`). On the
`arm64-v8a` device a throttled PocketTube download kept running after Home
with the `droidpy_jobs_ytdlpcore` foreground notification (`isForeground=true`),
and force-stopping/relaunching showed `Needs attention` /
`Interrupted when the app process stopped`; a PicPocket Bing search kept
polling after Home with the `droidpy_jobs_icrawlercore` notification, which
cleared when the search finished. Offline suite: 122 passed, 5 skipped.

Not yet verified: MediaStore legacy path on API 24-28; the
foreground-service Cancel notification action through the UI on device (the
helper listener is verified by `tests/android-consumer`); Kotlin snippets in
the docs are illustrative.

## M5 - Shared runtime, multi-core, Maven (4 ew)

Goal: one app embeds several droidpy cores over one CPython, delivered as
versioned artifacts.

- [x] Split artifacts: `droidpy-runtime` (CPython + stdlib + runtime
      support) and feature cores (Python sources, generated bridge, native
      wheels). Keep the packaging internals in one place; cores reference
      the runtime.
- [x] Support multiple cores in one app: unique asset namespaces, merged
      import path, no duplicate classes/resources; `droidpy bind` emits
      feature-only AARs once `droidpy-runtime` is present.
- [x] App integration: Gradle snippet or plugin logic for consuming several
      cores plus one runtime; verify with a dual-core consumer (for example
      the stdlib example + `fastapi_core`) that only one interpreter and one
      stdlib payload are packaged.
- [x] `droidpy publish`: publish AAR + POM to a Maven repository (local
      directory first, GitHub Packages second) with release signing hooks;
      AAR metadata includes ABI and runtime version.
- [x] Docs: consuming from Maven, upgrading runtime vs cores, conflict
      rules (`docs/shared-runtime.md`).
- [x] Gate G2 decision recorded in ADR-007 (clean-room runtime continues
      into M6; M5 shared runtime stays on the previous runtime 17.2 until G3).

Exit: a sample app with two cores builds, runs on device and emulator, and
its APK/AAR does not contain two runtimes; artifacts resolve from a Maven
coordinate.

Status (verified 2026-12-30): `droidpy runtime build --python 3.14 --abis
arm64-v8a` produced an 11.9 MB runtime AAR (`cp314-arm64-v8a`; 12.8 MB for
`x86_64`) containing `DroidpyRuntimeHost`. `droidpy bind --shared-runtime`
stripped runtime assets/jni/libs from full builds, merged the core's
`app.imy` + requirements into one `assets/droidpy/cores/<core>.imy` asset and
emitted split-mode bridge/binding code that calls `DroidpyRuntimeHost`.
`tests/dual-core-consumer` embedded the runtime plus the stdlib example (57 KB,
typed bindings + extras) and a uniquely named `fastapi_v2_core` (4.9 MB,
recipe `pydantic-core`/`orjson` wheels), built a 27 MB debug APK containing
exactly one `libpython3.14.so` and one `bootstrap.imy`, and logged
`DROIDPY_DUAL_RESULT: PASS` / `DROIDPY_TEST_RESULT: PASS` on the
`arm64-v8a` Huawei DIO-AN00 and `x86_64` `notes_test` emulator (Python
3.14.8 shared by both cores, `orjson 13.0` from the second core, typed
a typed byte echo from the first). `droidpy publish` wrote local Maven
layout with POM dependencies, checksums and ABI/runtime properties; the same
dual-core consumer resolved the two feature POMs and transitive runtime from
that repository with Gradle and passed on the Huawei device and the `x86_64`
emulator. Offline suite: 130 passed, 5 skipped.

Not yet verified: split-mode wheels that carry extra shared libraries under
bundled shared-library directories; GitHub Packages remote PUT and GPG
signing hooks (implemented, only local layout/POM/checksums tested); a
Python 3.13 runtime split build (`runtime build --python 3.13` not run).

## M6 - Runtime independence: own CPython + JNI bridge (11 ew)

Goal: replace the previous third-party runtime with our own. This is the largest and riskiest milestone; it is
split so each piece can be evaluated on its own.

### M6.1 Spike: clean runtime PoC (2-3 ew) - gate G3

- [x] Consume the cached official CPython 3.14.8 PEP 738 Android prefix
      (`arm64-v8a` and `x86_64`, minSdk 24, 16 KB page alignment); the local
      CPython source rebuild was not re-run in the spike (documented in
      `experiments/m6_runtime_spike/README.md`).
- [x] Minimal `libdroidpy_bridge.so` (NDK) + Java `DroidpyRuntime.start`:
      initialize Python, import a stdlib module, call a function, return a
      value; map `JSONDecodeError` to `IllegalArgumentException`.
- [x] Measure AAR size delta, cold start, and warm call latency against the
      previous baseline AAR; numbers recorded in the spike README:
      `arm64-v8a` AAR 9.19 MiB vs 11.90 MiB (-2.71 MiB), device fresh launch
      778 ms vs 563 ms (1.38x), warm restart 287 ms vs 460 ms (0.62x);
      `x86_64` AAR 9.45 MiB vs 12.16 MiB (-2.72 MiB), functional PASS.
- [x] Gate G3: **GO for M6.2**, conditional on reducing first-start payload
      extraction. The x86_64 software emulator extracts the stdlib zip in
      8.7-10.7 s (total first launch slower than the baseline's 4.3-5.2 s);
      Python startup itself is faster (551 ms vs 4271 ms fresh) and the
      device plus 16 KB checks pass. The extraction budget moves into M6.2.

### M6.2 Packaging and loading (2 ew) - done

- [x] Runtime payload: stdlib zip and pure-Python wheels as versioned assets
      copied atomically to `filesDir`; native stdlib and wheel modules in
      `jniLibs`; import hook loading extension modules from
      `nativeLibraryDir` (Android 10+ W^X rule). Verified with a versioned
      payload id, SHA-256-verified temp directory and atomic rename; 52 stdlib
      `.so` modules and flattened `orjson.orjson` wheel `.so` load from
      `nativeLibraryDir`; compressed stdlib zip is 2.64 MB.
- [x] App upgrade handling (payload version stamp, cleanup of stale files),
      first-start time budget, missing/corrupt payload errors. Verified:
      `.complete` stamp and reuse; missing-asset and SHA-256-mismatch errors
      clean temp files; deleted `.complete` repairs (`reused=false
      repaired=true`); planted stale payload/temp/legacy directories are
      removed; first launch on arm64 is 55 ms payload install + 211 ms Python
      start + 360 ms first call = 626 ms vs 563 ms baseline (1.11x),
      and x86_64 fresh total is 5056 ms vs 4271-5192 ms baseline.
- [x] Verify `ssl`, `sqlite3`, `ctypes`, `_lzma`, `_bz2` and hashlib
      modules on both targets. `m6probe` wheel self-test passed on the arm64
      Huawei device and x86_64 emulator, also loading native `orjson` from the
      payload via the custom finder; details in
      `experiments/m6_runtime_spike/README.md`.

### M6.3 Native bridge and typed codegen (3 ew) - done

- [x] Replace the previous runtime `PyObject` usage in generated code with our JNI
      bridge: typed entry points, handle table, release/GC behaviour,
      exception propagation, callbacks, thread attach/detach. Implemented as
      `generate_bindings(..., runtime="jni")` over `DroidpyObject`,
      `DroidpyBridge`, `DroidpyScope`, `DroidpyCallback` and `PyException`;
      deterministic scopes close temporary handles and `DroidpyHandles`
      persists class handles with a PhantomReference fallback.
- [x] Re-run the M3 typed API on the stdlib example unchanged from the Java
      consumer's point of view. `typed-app` runs the same `verifyTyped`
      assertions (POJOs, enums, bytes, containers, Optional, callbacks,
      async futures, handles, properties, close/use-after-close, ValueError
      and TypeError tracebacks) on the arm64 Huawei device and x86_64
      emulator: `DROIDPY_M6_TYPED_RESULT: PASS`.
- [x] Stress tests: concurrent calls, callback re-entrancy, leaked handles,
      exception storms. 4 threads x 20 calls (160 concurrent), 5 re-entrant
      callbacks, 200 exceptions, 100 handle open/close cycles; native handles
      stayed `4/4/4` on arm64 and `3/3/3` on x86_64; details in
      `experiments/m6_runtime_spike/README.md`.

### M6.4 Python-to-Java platform layer (1-2 ew) - done

- [x] Minimal curated Java API for cores: application context, files/cache
      dirs, connectivity check, opening foreground service, notifications,
      sharing files, MediaStore export, runtime permissions. Implemented as
      the built-in `droidpy_android` C/JNI Python module over
      `DroidpyPlatform`, `DroidpyPlatformService` and
      `DroidpyFileProvider`; verified on the arm64 Huawei device and x86_64
      emulator (`DROIDPY_M6_PLATFORM_RESULT: PASS`) with sync/async
      permission callbacks, foreground cancel callbacks, FileProvider reads,
      share chooser launch, MediaStore save/read/cleanup and notifications.
- [x] Decide between a small in-house JNI wrapper and vendored `pyjnius`
      (MIT); document the choice. Chose the in-house curated static JNI
      wrapper (no reflection, no extra native dependency); rationale and API
      are in `docs/platform.md` and `experiments/m6_runtime_spike/README.md`.

### M6.5 Port, remove previous backend, audit (2 ew) - done

- [x] Add `[android] runtime = "droidpy"` and migrate all examples
      (the stdlib example, `fastapi_core`, `fastapi_v2`, `ytdlp_core`,
      `icrawler_core`) and the dual-core consumer; verify on device and
      emulator. `droidpy` payload packaging builds the stdlib zip, app wheel,
      wheelhouse/index wheels, native extension modules and runtime libs;
      generated Gradle projects compile `libdroidpy_bridge.so` with CMake and
      contain no Python Gradle plugin. arm64 device results: stdlib example typed/extras/
      HTTP PASS (AAR 9,449,346 B), fastapi_core PASS (Python 3.13.16, AAR 9,453,334 B),
      fastapi_v2 PASS (AAR 15,653,352 B, orjson 3.13.0), ytdlp PASS (AAR
      12,677,037 B, yt_dlp 2026.12.12), icrawler (Python 3.14 wheels) PASS (Bing limit=1 found=1, AAR 21,202,298 B); x86_64 emulator stdlib example
      typed/extras/HTTP PASS (AAR 9,705,137 B) and dual-core PASS (runtime
      9,664,331 B + 47,180 B / 3,992,679 B features). The stdlib loader now
      configures `TMPDIR`/`tempfile.tempdir` under app files so
      `certifi`/`importlib.resources` can create temp files on Android.
- [x] Remove the previous runtime templates, dependency resolution via
      `chaquo.com`, and Gradle plugin usage from generated projects; keep a
      short migration note in `docs/migration.md`. `generate_bindings` defaults
      to the droidpy JNI backend (`runtime="jni"` remains an alias).
- [x] License audit: PSF, MIT, BSD, Apache components; add `NOTICE`; confirm
      no GPL/AGPL or closed-source dependencies are linked into artifacts.
      Added per-artifact license rows from wheel METADATA, GPL/AGPL rejection
      during packaging and `NOTICE` (MPL-2.0 `orjson`/`certifi` disclosed).
- [x] Publish comparison numbers and known regressions. Sizes: stdlib example arm64
      9.0 MB / x64 9.3 MB; fastapi_v2 arm64 14.9 MB; ytdlp arm64 12.1 MB;
      shared runtime arm64 9.0 MB; features 47 KB / 3.6 MB. Regressions and
      limits: no arbitrary Java interop (curated `droidpy_android` plus
      generated bindings), `useLegacyPackaging=true` required, native wheels
      must be Android wheels from wheelhouse/index/local `.whl` (no source
      builds or legacy index), split wheels cannot bundle `.libs` shared
      libraries, CPython 3.13 needs an external built prefix, and full app UI
      flows were not re-run.

Exit: a case-insensitive search for the previous backend name finds no
runtime/build references outside historical migration docs; every example
builds with our runtime and index/wheelhouse inputs and passes device tests.
Historical spike files under `experiments/m6_runtime_spike/` retain the
baseline backend names.

## M7 - Device matrix, release hardening, v1.0 (3 ew)

- [ ] Arm64 device automation: self-hosted runner with the physical device
      (or a cloud device farm) running the release smoke suite nightly and
      as a release gate.
- [x] Expand x86_64 emulator matrix to two API levels (for example 29 and
      36) for the consumer and both apps. `emulator-smoke` now runs an API
      29 + 36 matrix; locally verified on both levels: `hello_core` consumer
      smoke, shared-runtime `dual-core-consumer`, `icrawler_core` consumer,
      and the PocketTube/PicPocket release APKs (boot, health/About, local MP4
      download or Bing search).
- [ ] Release engineering: versioned tags, signing config hooks, reproducible
      build notes, changelog, artifact checksums.
- [x] Docs pass: README restructure, migration guide from the previous
      backend, binding/lifecycle/recipe/index guides, troubleshooting
      (`docs/troubleshooting.md`).
- [x] Benchmarks page: AAR size, cold start, bridge call overhead, compared
      with the previous baseline (`docs/benchmarks.md`, compiled from verified
      measurements; call overhead is the spike probe only).
- [ ] Tag v1.0.0.

M7 progress (2026-12-30):

- Tool version bumped to 0.2.0 (`pyproject.toml`, `droidpy/__init__.py`);
  `CHANGELOG.md` added; `tests/test_release.py` checks version consistency and
  changelog sections; `publish.yml` now verifies a release tag matches the
  package version, generates and verifies `SHA256SUMS`, and uploads checksums
  separately before publishing. `docs/release.md` records the checklist,
  signing hooks and reproducible-build notes (AARs are not yet bit-for-bit
  reproducible).
- Remaining for release engineering: update the changelog date and create the
  first versioned tag (`v0.2.0`) through the GitHub release flow.
- Added `.github/workflows/device-smoke.yml` (nightly, `workflow_dispatch`,
  and release publication) with a `DROIDPY_DEVICE_RUNNER_JSON` self-hosted
  runner hook; it builds the arm64 consumer app and runs
  `scripts/ci-emulator-smoke.sh --serial ... --abi arm64-v8a`, skipping with
  a notice when no arm64 device is attached. The script now accepts physical
  devices and resolves the hello_core AAR by glob instead of a hardcoded
  example version.
- Remaining for the device matrix: register the self-hosted arm64 runner and
  set `DROIDPY_DEVICE_RUNNER_JSON` (and a KVM runner for
  `DROIDPY_EMULATOR_RUNNER_JSON` so the API 29 + 36 matrix runs in CI).
- Release-build verification found and fixed two M6.5 gaps on the arm64
  device (2026-12-30):
  - Android extracts only `lib*.so` from `lib/<abi>/` for release installs, so
    extension modules are now packaged as `libdroidpy_ext_<module><EXT_SUFFIX>.so`;
    `zlib` is preloaded as a builtin before Python initialization and the
    loader maps module names to the lib-prefixed files. Verified in release
    PocketTube (minified R8) and PicPocket APKs.
  - AARs now carry R8 consumer rules keeping the runtime JNI platform surface
    and generated API/callback names; verified in minified release PocketTube.
  - Local arm64 verification: debug `hello_core` consumer smoke PASS
    (`DROIDPY_TEST_RESULT: PASS`), release PocketTube 20.6 MB boots with
    Python 3.14.8 and `/health`/`/api/v1/jobs`/`/api/v1/files` 200, release
    PicPocket 35.0 MB boots with Python 3.14.8, About shows `icrawler 0.6.10`
    and Bing `cat` search reached 22/24 before cancel showed the partial grid.
    Full download/collection/background flows are still not re-run with M6.5
    AARs; offline suite is now 146 passed, 5 skipped.
  - Rebuilt the arm64 shared-runtime artifacts with 0.2.0 and verified
    `tests/dual-core-consumer` debug APK: `DROIDPY_DUAL_RESULT: PASS
    hello=200 greet=true echo=true fastapi_v2=200`, `DROIDPY_TEST_RESULT: PASS`, with
    feature native modules loaded from `libdroidpy_ext_*` files in
    `nativeLibraryDir`.
  - Full PocketTube/PicPocket release APK flows re-verified on the arm64
    device against 0.2.0 AARs (2026-12-30):
    - PocketTube 20.6 MB: local MP4 analyze (`generic`/`MP4`), progress with
      speed/ETA, `droidpy_jobs_ytdlpcore` notification, Home background
      continuation, Saved files entry (`MP4 · 1.6 MB`), open/share chooser,
      Delete confirmation (Keep/Delete), force-stop persistence, in-app Cancel
      and notification CANCEL (`POST /api/v1/jobs/<id>/cancel` 200, notification
      cleared, `Download cancelled.`), and force-stop mid-download ->
      `Interrupted when the app process stopped`.
    - PicPocket 35.0 MB: Bing `cat` 12-result search (4/12 live progress,
      `droidpy_jobs_icrawlercore` notification, Home background completion,
      `Search complete`, notification/service stopped), 24-result cancel at
      22/24, Save to Collection (`POST /api/v1/library` 201, `1 saved image`),
      share chooser, force-stop persistence, Remove (`DELETE` 200, empty
      state).
  - Replaced the previous track-store example with the minimal `hello_core`
    example (loopback `/health` + `/api/v1/greetings`, typed `greet`,
    `echoBytes`, `failDemo`, extras). Verified `tests/android-consumer` smoke
    on the arm64 device and x86_64 API 36 emulator (`DROIDPY_TYPED_RESULT:
    PASS`, `DROIDPY_EXTRAS_RESULT: PASS`, `DROIDPY_TEST_RESULT: PASS`; AARs
    9,438,951 B arm64 / 9,694,920 B x86_64), and the dual-core shared-runtime
    consumer with `hello_core` + `fastapi_v2` on arm64 and x86_64
    (`DROIDPY_DUAL_RESULT: PASS hello=200 greet=true echo=true
    fastapi_v2=200`). FastAPI examples now use `fastapi_core`/`fastapi_v2`
    package names, namespaces and `FastapiCore`/`FastapiV2Core` bridges.
  - Added `examples/trafilatura_core` (trafilatura 2.4.0 + lxml 6.2.1 +
    regex 2026.12.32) and the Kotlin Jetpack Compose app `apps/readlater`
    calling generated typed bindings (`ReadClient`) directly. New recipe
    `recipes/regex` built/verified cp314 x86_64 + arm64 wheels (patch:
    `timespec_get` -> `clock_gettime` for API 24). Host unit tests: 158
    passed, 5 skipped. AARs: 20,232,540 B arm64 / 20,867,995 B x86_64;
    release APK 26,641,554 B arm64. Verified on the arm64 device: Python
    starts, offline sample extracts (`PASS title=The Quiet Craft of Reading
    on Paper chars=1959`), real URL `https://www.people.com.cn/` extracts
    (`1840` chars) and the Compose UI shows the article; fixed zipped-wheel
    config loading by reading trafilatura `settings.cfg` through
    `importlib.resources`. x86_64 release APK on `notes_test` (API 36)
    passed the offline sample extraction (`READLATER_SAMPLE_RESULT: PASS
    title=The Quiet Craft of Reading on Paper chars=1959`) and displayed the
    metadata/body; first extraction took ~93 s under software emulation, so
    the app timeout is 300 s.
  - x86_64 emulator matrix expanded to API 29 and 36 (2026-12-30): `hello_core`
    consumer smoke (`DROIDPY_TEST_RESULT: PASS`), `dual-core-consumer`
    (`DROIDPY_DUAL_RESULT: PASS hello=200 greet=true echo=true fastapi_v2=200`), and the
    `icrawler_core` consumer (Bing search `found: 1`, PASS) pass on both API
    levels; PocketTube release APK (21.1 MB x86_64) completes a local MP4
    download into Saved files and PicPocket release APK (36.5 MB x86_64) boots
    with Python 3.14.8 and completes a Bing `cat` 12-result search on both API
    levels. PocketTube's first-health timeout is now 180 s because cold start
    on the emulator takes about a minute.

Exit: release tag builds automatically; nightly device matrix is green for
one week before tagging.

## Post-0.2.0 development plan

- P1.1 pure-wheel extraction (`[python] wheel_files = "extract"`) verified on
  2026-12-31: `trafilatura_core` runs trafilatura unmodified from an extracted
  `site-packages` tree (14 wheels, 7,353,756 B arm64 / 7,353,742 B x86_64);
  arm64 fresh initialization 1,455 ms (699 ms extraction), warm 817 ms (0 ms);
  `x86_64` emulator fresh 71.5 s (31.9 s extraction), warm 16.3 s; ReadLater
  offline sample passed on both with `chars=1959`; offline suite 165 passed,
  5 skipped.

The follow-up work beyond the current M7 state (wheel package-data
compatibility, more recipes and a published index, Kotlin-first bindings,
platform extras, release engineering and the v1.0 gate) is tracked in
[docs/development-plan.md](docs/development-plan.md).

## After 1.0 (not scheduled)

- More recipes for the wheel index; dependency-update bot.
- Streaming bridge helpers (progress channels, SSE/socket helpers).
- Kotlin-first generated API and IDE docs.

## Risk register

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Native recipe scope explodes (CMake/Meson/autotools quirks) | M2 slips | Timebox per package; keep recipes minimal and pinned; fall back to existing wheels temporarily; G1 only requires a core set |
| Official CPython Android build gaps | M6 blocked | Reference `python-for-android` (MIT) patches; keep the previous runtime as fallback backend until M6 exit |
| `libpython` SONAME / ABI mismatch between runtime and wheels | Crashes at import | Build wheels against the exact runtime version; verify with `DT_NEEDED` check; rebuild index in CI on runtime updates |
| JNI crash or object lifetime bugs | Device crashes | Small curated bridge surface; stress tests; debug leak diagnostics; keep generated Java API stable so runtime internals can change |
| Android `nativeLibraryDir` / 16 KB page-size requirements | Rejected on newer Android | Earlier verification on API 36 emulator; alignment flag in all native builds; check in `wheel verify` |
| CI cannot run arm64 devices on hosted runners | M7 slips | Self-hosted arm64 runner with the physical device; cloud device farm as fallback |
| Multi-core asset/class collisions when splitting runtime | M5 blocked | One asset namespace per core, integration test asserting single interpreter and expected payload size |
| License surprises in vendored code/wheels | Legal risk | NOTICE inventory, `pip` license metadata check in CI, reject GPL/AGPL in bundled wheels |

## How work is tracked

- Checkboxes above are the source of truth; update them in the same commit
  as the work.
- One milestone is in progress at a time unless M2/M3 run in parallel by
  explicit decision.
- Every milestone ends with a short "verified / not verified" note added to
  this file and the README where relevant.
