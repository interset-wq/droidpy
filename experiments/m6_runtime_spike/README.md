# M6.1 clean-runtime spike

Throwaway proof-of-concept for gate G3: replace Chaquopy's runtime with the
official CPython 3.14.8 Android prefix (PEP 738), a tiny JNI bridge, and a
plain Java API. This is not wired into `pymobile` yet; `spike-app` exists only
to measure size and timing and prove Python calls work on both targets.

## Layout

```
experiments/m6_runtime_spike/
├── spike-core/                 # release AAR: libpython + bridge + stdlib zip
│   ├── CMakeLists.txt          # libpymobile_bridge.so, links libpython3.14.so
│   ├── src/main/c/pymobile_bridge.c
│   ├── src/main/java/.../PymobileRuntime.java
│   ├── src/main/jniLibs/       # generated, gitignored (copied from prefix)
│   └── src/main/assets/        # generated, gitignored (python314.zip)
├── spike-app/                  # debug APK that runs the spike checks
├── baseline-app/               # debug APK using the M5 Chaquopy runtime AAR
└── scripts/build-spike.sh      # copies prefix/assets, builds both modules
```

`build-spike.sh` consumes a prebuilt CPython prefix from
`PYMOBILE_PYTHON_PREFIX_3_14` or
`~/.cache/pymobile/wheel-build/pythons/python-3.14.8-<triple>/prefix`
(`aarch64-linux-android` / `x86_64-linux-android`). The prefix is the official
PEP 738 Android build already present in the local wheel-build cache; this
spike did not re-run the CPython cross-build.

The bridge initializes Python with `PyConfig.home` pointing at the extracted
stdlib (`filesDir/python`), disables signal handlers and bytecode writes, and
releases the GIL after startup. `PymobileRuntime.call(module, function, arg)`
imports the module, calls the function, converts the result with `str()`, and
maps `ValueError` subclasses (for example `json.decoder.JSONDecodeError`) to
`java.lang.IllegalArgumentException`.

## Build and run

Needs Android SDK 36, NDK 28.2 (CMake 3.22.1), and a prebuilt prefix. Build
one ABI at a time; the script replaces generated `jniLibs`/`assets` each run.

```bash
cd experiments/m6_runtime_spike

# arm64 device: builds spike-core.aar + spike-app-debug.apk, and copies the
# Chaquopy runtime AAR into baseline-app/libs for the baseline build
./scripts/build-spike.sh arm64-v8a \
  /tmp/opencode/runtime-dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar

# baseline APK (one ABI per invocation)
./gradlew :baseline-app:assembleDebug -Pabi=arm64-v8a --no-daemon

# x86_64 emulator
./scripts/build-spike.sh x86_64 \
  /tmp/opencode/runtime-dist/pymobile-runtime-0.1.0-cp314-x86_64.aar
./gradlew :baseline-app:assembleDebug -Pabi=x86_64 --no-daemon
```

Install each debug APK, launch its `MainActivity`, and read logcat:

```bash
adb install -r spike-app/build/outputs/apk/debug/spike-app-debug.apk
adb logcat -c
adb shell am start -n io.github.intersetwq.pymobile.spikeapp/.MainActivity
adb logcat -d | grep -E 'PYMOBILE_M6_(SPIKE|BASELINE)'
```

For a first-launch measurement, uninstall/`pm clear` the app before launching;
for a warm measurement, force-stop and launch again. The baseline logs
`PYMOBILE_M6_BASELINE` and the spike logs `PYMOBILE_M6_SPIKE` with
`extract_ms` (stdlib unzip), `start_ms` (Python startup), `first_call_ms`
(first module import + call), and `warm_us` (500-call average).

## Results

Measured on 2026-12-30.

### Artifact size and 16 KB alignment

| ABI | M5 runtime AAR (Chaquopy) | Spike AAR | Delta |
| --- | --- | --- | --- |
| `arm64-v8a` | 12,479,913 B (11.90 MiB) | 9,635,492 B (9.19 MiB) | -2,844,421 B (-2.71 MiB) |
| `x86_64` | 12,754,428 B (12.16 MiB) | 9,907,077 B (9.45 MiB) | -2,847,351 B (-2.72 MiB) |

The spike AAR is smaller than the Chaquopy runtime AAR on both ABIs (well
under the +2 MB gate). It contains `libpython3.14.so`, `libpython3.so`,
`libssl_python.so`, `libcrypto_python.so`, `libsqlite3_python.so`, the
9 KB-class `libpymobile_bridge.so`, and a 5.0 MiB `assets/python314.zip`.

Every `.so` in `spike-core` for both ABIs has only `0x4000` (16 KB) `PT_LOAD`
alignments, and `zipalign -c -P 16 4` passes on both debug APKs.

### Physical arm64 device (Huawei DIO-AN00, Android 12)

| App / run | `extract_ms` | `start_ms` | `first_call_ms` | `warm_us` | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Chaquopy baseline, fresh install | n/a | 558 | 5 | 68 | PASS |
| Chaquopy baseline, warm restart | n/a | 455 | 5 | 69 | PASS |
| Spike, fresh install | 534 | 68 | 176 | 4 | PASS |
| Spike, warm restart | 0 | 103 | 184 | 4 | PASS |

Counted as user-visible first launch (`extract_ms + start_ms + first_call_ms`),
the spike takes 778 ms versus 563 ms for Chaquopy (1.38x, within the 1.5x
gate). Warm restart is 287 ms versus 460 ms (0.62x). Runtime startup alone
(`start_ms`) is 68 ms fresh / 103 ms warm versus 558 / 455 ms for Chaquopy.
`PymobileRuntime.call("platform", "python_version")` returns `3.14.8`,
`json.loads('{"ok": true}')` returns `{'ok': True}`, and
`json.loads('{')` raises `IllegalArgumentException` with
`JSONDecodeError` in the message.

### x86_64 emulator (`notes_test`, API 36, software emulation)

| App / run | `extract_ms` | `start_ms` | `first_call_ms` | `warm_us` | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Chaquopy baseline, fresh data | n/a | 5192 / 4271 | 9 / 77 | 208 / 3411 | PASS |
| Chaquopy baseline, warm restart | n/a | 3391 | 97 | 1117 | PASS |
| Spike, fresh data | 8670 / 10723 | 165 / 551 | 389 / 747 | 28 / 33 | PASS |
| Spike, warm restart | 6 / 29 | 1374 / 502 | 3412 / 2748 | 143 / 30 | PASS |

Two runs are shown where the emulator was noticeably noisy. Functional checks
pass on both: version, JSON result, and exception mapping. Python startup and
AAR size are favorable versus Chaquopy, but fresh stdlib extraction on the
software emulator takes 8.7-10.7 s, making total first launch slower than the
baseline's 4.3-5.2 s. That extraction cost is payload-loading work scheduled
for M6.2 (atomic install plus first-start budget), not Python initialization.

## Gate G3 decision

**GO for M6.2** (conditional on improving first-start payload extraction):

- `arm64-v8a` device cold start 1.38x (gate 1.5x), warm 0.62x, AAR -2.71 MiB.
- `x86_64` emulator runtime works and is smaller (-2.72 MiB), but fresh
  extraction on the software emulator is slow and is explicitly carried as
  the first M6.2 task.
- 16 KB page alignment passes on both ABIs; Python function calls and one
  exception mapping pass on both targets.

## Not verified here

- Rebuilding CPython from source in this experiment (it uses the cached
  official PEP 738 Android prefix).
- Native extension wheels, `ssl`/`sqlite3` modules, and Android platform
  helpers under this bridge (M6.2-M6.5).
- `minSdk 24` runtime behavior beyond the two test targets, and multiple
  cores sharing one runtime.
- Production integration in `pymobile`; this directory is a spike only.
