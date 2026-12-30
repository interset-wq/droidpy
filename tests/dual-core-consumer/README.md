# Dual-core shared runtime consumer

Minimal Android app used to verify M5. It embeds one `pymobile-runtime` AAR
and two feature AARs (`qilv_core` and a uniqueness-renamed `fastapi_v2` copy)
in `app/libs/`, starts both cores in the same process, calls typed
`QilvClient.echoBytes` and checks that both HTTP bridges see Python 3.14.8
with `orjson 13.0` from the shared interpreter.

Build one ABI at a time:

```bash
cd tests/dual-core-consumer
./gradlew :app:assembleDebug -Pabi=arm64-v8a
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb logcat -s PymobileDemo:V python.stdout:V | grep PYMOBILE_
```

Expected log lines include `PYMOBILE_DUAL_RESULT: PASS ...` and
`PYMOBILE_TEST_RESULT: PASS`. See the root README M5 section for how to build
the runtime and feature AARs.
