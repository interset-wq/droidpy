# Android consumer smoke test

Minimal Java-only Android app that consumes a pymobile AAR as a plain file
dependency (`implementation files('libs/qilv_core-0.1.0-android.aar')`).
It starts the embedded Python service, calls `/health`, checks auth, creates a
track and lists tracks over HTTP, then exercises the generated typed
`QilvClient` API directly: dataclass/enum/list/dict/bytes conversions,
callbacks in both directions, exception mapping, async futures and an
`AutoCloseable` `TrackStore` handle. It logs `PYMOBILE_TYPED_RESULT` for the
typed pass and `PYMOBILE_TEST_RESULT: PASS` or `FAIL` under the `PymobileDemo`
logcat tag once both HTTP and typed checks pass.

## One-command smoke test

From the repository root, `scripts/ci-emulator-smoke.sh` builds the AAR and
this app for one ABI, installs the debug APK on an emulator, waits for
`PYMOBILE_TEST_RESULT: PASS` in logcat, and stops an emulator it started:

```bash
./scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64
```

Use `--serial SERIAL` to target an already running emulator, `--skip-build` to
reuse the current `app/build/` outputs, and `--keep-running` to leave a booted
emulator alive. Diagnostics (logcat, emulator log, failure screenshot) are
written to `build/ci-smoke/` at the repository root.

## Run

```bash
# 1. Build an AAR with pymobile, e.g. the stdlib example:
cd ../../examples/qilv_core
PYTHONPATH=../.. python3 -m pymobile bind -p .

# 2. Copy it into this app (defaults to arm64-v8a; pass -Pabi=x86_64 for x86_64):
cp dist/qilv_core-0.1.0-android.aar ../../tests/android-consumer/app/libs/

# 3. Build, install and inspect logcat:
cd ../../tests/android-consumer
./gradlew :app:assembleDebug --no-daemon --console=plain
# or for an x86_64 emulator:
./gradlew :app:assembleDebug -Pabi=x86_64 --no-daemon --console=plain
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb logcat -c
adb shell am start -n io.github.intersetwq.pymobile.consumer/.MainActivity
sleep 10
adb logcat -d -s PymobileDemo:V python.stdout:V python.stderr:V
```

Before the typed checks were added, the same app was used to verify
`examples/fastapi_core` and `examples/fastapi_v2`: replacing the AAR with the
FastAPI builds produced the same `PYMOBILE_TEST_RESULT: PASS` output with
FastAPI/uvicorn access logs in logcat. The `fastapi_v2` AAR (both ABIs, local
`pydantic-core` wheels) passed on the arm64-v8a physical device (Android 12)
and on the x86_64 `notes_test` emulator (Android 16) using `-Pabi=x86_64`.
The current `MainActivity` imports the typed `qilv_core` classes, so it
compiles against a `qilv_core` AAR with `[bind]` exports; an HTTP-only AAR
needs the earlier activity source.
