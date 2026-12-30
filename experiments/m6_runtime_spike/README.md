# M6 clean-runtime spike (M6.1 + M6.2)

Throwaway proof-of-concept for the clean-room CPython runtime. M6.1 proved the
runtime starts and passes the size/speed gate G3. M6.2 adds versioned payload
packaging, atomic installation, native extension loading and first-start
measurements. This is not wired into `pymobile` production yet.

The runtime uses the cached official CPython 3.14.8 Android prefix (PEP 738;
`~/.cache/pymobile/wheel-build/pythons/python-3.14.8-<triple>/prefix`) and a
small JNI bridge. The prefix itself is not rebuilt by these scripts.

## Layout

```
experiments/m6_runtime_spike/
├── runtime/
│   ├── pymobile_loader.py       # meta-path finder for nativeLibraryDir + wheels
│   └── m6probe/m6probe.py       # pure-Python wheel self-test
├── scripts/
│   ├── package_payload.py       # builds stdlib zip, wheels, jniLibs, manifest
│   └── build-spike.sh           # per-ABI payload + AAR + debug APK
├── spike-core/
│   ├── CMakeLists.txt           # libpymobile_bridge.so linking libpython3.14.so
│   ├── src/main/c/pymobile_bridge.c
│   ├── src/main/java/.../PymobileRuntime.java
│   ├── src/main/java/.../PymobilePayload.java
│   ├── src/main/jniLibs/        # generated + gitignored
│   └── src/main/assets/         # generated + gitignored
├── spike-app/                   # runs payload install + runtime/module checks
├── baseline-app/                # M5 Chaquopy runtime AAR baseline
└── README.md
```

## M6.2 payload design

`package_payload.py` generates `assets/pymobile/manifest.json` and a versioned
asset directory `assets/pymobile/<payload_id>/` containing:

- `stdlib.zip`: the CPython 3.14 stdlib with `lib-dynload` native modules
  excluded and `pymobile_loader.py` at the zip root. `payload_id` is
  `cp314-<abi>-<first 12 hex of SHA-256 over all payload files>`.
- `wheels/m6probe-0.1.0-py3-none-any.whl`: pure-Python test wheel.
- `wheels/orjson-3.13.0-cp314-cp314-android_24_<abi>.whl`: native test wheel.

Native extension modules are packaged in `jniLibs/<abi>/`:

- the runtime libraries (`libpython3.14.so`, `libpython3.so`,
  `libssl_python.so`, `libcrypto_python.so`, `libsqlite3_python.so`);
- 52 non-test stdlib `lib-dynload/*.so` modules keeping their Python
  `EXT_SUFFIX` names (for example `_ssl.cpython-314-aarch64-linux-android.so`);
- native wheel `.so` modules flattened to `<module>.<EXT_SUFFIX>` (for
  example `orjson.orjson.cpython-314-aarch64-linux-android.so`).

On first launch `PymobilePayload.install` reads the manifest, copies each asset
into `filesDir/pymobile/payloads/<payload_id>.tmp/` while verifying its
SHA-256, writes a `.complete` version stamp, and atomically renames the
directory to `filesDir/pymobile/payloads/<payload_id>/`. Subsequent launches
re-hash the installed files and reuse the directory; missing, truncated or
corrupt installed files trigger a repair reinstall (`reused=false
repaired=true`). After success it removes stale payload directories, stale
`.tmp` directories, and the old M6.1 `filesDir/python` extraction. Missing
assets throw `Missing payload asset: ...`; hash mismatches throw `SHA-256
mismatch ...`; both paths delete their temp directory.

`PymobileRuntime.start(payloadDir, nativeLibraryDir)` creates a `PyConfig`
with `sys.path` starting at `<payloadDir>/stdlib.zip` and `nativeLibraryDir`
(the latter lets CPython import `zlib` during startup so the compressed zip can
be read), sets `prefix`/`exec_prefix` to the payload directory, then imports
`pymobile_loader` and calls `install(payloadDir, nativeLibraryDir)`. The loader
appends the payload `.whl` files to `sys.path` and installs
`PymobileNativeFinder` at the front of `sys.meta_path`; it maps `fullname` to
`<nativeLibraryDir>/<fullname><EXT_SUFFIX>` and uses
`importlib.machinery.ExtensionFileLoader`. Only files extracted by Android into
`nativeLibraryDir` are `dlopen`ed, respecting the Android 10+ W^X rule. The
consumer app sets `packaging.jniLibs.useLegacyPackaging = true` so AGP emits
`extractNativeLibs=true` and the extension modules exist under
`nativeLibraryDir`.

`m6probe.selftest()` checks `ssl` (`OpenSSL 3.5.9`), `sqlite3` (`3.53.4`), `_lzma`,
`_bz2`, `ctypes` (`libc.getpid()`), `hashlib` SHA-256, `orjson` (native wheel
module), and `m6probe` itself (asserting its `__file__` is inside the `.whl`;
the logged `probe_wheel=m6probe.py` is its basename).

## Build and run

Needs Android SDK 36, NDK 28.2, CMake 3.22.1, and the cached prefixes. One ABI
per build.

```bash
cd experiments/m6_runtime_spike

./scripts/build-spike.sh arm64-v8a \
  /tmp/opencode/runtime-dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar
./gradlew :baseline-app:assembleDebug -Pabi=arm64-v8a --no-daemon

./scripts/build-spike.sh x86_64 \
  /tmp/opencode/runtime-dist/pymobile-runtime-0.1.0-cp314-x86_64.aar
./gradlew :baseline-app:assembleDebug -Pabi=x86_64 --no-daemon
```

Install `spike-app/build/outputs/apk/debug/spike-app-debug.apk` and launch
`io.github.intersetwq.pymobile.spikeapp/.MainActivity`. For the payload error
tests pass `--ez payloadErrorTests true`; logcat tags are `PymobileSpike` with
messages `PYMOBILE_M6_PAYLOAD`, `PYMOBILE_M6_PAYLOAD_ERRORS`,
`PYMOBILE_M6_SPIKE` and `PYMOBILE_M6_SPIKE_RESULT`.

## M6.1 results (gate G3)

Artifact size and alignment:

| ABI | M5 Chaquopy runtime AAR | M6.1 spike AAR | Delta |
| --- | --- | --- | --- |
| `arm64-v8a` | 12,479,913 B (11.90 MiB) | 9,635,492 B (9.19 MiB) | -2.71 MiB |
| `x86_64` | 12,754,428 B (12.16 MiB) | 9,907,077 B (9.45 MiB) | -2.72 MiB |

All `.so` `PT_LOAD` alignments were `0x4000` (16 KB) and
`zipalign -c -P 16 4` passed on both debug APKs.

| Target / run | Chaquopy baseline | M6.1 spike |
| --- | --- | --- |
| arm64 device, fresh total launch | 563 ms | 778 ms (1.38x) |
| arm64 device, warm restart | 460 ms | 287 ms (0.62x) |
| x86_64 emulator, fresh total launch | 4271-5192 ms | 9245-12021 ms (stdlib extraction-dominated) |
| x86_64 emulator, Python start warm | 3391 ms | 502-1374 ms |

M6.1 decision: GO for M6.2 with first-start extraction as the tracked caveat.

## M6.2 results

Arm64 device (Huawei DIO-AN00, Android 12, fresh install):

- `PYMOBILE_M6_PAYLOAD: id=cp314-arm64-v8a-7e0a2a7b6728 reused=false
  repaired=false copy_ms=47 verify_ms=0 total_ms=55 stale_removed=0`
- `PYMOBILE_M6_SPIKE: version=3.14.8 payload_ms=55 start_ms=211
  first_call_ms=360 modules_ms=611 warm_us=4 ... modules=ok=True
  openssl=OpenSSL 3.5.9 ... sqlite=3.53.4 lzma=ok bz2=ok ctypes=pid
  sha256=808e12b58b0e probe_wheel=m6probe.py
  native=orjson.orjson.cpython-314-aarch64-linux-android.so`
- `PYMOBILE_M6_SPIKE_RESULT: PASS`
- Warm restart: `reused=true verify_ms=13-23 total_ms=16-33`, PASS.
- Error tests (`--ez payloadErrorTests true`): `ok=true
  missing=Missing_payload_asset... corrupt=SHA-256_mismatch... temp_clean=true`.
- Repair test (delete `.complete`): `reused=false repaired=true copy_ms=44
  total_ms=50`, PASS.
- Stale cleanup test (plant `stale-old/`, `stale-payload.tmp/`, and legacy
  `filesDir/python/`): `stale_removed=3`, only the current payload remains.
- Upgraded-install path (plant `old-version-payload/` and remove the current
  payload directory): `reused=false copy_ms=34 total_ms=42 stale_removed=1`,
  PASS; only the current payload remains.
- First-launch runtime path (payload install + Python start + first call):
  55 + 211 + 360 = 626 ms versus 563 ms for Chaquopy (1.11x), well within the
  1.5x gate; payload install itself is 55 ms instead of the M6.1 534 ms
  extraction.

x86_64 emulator (`notes_test`, API 36, software emulation):

- Fresh install: `PYMOBILE_M6_PAYLOAD: id=cp314-x86_64-beb6e6f0dee1
  reused=false repaired=false copy_ms=830 verify_ms=42 total_ms=1447`; runtime
  `start_ms=2149 first_call_ms=1460 modules_ms=1964 warm_us=10`, modules
  `ok=True openssl=OpenSSL 3.5.9 sqlite=3.53.4 lzma=ok bz2=ok ctypes=pid
  sha256=808e12b58b0e probe_wheel=m6probe.py
  native=orjson.orjson.cpython-314-x86_64-linux-android.so`;
  `PYMOBILE_M6_SPIKE_RESULT: PASS`.
- Payload + Python start + first call: 1447 + 2149 + 1460 = 5056 ms versus
  the Chaquopy baseline's 4271-5192 ms fresh launch (0.97-1.18x), replacing
  M6.1's 9.2-12.0 s extraction-dominated first launch.
- Warm restart: `reused=true verify_ms=819 total_ms=839 start_ms=4256
  first_call_ms=821 warm_us=7`, PASS. Software-emulator timing is noisy
  (`start_ms` ranged from 2149 to 4586 ms across runs).
- Payload error tests also pass on the emulator (`ok=true`, `temp_clean=true`).

Artifact sizes for the M6.2 spike:

| ABI | M5 Chaquopy runtime AAR | M6.2 spike AAR | Delta | Debug APK |
| --- | --- | --- | --- | --- |
| `arm64-v8a` | 12,479,913 B (11.90 MiB) | 9,896,219 B (9.44 MiB) | -2.46 MiB | 11,433,207 B (10.90 MiB) |
| `x86_64` | 12,754,428 B (12.16 MiB) | 10,168,563 B (9.70 MiB) | -2.46 MiB | 11,752,841 B (11.21 MiB) |

M6.2 adds 53 native modules and the stdlib zip yet remains smaller than the
M5 Chaquopy runtime AAR on both ABIs.

## Gate G3 status

G3 was met in M6.1; M6.2 resolves the first-start extraction caveat on the
device (626 ms total vs 563 ms baseline, 1.11x) and on the fresh x86_64
emulator run (5056 ms vs 4271-5192 ms baseline). Gate G3 stays PASS; proceed
to M6.3.

## Not verified here

- Rebuilding CPython from source in this experiment (it uses the cached
  official PEP 738 Android prefix).
- Native third-party wheels beyond `orjson` (for example `pydantic-core`
  and `lxml`) and Android platform helpers (M6.4).
- Production `pymobile` integration, multi-core sharing, and removing
  Chaquopy from generated projects (M6.3-M6.5).
- A full signed APK-to-APK upgrade with a changed `payload_id` (fresh
  install, stale-cleanup, repair and an upgrade path with a planted old
  payload directory were exercised directly; the same payload id is reused
  across reinstall).
