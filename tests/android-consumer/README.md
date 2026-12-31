# Android consumer smoke test

Minimal Java-only Android app that consumes a droidpy AAR as a plain file
dependency (`implementation files('libs/hello_core-0.1.0-android.aar')`).
It starts the embedded Python service, calls `/health`, checks auth, posts and
lists greetings over HTTP, then exercises the generated typed `HelloClient`
API directly: string/bytes conversion, exception mapping (`ValueError`,
`TypeError`) and futures. It logs `DROIDPY_TYPED_RESULT` for the typed pass,
`DROIDPY_EXTRAS_RESULT` for the generated extras helpers,
`DROIDPY_PLATFORM_RESULT` for `droidpy_android` and the expanded extras
(document picker/copies, clipboard/share, channels, device metadata),
`DROIDPY_HOST_RESULT` for host callbacks, `DROIDPY_PROFILE_RESULT` for opt-in
bridge call profiling via `DroidpyDiagnostics`, and
`DROIDPY_TEST_RESULT: PASS` or `FAIL` under the `DroidpyDemo` logcat tag
once all checks pass. It also has background-job modes for the P3.3
recovery check: `--es background start` records a `running` job in
`JobJournal`, starts `DroidpyForegroundService` and writes a heartbeat; after
Home and `am force-stop`, `--es background recover` reloads the journal,
calls `recover()` and logs `DROIDPY_BACKGROUND_RESULT: PASS ...`. The app
enables `packaging.jniLibs.useLegacyPackaging = true` so the self-hosted
runtime can load Python extension modules from `nativeLibraryDir`.

## One-command smoke test

From the repository root, `scripts/ci-emulator-smoke.sh` builds the AAR and
this app for one ABI, installs the debug APK on an emulator, waits for
`DROIDPY_TEST_RESULT: PASS` in logcat, and stops an emulator it started:

```bash
./scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64
```

Use `--serial SERIAL` to target an already running emulator, `--skip-build` to
reuse the current `app/build/` outputs, and `--keep-running` to leave a booted
emulator alive. Diagnostics (logcat, emulator log, failure screenshot) are
written to `build/ci-smoke/` at the repository root.

## Run

```bash
# 1. Build an AAR with droidpy, e.g. the stdlib example:
cd ../../examples/hello_core
PYTHONPATH=../.. python3 -m droidpy bind -p . --abis arm64-v8a

# 2. Copy it into this app (defaults to arm64-v8a; pass -Pabi=x86_64 for x86_64):
cp dist/hello_core-0.1.0-android.aar ../../tests/android-consumer/app/libs/

# 3. Build, install and inspect logcat:
cd ../../tests/android-consumer
./gradlew :app:assembleDebug --no-daemon --console=plain
# or for an x86_64 emulator:
./gradlew :app:assembleDebug -Pabi=x86_64 --no-daemon --console=plain
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb logcat -c
adb shell am start -n io.github.intersetwq.droidpy.consumer/.MainActivity
sleep 10
adb logcat -d -s DroidpyDemo:V python.stdout:V python.stderr:V
```

The current `MainActivity` imports the typed `hello_core` classes, so it
compiles against a `hello_core` AAR with `[bind]` exports; other examples
(`fastapi_core`, `fastapi_v2`, `ytdlp_core`, `icrawler_core`) use small
health-check activities with their respective bridge class.
