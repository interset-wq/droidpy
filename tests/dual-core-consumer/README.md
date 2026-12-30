# Dual-core shared runtime consumer

Minimal Android app used to verify M5/M6.5 shared-runtime loading. It embeds
one self-hosted `pymobile-runtime` AAR and two feature AARs (`hello_core` and a
uniquely renamed `fastapi_v2` copy) in `app/libs/`, starts both cores in the
same process, calls typed `HelloClient.greet`/`echoBytes` and checks that both HTTP
bridges see Python 3.14.8 with `orjson 13.0` from the shared interpreter. The
APK must contain exactly one `libpython3.14.so`; feature native wheels
(`pydantic_core`, `orjson`) are merged into `jni/<abi>/` and loaded through
`nativeLibraryDir`.

Build one ABI at a time:

```bash
cd tests/dual-core-consumer
./gradlew :app:assembleDebug -Pabi=arm64-v8a
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb logcat -s PymobileDemo:V | grep PYMOBILE_
```

Expected log lines include `PYMOBILE_DUAL_RESULT: PASS ...` and
`PYMOBILE_TEST_RESULT: PASS`. See the root README M6.5 section and
[`docs/shared-runtime.md`](../../docs/shared-runtime.md) for how to build the
runtime and feature AARs.
