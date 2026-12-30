# ytdlp_core

`yt-dlp` packaged as an on-device service core. The app talks to it over a loopback HTTP API; the generated `YtdlpCore` bridge only exposes `start(context, dataDir, token)`, `stop()` and `version()`.

- Requirements: `yt-dlp==2026.12.12` (pure Python wheel) and `certifi==2026.11.20` for the CA bundle used by yt-dlp's HTTPS requests.
- Extras: `[android.extras]` enables `files`, `permissions`, `foreground_service` and `recovery`; `recovery` ships `pymobile_recovery.py` in the AAR and journals jobs in `<data_dir>/jobs.json`.
- Runtime: self-hosted CPython 3.14 payload from pymobile, `arm64-v8a` and `x86_64` in `pymobile.toml`; build one ABI at a time with `pymobile bind --abis <abi>`.
- The server is the standard library `ThreadingHTTPServer` bound to `127.0.0.1` on an ephemeral port.

## HTTP API

Every `/api/v1/*` request needs `Authorization: Bearer <token>`; `/health` is public.

| Method | Path | Body / notes |
| --- | --- | --- |
| `GET` | `/health` | `{"status":"ok","version":"0.1.0","python":"3.14.8","yt_dlp":"2026.12.12","files":0,"ffmpeg":false}` |
| `POST` | `/api/v1/info` | `{"url": "..."}` → title, uploader, duration, thumbnail, extractor, `formats`, `merge_only_formats`, `best_format_id` |
| `POST` | `/api/v1/download` | `{"url": "...", "format_id": "..."}` → `202 {"job": {...}}`; `format_id` is optional and validated against single-file formats |
| `GET` | `/api/v1/jobs` | `{"jobs": [...]}` newest first; persisted jobs are loaded after restart |
| `GET` | `/api/v1/jobs/<id>` | `{"job": {...}}` |
| `POST` | `/api/v1/jobs/<id>/cancel` | sets the cancel flag; the progress hook aborts the download |
| `GET` | `/api/v1/files` | persisted library (`<data_dir>/library.json`) |
| `GET` | `/api/v1/files/<id>/content` | raw file bytes with `Content-Type` from the extension |
| `DELETE` | `/api/v1/files/<id>` | removes the file and its library entry |

### Format classification

yt-dlp formats are grouped by whether they can be saved in-process without ffmpeg:

- `video`: one file that already contains video (and audio, when yt-dlp reports it or for unknown-codec HLS/direct links);
- `audio`: audio-only (`vcodec == "none"`, `audio only` resolution, or a direct audio file);
- hidden: video-only or audio-only stream that needs merging (`acodec == "none"`), storyboards/images, and `mhtml` formats. The count is returned as `merge_only_formats`.

`formats` are sorted by quality, deduplicated and capped (25 video, 10 audio). Each entry carries a display `label` (`720p`, `1080p60`, `192 kbps`, `MP4`) and `detail` line (`MP4 · H.264 + AAC · 45.5 MB`).

### Download jobs

- `state`: `queued` → `extracting` (validation extraction) → `queued` (format validated) → `downloading` → `processing` → `finished`, or `error` / `cancelled`. Jobs left in an active state when the process stops are marked `interrupted` at the next `start()` and surfaced through `/api/v1/jobs` (they are not auto-resumed).
- `progress` is `downloaded / total` when the byte total is known, otherwise `fragment_index / fragment_count` for HLS, otherwise `null` (indeterminate).
- The download first extracts info to validate the chosen `format_id`, then extracts once more with that format fixed. Reusing the validation info is unsafe: a processed info dict already carries yt-dlp's default `requested_formats` selection, which would download the wrong stream.
- yt-dlp is configured with `noplaylist`, `quit`, `no_warnings`, `noprogress` and `js_runtimes: {}`. External JS runtimes need subprocesses, which the in-process Android runtime cannot provide, so yt-dlp's YouTube challenge solver is disabled.

## Build

From the repository root:

```bash
PYTHONPATH=. python3 -m pymobile preflight -p examples/ytdlp_core
PYTHONPATH=. python3 -m pymobile bind -p examples/ytdlp_core --abis arm64-v8a
PYTHONPATH=. python3 -m pymobile inspect examples/ytdlp_core/dist/ytdlp_core-0.1.0-android.aar
```

The single-ABI `arm64-v8a` AAR is 12.1 MB with the M6.5 self-hosted runtime payload and extras and contains yt-dlp, certifi, the standard library zip, CPython 3.14, the generated helpers (`PymobileFiles`, `PymobileFileProvider`, `PymobilePermissions`, `PymobileForegroundService`), `pymobile_recovery.py` and the `YtdlpCore` bridge class. Apps consuming an AAR must set `useLegacyPackaging = true` so Python extension modules are extracted to `nativeLibraryDir`.

## Tests

`tests/test_ytdlp_core.py` runs on the host without yt-dlp installed: it unit-tests format classification/summarisation and drives the real HTTP server with a fake `yt_dlp` module (info, auth, download lifecycle, merge-only rejection, cancel, file content, delete, library persistence, restart, persisted finished job and interrupted recovery).

## Known limits

No ffmpeg: split video/audio streams cannot be merged; no format conversion, remuxing beyond yt-dlp's built-in `FixupM3u8`, thumbnails, or subtitles. No JS runtime: sites that require solving player challenges may fail or expose fewer formats. Pure Python only: no `curl-cffi`, `brotli` or `pycryptodomex` extras. No subprocesses. Downloads live in the app's private files directory; the service stops when the app process ends, leaving interrupted jobs recorded in `jobs.json`. The generated foreground service keeps the process alive while a download is active but does not restart the Python service after process death.
