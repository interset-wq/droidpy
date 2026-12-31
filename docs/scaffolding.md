# Scaffolding, diagnostics and debugging

This page covers the Kotlin-first project workflow added in P2.2:
`droidpy new`, the runtime diagnostics surface, debug-build traceback
formatting, app integration checks and the generated API/threading rules.

## Create a project

```bash
droidpy new my-app --template compose
# or choose the destination and package explicitly:
droidpy new my-app --template compose --output ~/src/my-app \
  --package com.example.my_app
```

`droidpy new` refuses to overwrite a non-empty directory. The generated
project mirrors the `apps/readlater` layout while keeping the core and app in
one directory:

```
my-app/
  droidpy.toml                  core package, service, bind exports, Android config
  src/my_app/__init__.py        start/stop/version service exports
  src/my_app/api.py             greet() and version() typed API
  src/my_app/service.py         minimal loopback HTTP service
  app/build.gradle.kts          Compose app, single-ABI build, useLegacyPackaging
  app/src/main/.../MainActivity.kt
  app/src/main/AndroidManifest.xml
  scripts/build-android.sh      bind core AAR -> copy to app/libs -> build APK
  gradlew, gradle/wrapper/...   Gradle 9.5.0 wrapper
  README.md, .gitignore
```

Generated defaults:

- Python module `<module>` under `src/`, package `name = "my-app"`,
  `version = "0.1.0"`.
- `[bind] language = "kotlin"`, `client_class = "MyAppClient"`, exports
  `<module>.api.greet` and `<module>.api.version`.
- Core Android namespace `com.example.<module>` (override with `--package`);
  the app namespace is `<core namespace>.app` so the app and library
  namespaces never collide. Override `--package` if you need a different
  namespace.
- `java_class = "MyAppCore"`, default ABI `arm64-v8a` in `droidpy.toml`; the
  build script overrides it per invocation (`arm64` or `x86_64`).

## Build the scaffolded project

One ABI per build, never in parallel:

```bash
cd my-app
./scripts/build-android.sh arm64 release
./scripts/build-android.sh x86_64 debug
./scripts/build-android.sh arm64 debug
```

The script runs `droidpy bind -p . --abis <abi>`, copies
`dist/my-app-0.1.0-android.aar` to `app/libs/`, runs
`droidpy inspect --app . --abi <abi>`, then builds
`:app:assembleRelease` or `:app:assembleDebug` with `-Pabi=<abi>`. Gradle
writes `local.properties` from `ANDROID_HOME`/`ANDROID_SDK_ROOT` when needed.
For release builds the script copies the APK to `dist/app-release.apk` and
writes `dist/SHA256SUMS` for the AAR and APK (`droidpy checksums`). Each
`droidpy bind` also writes `dist/<artifact>.cdx.json` (CycloneDX SBOM) and
`dist/<artifact>.NOTICE` (license summary) next to the artifact metadata.

Release signing uses real key material when the four `DROIDPY_RELEASE_*`
variables are provided (environment, `-P` Gradle property or root
`keystore.properties`); otherwise release builds fall back to the debug key
for demos. See [release.md](release.md) for the signing hook and `keytool`
recipe.

## Generated API and threading

The scaffolded app calls the generated Kotlin API from `MyAppClient`:

```kotlin
class MainViewModel(application: Application) : AndroidViewModel(application) {
    fun greet() {
        viewModelScope.launch {
            val greeting = withContext(Dispatchers.IO) {
                MyAppClient.greetAwait("droidpy")
            }
            // update Compose state on the main dispatcher
        }
    }

    init {
        viewModelScope.launch {
            withContext(Dispatchers.IO) {
                MyAppClient.initialize(getApplication())
            }
        }
    }
}
```

Generated API shape and threading rules:

- Call `MyAppClient.initialize(context)` once before any generated call. It
  starts the runtime and installs the payload; calling it again is a no-op.
- Synchronous methods (`greet(name)`, `version()`) enter Python on the calling
  thread and hold the GIL during the call. Do not call them on the Android main
  thread for anything that can block.
- `*Async` methods return `CompletableFuture<T>` and run on a shared daemon
  worker pool (`droidpy-call`).
- `suspend fun *Await` wrappers (`greetAwait`, plus bound handle methods) run
  the Python call on the same daemon pool and resume the coroutine with the
  result or exception. Using `viewModelScope` dispatches the continuation back
  to the main thread, so no extra `withContext` is required for state updates;
  `withContext(Dispatchers.IO)` around the call is also fine and keeps the
  caller's coroutine context clear.
- Callbacks run synchronously on the Python thread that invokes them. Keep
  them short and post UI work to the main thread.
- Python objects and generated `AutoCloseable` handles are not thread-safe by
  themselves; serialize access and use `use { }` for deterministic release.
- Exceptions from generated calls are `DroidpyException` values with
  `pythonType`, `pythonMessage` and `pythonTraceback` properties (Kotlin) or
  `getPythonType()`/`getPythonMessage()`/`getPythonTraceback()` (Java).

See [bindings.md](bindings.md) for the full type mapping, handles, callbacks,
and service-vs-direct-call guidance.

## Runtime diagnostics

After initialization, call the generated bridge's `diagnostics()` method or
the runtime class directly:

```kotlin
val json = MyAppCore.diagnostics()          // JSON report, core version included
val report = DroidpyDiagnostics.report()    // org.json.JSONObject
val text = DroidpyDiagnostics.formatReport() // human-readable summary
```

The report includes:

- `started`, `droidpyVersion`, `coreVersion`, `payloadId`, `payloadDir`,
  `reused`, `repaired`, `copyMs`, `verifyMs`, `totalMs`, `staleRemoved` and
  `nativeLibraryDir`;
- `liveHandles` (handles currently registered by generated bindings),
  `javaCallbackRefs` (JNI global references held by wrapped callbacks) and
  `hostCallbacks` (registered host callback names count);
- `pythonVersion`, and a nested `python` object with the Python version (full
  version, implementation), `sys.path`, temp directory, wheel mode/list/count,
  `site_packages`/extraction details, available and loaded native extension
  modules, and preloaded bundled shared libraries;
- `profiling`, an opt-in bridge profiler snapshot (`enabled`, aggregate
  `calls`/`errors`/`totalMs`, and per-entry timing/count objects keyed by
  `module.function` or `module.Class.method`). Enable it with
  `DroidpyDiagnostics.setProfilingEnabled(true)`, clear counters with
  `resetProfiling()`, and read `profilingReport()` or the `report()` field;
  it is disabled by default and skips timers and stats bookkeeping when off.

`DroidpyDiagnostics.report()` does not start Python on its own; before
initialization it reports `started: false` with the installed payload id and
version. The generated `<Pascal>Core.diagnostics()` helper calls
`version()` for the core version (empty before start).

## Debug tracebacks

Python exceptions already expose the traceback through `DroidpyException`.
Use `DroidpyDebug.format(context, error)` in UI/error handling to control what
users see:

- debuggable builds (`FLAG_DEBUGGABLE`) include the Python type/message,
  `pythonTraceback` and a Java stack trace for non-Python errors;
- release builds return only the concise type/message head, keeping internal
  Python paths out of user-facing UI and logs.

```kotlin
val message = DroidpyDebug.format(applicationContext, error)
Log.e(TAG, message, error)
```

`DroidpyDebug.format(error, includeTraceback)` lets tests or custom debug
screens choose explicitly. The generated app also logs
`SCAFFOLD_RESULT: PASS ...` and `SCAFFOLD_DIAGNOSTICS: ...` so smoke checks can
verify the full generated-binding path through logcat.

## App integration check

```bash
droidpy inspect --app . --abi arm64-v8a
droidpy doctor          # also runs the app check when app/build.gradle(.kts) exists
```

`droidpy inspect --app DIR` returns a JSON report with checks for:

- the app Gradle module and Gradle wrapper;
- `packaging.jniLibs.useLegacyPackaging = true`;
- `minSdk >= 24`;
- referenced/local `.aar` files and their ABIs;
- app `abiFilters` (static filters, dynamic `-Pabi` properties, or the
  explicit `--abi` argument) against the AAR ABIs;
- no more than one self-contained runtime AAR (shared-runtime apps may pair a
  runtime AAR with feature AARs);
- generated bridge class presence when a metadata sidecar is present.

`inspect` returns exit code 1 when any check fails. Use
`droidpy inspect dist/<artifact>.aar` to print the AAR contents summary as
before.

## Debugging workflow

1. Reproduce on a debug build (`./scripts/build-android.sh arm64 debug`) so
   `DroidpyDebug.format` includes the Python traceback and stack traces.
2. Check `logcat` for `DroidpyBridge` initialization details (payload id,
   reuse/repair, timing) and the generated app tag (`SCAFFOLD_RESULT`,
   `READLATER_RESULT`, ...).
3. Call `<Pascal>Core.diagnostics()` or `DroidpyDiagnostics.formatReport()` to
   inspect the interpreter, payload id, wheel mode, loaded native modules and
   live handles.
4. Run `droidpy inspect --app <app-dir> --abi <abi>` to check packaging,
   `useLegacyPackaging`, ABI filters and AAR content.
5. For release-only failures, rebuild the release variant and check
   `docs/troubleshooting.md` (native module extraction, `useLegacyPackaging`,
   consumer ProGuard rules, payload repair).

## Verified

- Scaffolded `droidpy new scaffold-demo --template compose` project built an
  arm64-v8a release AAR (9,436,398 B) and release APK (15,837,479 B), installed
  and ran on the Huawei DIO-AN00 (Android 12, API 31), logging
  `SCAFFOLD_RESULT: PASS greeting=Hello, droidpy!` and a diagnostics report
  with payload id `cp314-arm64-v8a-adcf211f2cd2`, CPython 3.14.8, the wheel
  list and 49 native modules (13 loaded).
- The same project built an x86_64 debug AAR (9,692,392 B) and APK
  (19,122,775 B), installed and ran on the x86_64 API 36 `notes_test`
  emulator, logging `SCAFFOLD_RESULT: PASS greeting=Hello, droidpy!` with
  payload id `cp314-x86_64-ab9de85410f3` and core version `0.1.0`. Clearing
  the name field then logged `SCAFFOLD_RESULT: FAIL ValueError: name is
  required` with the Python traceback and stack trace through
  `DroidpyDebug.format` on the debug build.
- Runtime diagnostics, debug formatting, scaffold generation and
  `inspect --app` checks are covered by the offline test suite (187 passed,
  5 skipped at the P2.2 verification; 209 passed, 5 skipped after the
  profiling addition).
- Bridge call profiling added 2026-12-31: `DroidpyDiagnostics` exposes
  `setProfilingEnabled`/`resetProfiling`/`profilingReport` and a `profiling`
  report/format summary; verified with `DROIDPY_PROFILE_RESULT: PASS
  calls=3 errors=1 entries=2` on the arm64 device and x86_64 API 36 emulator.
- Known limit: `droidpy new` ships only the `compose` template; Flutter and
  Expo consumers continue to use the existing generated AAR directly.
