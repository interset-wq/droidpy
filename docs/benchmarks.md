# Benchmarks and measured sizes

This page collects the measurements recorded during M6.5 and the M6 runtime
spike. They are historical measurements on specific machines and builds, not
a continuous benchmark; numbers move with package versions, ABIs and emulator
load. Raw run notes live in `ROADMAP.md` and
`experiments/m6_runtime_spike/README.md`.

Measurement targets:

- Arm64 device: Huawei DIO-AN00, Android 12 (`arm64-v8a`).
- Emulator: `notes_test` AVD, Android 16 / API 36, `x86_64`, software
  emulation (`swiftshader_indirect`) unless noted.
- Toolchain: droidpy 0.1.0-era `main` at M6.5 (2026-12-30), Python 3.14.8
  unless a 3.13 build is listed; P1.1 measurements use the 0.2.0-era `main`
  on 2026-12-31.

## Self-contained AAR sizes (M6.5)

| Artifact | Python | `arm64-v8a` | `x86_64` |
| --- | --- | --- | --- |
| `hello_core` (typed bindings + extras) | 3.14 | 9,438,951 B (9.00 MiB) | 9,694,920 B (9.25 MiB) |
| `fastapi_core` (FastAPI + pydantic v1) | 3.13 | 9,453,334 B (9.02 MiB) | not measured |
| `fastapi_v2` (FastAPI + pydantic v2 + orjson) | 3.14 | 15,653,352 B (14.93 MiB) | not measured |
| `ytdlp_core` (yt-dlp + certifi) | 3.14 | 12,677,037 B (12.09 MiB) | not measured |
| `icrawler_core` (+ lxml/pillow/pyyaml wheels) | 3.14 | 21,202,298 B (20.22 MiB) | 21,725,573 B (20.72 MiB) |
| `trafilatura_core` (+ lxml/regex wheels, typed `ReadClient`) | 3.14 | 20,232,540 B (19.29 MiB) | 20,867,995 B (19.90 MiB) |

`fastapi_v2` measured 15,653,350 B with the same inputs resolved only through
the local PEP 503 index. The size floor is dominated by CPython plus OpenSSL
and SQLite; bundled native wheels add the rest.

## Pure-wheel extraction mode (P1.1, 2026-12-31)

`[python] wheel_files = "extract"` unpacks all 14 payload wheels (app wheel,
`lxml`/`regex` native wheels plus the pure-Python dependencies) into the
payload's `site-packages` directory on first start. These are the measured
costs for the updated `trafilatura_core` / ReadLater release builds:

| Metric | arm64 device | `x86_64` emulator |
| --- | --- | --- |
| Extracted wheels | 14 | 14 |
| `site-packages` size | 7,353,756 B (7.01 MiB) | 7,353,742 B (7.01 MiB) |
| Payload copy/verify, fresh start | 63 ms | 249 ms |
| Python initialization, fresh start | 1,455 ms | 71,504 ms |
| Extraction inside fresh initialization | 699 ms | 31,904 ms |
| Python initialization, warm start (reused tree) | 817 ms | 16,288 ms |
| Extraction on warm start | 0 ms | 128 ms |
| Offline sample extraction (`ReadClient.extractHtml`) | PASS, 1,959 chars | PASS, 1,959 chars |
| Self-contained AAR (`trafilatura_core`) | 20,233,638 B (19.30 MiB) | 20,869,118 B (19.90 MiB) |
| Release APK (ReadLater) | 26,642,161 B (25.41 MiB) | 27,277,881 B (26.02 MiB) |

Notes:

- Timings are wall-clock differences between the `DroidpyBridge` payload log
  line and the `Python initialized` log line on the same process; software
  emulation is noisy (the emulator's warm payload verify was 368 ms versus
  249 ms cold).
- The first emulator `ReadLater` sample tap took about 27 s after warm
  initialization; the app's extraction timeout remains 300 s. The arm64
  offline sample completed normally after the tap.
- `site-packages` is private app storage in addition to the copied payload
  wheels; the compressed AAR/APK sizes stay essentially unchanged because the
  same wheels are packaged and simply unpacked once at runtime. Stale payload
  directories are deleted on upgrade, so extracted storage is bounded by the
  current payload.

## Payload native library deduplication (2026-12-31)

Full AAR payload wheels now omit `.so` files that are packaged separately in
`jniLibs` (the wheel asset keeps Python modules and metadata). Rebuilding
`aiohttp_core` for `arm64-v8a` with CPython 3.14 and `cryptography 51.0.1`:

| Artifact | Before | After | Delta |
| --- | --- | --- | --- |
| arm64 `aiohttp_core` AAR | 21,503,793 B | 15,741,657 B | -5,762,136 B (-26.8%) |
| arm64 clean debug APK | 23,545,867 B | 17,782,867 B | -5,763,000 B (-24.5%) |
| x86_64 `aiohttp_core` AAR | 21,537,993 B | 15,875,846 B | -5,662,147 B (-26.3%) |
| x86_64 clean debug APK | 23,747,269 B | 18,082,997 B | -5,664,272 B (-23.9%) |

The arm64 device and `x86_64` `notes_test` emulator probes still logged
`AIOHTTP_PROBE_RESULT` with `cryptography=51.0.1` and
`DROIDPY_TEST_RESULT: PASS`.

## Flet prebuilt wheels (2026-12-31)

Scaffolded Compose probe (`droidpy new scaffold-demo --template compose` core)
with `requirements = ["numpy==2.5.4"]` and `index_url =
"https://pypi.flet.dev"`; this adds numpy 2.5.4 plus the
`flet-libcpp-shared 27.3.13750724` support wheel (`libc++_shared.so`). The
arm64 build was release; the x86_64 build was debug.

| Artifact | `arm64-v8a` | `x86_64` |
| --- | --- | --- |
| Probe AAR | 16,859,174 B (16.08 MiB) | 18,497,110 B (17.64 MiB) |
| Probe APK | 23,260,255 B (22.18 MiB, release) | 28,575,016 B (27.25 MiB, debug) |

Both ABIs logged `SCAFFOLD_RESULT: PASS greeting=Hello, droidpy! numpy=2.5.4
det=1.000 fft0=10.0` and preloaded `libc++_shared.so` from
`libdroidpy_dep_scaffold_demo__libc++_shared.so`; payload ids were
`cp314-arm64-v8a-...` and `cp314-x86_64-e691b63973c6`. This probe includes the
full Jetpack Compose app shell, so sizes are not directly comparable to the
README native-reader/consumer APKs above.

## Startup optimization and app benchmarks (P4.4, 2026-12-31)

Release APKs were measured on the arm64 Huawei DIO-AN00 (Android 12) with
`scripts/benchmark-app-startup.sh`; `Payload` is the `DroidpyBridge` payload
install line (`totalMs`), `Python init` is the interval from that line to
`Python initialized` (including wheel extraction when applicable), and
`Ready` is the interval to the app's `Python runtime started` marker where
available. Warm runs reuse the installed payload. Values are medians of three
warm runs after one cold run.

| App / core | Mode / wheels | Payload cold | Python init cold | Payload warm | Python init warm | Ready warm |
| --- | --- | --- | --- | --- | --- | --- |
| ReadLater / `trafilatura_core` | `extract`, 14 | 40 ms | 1,375 ms (606 ms extraction) | 12 ms | 738 ms | 741 ms |
| PocketTube / `ytdlp_core` | `zip`, 3 | 42 ms | 729 ms | 10 ms | 738 ms | n/a |
| PicPocket / `icrawler_core` | `zip`, 15 | 71 ms | 765 ms | 8 ms | 700 ms | n/a |
| consumer / `hello_core` (debug) | `zip`, 1 | 43 ms | 759 ms | 24 ms | 718 ms | n/a |

The same ReadLater APK measured before the startup changes in this cycle:
cold payload 50 ms, Python init 1,933 ms including 1,028 ms of wheel
extraction; warm payload 11 ms, Python init 819 ms. The optimized loader
uses whole-entry reads and caches created directories during extraction;
CPython startup also disables automatic `site` imports and user-site probing
(`site_import = 0`) because the loader owns `sys.path`. The resulting
readiness check on the arm64 device passed
(`READLATER_SAMPLE_RESULT: PASS title=The Quiet Craft of Reading on Paper
chars=1959`) and the complete arm64 consumer smoke passed.

Bridge-call throughput measured with the debug consumer launched with
`--es benchmark 1` (2,000 warmed calls after 100 warmup calls):
`HelloCore.version()` took 46 ms total (23 us/call) and typed
`HelloClient.greet("bench")` took 27 ms total (13 us/call) on the arm64 device;
on the x86_64 software emulator the same run reported 117 ms (58 us/call) and
115 ms (57 us/call).

Single cold + warm runs on the x86_64 API 36 `notes_test` software emulator
(host load was high while the emulator ran, so these are noisier than the
arm64 numbers and not directly comparable to the older P1.1 emulator run):

| App / core | Payload cold | Python init cold | Payload warm | Python init warm |
| --- | --- | --- | --- | --- |
| ReadLater / `trafilatura_core` | 1,520 ms | 99,123 ms (50,840 ms extraction) | 1,077-7,577 ms | 51,993-54,519 ms |
| PocketTube / `ytdlp_core` | 492 ms | 21,437 ms | 191 ms | 18,075 ms |
| PicPocket / `icrawler_core` | 2,082 ms | 21,431 ms | 132 ms | 14,466 ms |
| consumer / `hello_core` (debug) | 1,174 ms | 5,291 ms | 330 ms | 4,725 ms |

AAR and release APK sizes after the P4.4 changes:

| Artifact | `arm64-v8a` | `x86_64` |
| --- | --- | --- |
| `trafilatura_core` AAR | 14,443,567 B (13.77 MiB) | 14,864,679 B (14.18 MiB) |
| `ytdlp_core` AAR | 12,703,350 B (12.11 MiB) | 12,959,477 B (12.36 MiB) |
| `icrawler_core` AAR | 14,252,273 B (13.59 MiB) | 14,635,918 B (13.96 MiB) |
| ReadLater release APK | not re-measured | 21,258,265 B (20.27 MiB) |
| PocketTube release APK | not re-measured | 21,086,046 B (20.11 MiB) |
| PicPocket release APK | not re-measured | 29,376,734 B (28.02 MiB) |

Optional stdlib trimming (host measurement with the CPython 3.14.8 prefix):

| `stdlib_exclude` | Entries | `stdlib.zip` | Delta |
| --- | --- | --- | --- |
| none (default) | 558 | 2,643,462 B | - |
| `unittest`, `xmlrpc`, `pydoc.py`, `doctest.py` | 540 | 2,498,600 B | -144,862 B (-5.5%) |
| those plus `_pyrepl`, `turtle.py`, `mailbox.py`, `pdb.py` | 511 | 2,341,359 B | -302,103 B (-11.4%) |
| aggressive example omitting `multiprocessing`, `asyncio`, `concurrent`, `xml`, `email`, `http`, `urllib`, `ctypes`, `dbm`, `wsgiref` | 353 | 1,628,705 B | -1,014,757 B (-38.4%) |

`stdlib.zip` is already deflated inside the AAR, so the AAR size reduction is
approximately the same as the zip reduction. Excluding modules is opt-in
(`[python] stdlib_exclude`); the aggressive row is shown only to bound the
savings and removes modules many apps and libraries import. Any trim changes
the payload id and therefore cleanly replaces the old payload on upgrade.

## Shared runtime sizes (M6.5)

| Artifact | `arm64-v8a` | `x86_64` |
| --- | --- | --- |
| `droidpy-runtime` AAR | 9,408,530 B (8.97 MiB) | 9,664,331 B (9.22 MiB) |
| `hello_core` feature AAR | 33,915 B | 33,913 B |
| `fastapi_v2_core` feature AAR | 3,774,851 B (3.60 MiB) | 3,992,679 B (3.81 MiB) |

One shared runtime serves both feature cores; the dual-core consumer logged
`DROIDPY_DUAL_RESULT: PASS` on the arm64 device and x86_64 emulator.

## Runtime against the previous baseline (M6.1-M6.2 spike)

The M6.1/M6.2 spike compared the self-hosted runtime against the previous
third-party backend on a minimal probe app. This is the only direct
before/after comparison on the same harness.

| Metric | Previous baseline | Self-hosted runtime |
| --- | --- | --- |
| `arm64-v8a` runtime AAR (M6.1) | 12,479,913 B (11.90 MiB) | 9,635,492 B (9.19 MiB) |
| `x86_64` runtime AAR (M6.1) | 12,754,428 B (12.16 MiB) | 9,907,077 B (9.45 MiB) |
| `arm64-v8a` runtime AAR (M6.2, with 53 native modules) | 12,479,913 B (11.90 MiB) | 9,896,219 B (9.44 MiB) |
| `x86_64` runtime AAR (M6.2, with 53 native modules) | 12,754,428 B (12.16 MiB) | 10,168,563 B (9.70 MiB) |
| Arm64 device fresh launch (M6.1 spike) | 563 ms | 778 ms (1.38x) |
| Arm64 device warm restart (M6.1 spike) | 460 ms | 287 ms (0.62x) |
| Arm64 device fresh launch (M6.2: payload 55 ms + Python start 211 ms + first call 360 ms) | 563 ms | 626 ms (1.11x) |
| x86_64 emulator fresh launch (M6.2: 1447 + 2149 + 1460 ms) | 4271-5192 ms | 5056 ms (0.97-1.18x) |

Notes:

- M6.1 extracted the stdlib zip on first launch (534 ms on arm64, 8.7-10.7 s
  on the software emulator), which made the emulator fresh launch
  9245-12021 ms. M6.2 changed to copying the prebuilt payload from APK assets
  (55 ms arm64, 1447 ms emulator) and fixed that regression.
- The warm probe call measured `warm_us=4` on arm64 and `warm_us=10` on the
  emulator in the M6.2 probe log. That probe only times a trivial bridge call,
  not full typed-binding throughput, so it is not a general call-overhead
  benchmark.
- Emulator timings are noisy under software emulation (`start_ms` ranged from
  2149 to 4586 ms across runs).

## App APKs

| App | Runtime | Build | Size |
| --- | --- | --- | --- |
| PocketTube (`ytdlp_core`, Flutter) | M6.5 self-hosted, Python 3.14 | `arm64-v8a` release | 20.6 MB |
| PocketTube (`ytdlp_core`, Flutter) | M6.5 self-hosted, Python 3.14 | `x86_64` release | 21.1 MB |
| PicPocket (`icrawler_core`, Expo) | M6.5 self-hosted, Python 3.14 | `arm64-v8a` release | 35.0 MB |
| PicPocket (`icrawler_core`, Expo) | M6.5 self-hosted, Python 3.14 | `x86_64` release | 36.5 MB |
| ReadLater (`trafilatura_core`, Kotlin Compose) | M7 self-hosted, Python 3.14 | `arm64-v8a` release | 26.6 MB |
| ReadLater (`trafilatura_core`, Kotlin Compose) | M7 self-hosted, Python 3.14 | `x86_64` release | 27.3 MB |
| PocketTube (`ytdlp_core`, Flutter) | earlier runtime | `arm64-v8a` release | 26.5 MB |
| PicPocket (`icrawler_core`, Expo) | earlier runtime, Python 3.13 | `arm64-v8a` release | 30 MB |

The M6.5 APKs were verified for boot, About/health, and (PicPocket) a Bing
search; deeper UI flows were not all re-run. See `ROADMAP.md` for the
verification gaps. The PicPocket release build also documents the
small-machine Gradle settings used for the 8 GB build host.

## Test and CI timings

- Offline host suite at P1.1 (2026-12-31): 165 passed, 5 skipped (~27 s locally); at P2.2/Flet reuse (2026-12-31): 193 passed, 5 skipped (~29 s locally); at P4.4 (2026-12-31): 205 passed, 5 skipped (~28 s locally); at M7: 158 passed, 5 skipped (~25 s locally); at M6.5: 140 passed, 5 skipped (~18 s locally).
- Hosted `app-builds` run `52939027409` (2026-12-31): ReadLater 2m55s, PocketTube 4m48s, PicPocket 7m28s.
- Live preflight suite: 16 passed.
- Local x86_64 emulator boot: 81 s (P4.4) and about 80 s in earlier M1 checks.

## Reproducing

- AAR sizes and metadata: run `droidpy bind -p examples/<name> --abis <abi>`
  and inspect `dist/<name>-<version>-android.json`.
- Emulator smoke timing: `./scripts/ci-emulator-smoke.sh --avd notes_test
  --abi x86_64`.
- App startup timings: `scripts/benchmark-app-startup.sh --apk <apk> --package
  <package> --activity .MainActivity --serial <serial>` (see its `--help` for
  the optional ready marker); bridge-call throughput via
  `adb shell am start -n <package>/.MainActivity --es benchmark 1`.
- Spike harness: see `experiments/m6_runtime_spike/README.md` (historical
  files still reference the previous baseline backend).
