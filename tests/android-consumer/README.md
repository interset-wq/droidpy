# Android consumer smoke test

Minimal Java-only Android app that consumes a pymobile AAR as a plain file
dependency (`implementation files('libs/qilv_core-0.1.0-android.aar')`).
It starts the embedded Python service, calls `/health`, checks auth, creates a
track, lists tracks and logs `PYMOBILE_TEST_RESULT: PASS` or `FAIL` under the
`PymobileDemo` logcat tag.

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

The same app was also used to verify `examples/fastapi_core` and
`examples/fastapi_v2`: replacing the AAR with the FastAPI builds produced the
same `PYMOBILE_TEST_RESULT: PASS` output with FastAPI/uvicorn access logs in
logcat. The `fastapi_v2` AAR (both ABIs, local `pydantic-core` wheels) passed on
the arm64-v8a physical device (Android 12) and on the x86_64 `notes_test`
emulator (Android 16) using `-Pabi=x86_64`.
