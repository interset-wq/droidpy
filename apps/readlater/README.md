# ReadLater (Kotlin Compose)

A native Android app written in Kotlin with Jetpack Compose that turns
`droidpy` + [trafilatura](https://github.com/adbar/trafilatura) into an
on-device article extractor. Paste a URL, run trafilatura locally, and read the
clean Markdown text and metadata without sending the page to a server.

The app owns no extraction logic: [`examples/trafilatura_core`](../../examples/trafilatura_core)
is packaged into a self-contained Android AAR by `droidpy`, and the Compose UI
calls the generated `ReadClient` typed bindings directly (no HTTP server or
WebView bridge).

## How it fits together

```
Jetpack Compose UI (MainActivity.kt, ReaderViewModel)
    │  viewModelScope + suspend calls
    ▼
ReadClient.extractAwait(url) / extractHtmlAwait(html, url)  ← generated Kotlin bindings
    ▼
Self-hosted droidpy CPython 3.14 + trafilatura 2.4.0 + lxml 6.2.1 + regex 2026.12.32
    │  (inside app/libs/trafilatura_core-0.1.0-android.aar; pure wheels
    │   extracted into the payload site-packages on first start)
    ▼
Article { url, title, author, date, sitename, excerpt, language, tags, text }
```

### What the app does

- **URL extraction**: enter an `http://` or `https://` article URL and press
  **Extract** (or the keyboard Go action). The Python call runs on a worker
  thread; the UI shows progress, then the extracted title, author, site, date,
  excerpt, tags, language and Markdown body, with selectable text.
- **Offline sample**: runs the same extraction pipeline on the bundled
  `assets/sample_article.html` through `extractHtmlAsync`, so the full
  Python + `lxml` + `regex` stack can be demonstrated and verified without
  network access.
- **Errors**: Python exceptions (`ValueError` for invalid input,
  `RuntimeError` for download/extraction failures) arrive as
  `DroidpyException` with `pythonType`/`pythonMessage` properties and are
  shown in an error card.
- Dark Material 3 Compose theme, single activity, no third-party UI or
  navigation libraries.

## Build

Prerequisites: JDK 17+, Android SDK with platform 36, and a build-machine
Python 3.14 for droidpy (see the root README). One ABI per build; builds are
sequential to stay within low-memory machines.

```bash
cd apps/readlater
./scripts/build-android.sh arm64          # arm64-v8a release APK
./scripts/build-android.sh x86_64         # x86_64 release APK for the emulator
./scripts/build-android.sh arm64 debug    # debug variant
```

The script runs `droidpy bind -p examples/trafilatura_core --abis <abi>`,
copies `trafilatura_core-0.1.0-android.aar` into `app/libs/` (gitignored),
writes `local.properties` if `ANDROID_HOME`/`ANDROID_SDK_ROOT` is set, and
runs `./gradlew :app:assembleRelease -Pabi=<abi> --no-daemon`.

Build outputs:

- `app/build/outputs/apk/release/app-release.apk`
- `app/build/outputs/apk/debug/app-debug.apk`
- `dist/app-release.apk` and `dist/SHA256SUMS` for release builds

The app module uses `packaging.jniLibs.useLegacyPackaging = true` so the
droidpy loader finds Python extension modules in `nativeLibraryDir`, and
filters `abiFilters` to the selected ABI. Release builds use `DROIDPY_RELEASE_*`
signing variables when provided and otherwise fall back to the debug key; see
[docs/release.md](../../docs/release.md).

## Verified

Verified on 2026-12-31 with Kotlin-generated bindings and `suspend fun`
`extractAwait`/`extractHtmlAwait`: the arm64-v8a release APK (20,826,429 B)
installed and launched on the Huawei DIO-AN00 (Android 12, API 31), Python
initialized, and tapping **Offline sample** logged
`READLATER_SAMPLE_RESULT: PASS title=The Quiet Craft of Reading on Paper
chars=1959`.

Verified on 2026-12-30 with release (non-debuggable) APKs built against the
0.2.0 self-hosted runtime (CPython 3.14.8, trafilatura 2.4.0, lxml 6.2.1,
regex 2026.12.32):

- `arm64-v8a` release APK (26,642,161 B, signed with the debug keystore) on a
  Huawei DIO-AN00 (Android 12, API 31):
  - installed and launched; Python initialized and `ReadClient` reported
    initialized (`Python runtime started, core=true`);
  - tapping **Offline sample** ran `extractHtmlAsync` through the full
    Python/trafilatura/lxml/regex stack and logged
    `READLATER_SAMPLE_RESULT: PASS title=The Quiet Craft of Reading on Paper
    chars=1959`; the Compose UI displayed the offline sample badge, title,
    author Maya Linwood, site Field Notes, tags and body text. With
    `wheel_files = "extract"` (P1.1, 2026-12-31) fresh Python initialization
    took 1.46 s including 699 ms to unpack 14 wheels (7,353,756 B) into
    `site-packages`; warm initialization took 0.82 s and reused the tree
    (0 ms extraction);
  - entering `https://www.people.com.cn/` and tapping **Extract** ran
    `extractAsync` (trafilatura `fetch_url` + extraction) and logged
    `READLATER_RESULT: PASS url=https://www.people.com.cn/` with a Chinese
    title and `chars=1840`; the UI showed the extracted title, site
    `people.com.cn` and body with no error card.
- `x86_64` release APK (27,277,881 B) on the `notes_test` emulator
  (API 36, software emulation): Python initialized, tapping **Offline
  sample** logged `READLATER_SAMPLE_RESULT: PASS title=The Quiet Craft of
  Reading on Paper chars=1959`, and the Compose UI displayed the offline
  sample badge, title, author, site and body. With extracted wheels
  (P1.1, 2026-12-31) fresh initialization was 71.5 s including 31.9 s of
  wheel extraction; warm initialization was 16.3 s (128 ms extraction), and
  the warm offline sample completed about 27 s after the tap. The app keeps
  its 300 s extraction timeout for slow software emulation; the arm64 device
  remains much faster.

Not verified: freely typing arbitrary URLs not reachable from the test network
(for example `en.wikipedia.org` was reset by the network; real URL extraction
was verified on the arm64 device with `https://www.people.com.cn/`), pages
behind logins or JavaScript-only rendering, and API 29 emulator runs for this
app.

## Limitations

- The Python runtime is embedded in the app process: one Python runtime per
  app, GIL, no subprocesses. Extraction runs while the app process is alive.
- `trafilatura.fetch_url` uses trafilatura's default SSRF protection, so
  loopback and private-network URLs are rejected as article sources. Use
  `extract_html` for supplied HTML.
- The AAR opts into `[python] wheel_files = "extract"`, so the first start
  after installing or upgrading an app pays one-time wheel unpacking (about
  7.35 MB of private storage for this example); later starts reuse the
  complete tree.
- `extract(url)` requires internet access and a non-trivial HTML page; pages
  behind logins, paywalls or heavy JavaScript rendering may extract poorly or
  fail with `422` / `RuntimeError`.
- `lxml` is built without iconv/ICU/zlib/lzma in its libxml2; standard HTML
  encoding detection via trafilatura/charset-normalizer still applies.
- Packaging is `arm64-v8a` and `x86_64` only, `minSdk 24`.
