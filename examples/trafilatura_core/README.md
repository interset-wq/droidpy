# trafilatura_core

Article extraction service core for Android, built with
[pymobile](../../README.md). It wraps
[trafilatura](https://github.com/adbar/trafilatura) `2.4.0` (Apache-2.0), a
best-in-class web article extractor, and exposes both a loopback HTTP API and
generated typed Java/Kotlin bindings that the Kotlin Compose app
[ReadLater](../../apps/readlater) uses.

Trafilatura is a practical example of a library from the Python ecosystem with
no comparable drop-in for Go/Kotlin/Java/JS/TS: boilerplate removal, metadata,
language and date extraction are tuned against a large evaluation corpus and
the extractor is pure Python apart from `lxml`.

## Requirements

- `trafilatura==2.4.0`, pulling in `lxml`, `courlan`, `htmldate` (and its
  `dateparser` chain), `charset-normalizer`, `urllib3` and `certifi`.
- Target Python 3.14. The project wheelhouse (`wheels/`) contains locally
  built Android wheels for `lxml 6.2.1` and `regex 2026.12.32` for both ABIs:
  - `lxml` brings static `libxml2`/`libxslt`/`zlib`;
  - `regex` is required by `trafilatura -> htmldate -> dateparser` and is
    built from the repository recipe `recipes/regex` (with a `clock_gettime`
    patch for Android API 24).
- Other dependencies are pure-Python wheels resolved from PyPI by
  `pymobile bind`.

## Build

```bash
cd /home/interset/workspace/pymobile
PYTHONPATH=. python3 -m pymobile preflight -p examples/trafilatura_core
PYTHONPATH=. python3 -m pymobile bind -p examples/trafilatura_core --abis arm64-v8a
```

`--abis x86_64` builds the emulator variant. Output:

- `dist/trafilatura_core-0.1.0-android.aar`
- `dist/trafilatura_core-0.1.0-android.json`

The generated Java classes live in
`io.github.intersetwq.pymobile.trafilaturacore`:

- `TrafilaturaCore` (`start(context, dataDir, token) -> int`, `stop()`,
  `version()`) for service mode;
- `ReadClient` (`initialize(context)`, synchronous `extract(url)`,
  `extractHtml(html, url)`, async `extractAsync`/`extractHtmlAsync`);
- `Article` dataclass POJO (`getUrl`, `getTitle`, `getAuthor`, `getDate`,
  `getSitename`, `getExcerpt`, `getLanguage`, `getTags`, `getText`) and
  `PymobileException`.

`[android.extras]` enables `files`, so the AAR also contains `PymobileFiles`
and `PymobileFileProvider`.

## Service contract

The module exports `start(data_dir, token) -> port`, `stop()` and `version()`.
`trafilatura_core/__init__.py` re-exports them for pymobile.

All `/api/v1` endpoints require `Authorization: Bearer <token>`.
`GET /health` is public.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | `status`, core `version`, `python`, `trafilatura` version |
| `POST` | `/api/v1/extract` | Body `{"url": "https://..."}` fetches a page and extracts the article; `{"html": "...", "url": "https://..."}` extracts supplied HTML without network (`url` may be empty). Returns `200 {"article": {...}}` |

Article JSON fields: `url`, `title`, `author`, `date`, `sitename`, `excerpt`,
`language`, `tags`, `text` (Markdown) and `char_count`.

Errors: missing/wrong bearer token -> `401`; invalid JSON, missing fields,
bad URL (`ftp:`, missing host, control characters) or oversized input ->
`400`; download or extraction failure (for example a page with no main text)
-> `422`.

## Extraction pipeline

- `extract(url)` validates the http/https URL, calls
  `trafilatura.fetch_url(url)` (urllib3 + certifi, with trafilatura's SSRF
  protection left enabled), then extracts.
- `extract_html(html, url)` skips the network and extracts the supplied HTML;
  an empty `url` is allowed for offline content.
- Extraction uses `output_format="markdown"`, comments excluded, tables
  included, images and links disabled, and metadata from
  `trafilatura.extract_metadata`.
- trafilatura reads `settings.cfg` from `Path(__file__).parent` at import
  time, which fails when a pure wheel is imported from a zip archive on
  `sys.path` (the pymobile runtime layout). The core loads `settings.cfg`
  with `importlib.resources` into a `ConfigParser` and passes it explicitly to
  `extract()`/`fetch_url()`.
- `trafilatura` is imported lazily, so host unit tests use a fake module and
  service startup stays cheap.

## Verified

Verified on 2026-12-30 with the 0.2.0 self-hosted runtime (CPython 3.14.8):

- `pymobile wheel build` built and `pymobile wheel verify` accepted
  `regex-2026.12.32-cp314-cp314-android_24_{x86_64,arm64_v8a}.whl`
  (318,142 B / 312,302 B); the project wheelhouse provides these plus the
  existing `lxml 6.2.1` wheels.
- `pymobile preflight` resolved all 13 packages (`lxml`/`regex` native from
  the wheelhouse, the rest pure Python from PyPI).
- Host extraction with real trafilatura 2.4.0 parsed the ReadLater offline
  sample HTML into `The Quiet Craft of Reading on Paper` / Maya Linwood /
  Field Notes / `['reading', 'notebooks']` / 1,959 chars of Markdown,
  including when trafilatura was imported directly from its `.whl` zip.
- Self-contained AAR sizes: `arm64-v8a` 20,232,540 B (19.29 MiB),
  `x86_64` 20,867,995 B (19.90 MiB).

## Tests

Host tests use a fake `trafilatura` module and need no network or native
wheels:

```bash
cd /home/interset/workspace/pymobile
python3 -m unittest tests.test_trafilatura_core
```

Covered: URL/HTML validation, health/version, bearer auth, JSON errors,
`url` and `html` extraction modes, markdown extraction options, metadata
fields/tags/fallback, download and extraction failure -> 422, typed API
wrappers, and start/stop lifecycle.
