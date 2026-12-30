# icrawler_core

Image search service core for Android, built with [pymobile](../../README.md). It
wraps [icrawler](https://github.com/hellock/icrawler) `0.6.10` (MIT) and exposes
a loopback HTTP API that the [PicPocket](../../apps/picpocket) app uses.

The Python side is a single pure-Python module (`icrawler_core.service`) on the
standard library `ThreadingHTTPServer`. Searches run icrawler's built-in Bing
and Baidu image crawlers in a worker thread; downloaded images land in an
ephemeral search directory. Saving an image copies it into a persistent
library stored in `library.json`.

## Requirements

- `icrawler==0.6.10` (pulls in `requests`, `beautifulsoup4`, `lxml`, `Pillow`
  and `PyYAML`).
- Target Python 3.14: the project wheelhouse (`wheels/`) contains locally
  built Android wheels for `lxml 6.2.1`, `Pillow 13.0.0` and `PyYAML 6.0.5`
  for both ABIs. Each wheel is built by the repository's `pymobile wheel`
  recipes against the official PEP 738 CPython 3.14 prefix; `pymobile bind`
  resolves the pure dependencies from PyPI and these native wheels from the
  wheelhouse.

## Build

```bash
cd /home/interset/workspace/pymobile
PYTHONPATH=. /usr/bin/python3 -m pymobile preflight -p examples/icrawler_core
PYTHONPATH=. /usr/bin/python3 -m pymobile bind -p examples/icrawler_core --abis arm64-v8a
```

`--abis x86_64` builds the emulator variant. Output:

- `dist/icrawler_core-0.1.0-android.aar`
- `dist/icrawler_core-0.1.0-android.json`

The generated Java bridge class is
`io.github.intersetwq.pymobile.icrawlercore.IcrawlerCore` with
`start(context, dataDir, token) -> int`, `stop()` and `version()`.

`[android.extras]` enables `files`, `media_store`, `permissions` and
`foreground_service`, so the AAR also contains `PymobileFiles`,
`PymobileFileProvider`, `PymobileMedia`, `PymobilePermissions` and
`PymobileForegroundService` plus their merged manifest entries
(M6.5 `arm64-v8a` AAR: 21,202,298 B / 20.2 MiB with extras and the self-hosted runtime payload).

## Service contract

The module exports `start(data_dir, token) -> port`, `stop()` and `version()`.
`icrawler_core/__init__.py` re-exports them for pymobile.

```python
from icrawler_core import start, stop, version

port = start("/data/user/0/.../files/icrawler", "secret-token")
```

All `/api/v1` endpoints require `Authorization: Bearer <token>`. `GET /health`
is public.

### Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | `status`, core `version`, `python`, `icrawler` version, `engines`, `max_limit`, `library_count` |
| `POST` | `/api/v1/search` | Body `{query, engine?, limit?}`. Creates a background search and returns `202 {job}`. Cancels active searches and clears old search caches first. |
| `GET` | `/api/v1/search/<id>` | Search job snapshot, including the growing `images` list |
| `POST` | `/api/v1/search/<id>/cancel` | Cancels an active search; partial images stay available |
| `GET` | `/api/v1/search/<id>/images/<index>` | Image bytes for an image in the current search (1-based `index`) |
| `POST` | `/api/v1/library` | Body `{job_id, index}`. Copies a search image into the library. Returns `201 {item, created: true}`, or `200 created: false` if that image was already saved. |
| `GET` | `/api/v1/library` | All saved images, newest first |
| `GET` | `/api/v1/library/<id>/content` | Saved image bytes |
| `DELETE` | `/api/v1/library/<id>` | Deletes a saved image and its file |

Input rules:

- `query`: non-empty string, at most 120 characters, no control characters.
- `engine`: `bing` (default) or `baidu`.
- `limit`: integer 1–60, default 24.

### Search job

```json
{
  "id": "9f1c2a7b3d4e",
  "query": "cat",
  "engine": "bing",
  "limit": 24,
  "state": "searching",
  "found": 3,
  "images": [
    {"index": 1, "name": "000001.jpg", "width": 1280, "height": 851, "bytes": 365146, "saved": false}
  ],
  "error": null,
  "created_at": 1798558934,
  "updated_at": 1798558936,
  "finished_at": null
}
```

- `state`: `queued` → `searching` → `finished`, or `error` / `cancelled`.
- `images` grows as icrawler's downloader threads finish files; `index` is the
  1-based position in that list. `saved` reflects whether the image is in the
  library.
- Only one search runs at a time: starting a new search cancels the previous
  job and removes its cache directory. Finished jobs stay queryable until
  pruned (the newest 30 completed jobs are kept).

### Library item

```json
{
  "id": "6f22eb07c67c",
  "name": "6f22eb07c67c.jpg",
  "title": "cat",
  "query": "cat",
  "engine": "bing",
  "width": 626,
  "height": 544,
  "bytes": 40273,
  "ext": "jpg",
  "mime": "image/jpeg",
  "created_at": 1798558934
}
```

Saved files live in `<data_dir>/icrawler/library/`, the index in
`<data_dir>/icrawler/library.json`, and transient search results in
`<data_dir>/icrawler/search/<job_id>/`.

## How icrawler is driven

- `_tracking_downloader_class` subclasses `icrawler.ImageDownloader` to report
  each completed file (`process_meta`) and to honour cancellation through
  `reach_max_num`. It also sets a shorter request timeout (8 s, 2 attempts) so
  dead image hosts do not stall a search.
- Bing runs with four downloader threads and `keyword`/`max_num`; Baidu uses
  the same interface.
- icrawler's Bing parser (`0.6.10`) only extracts image URLs ending in `.jpg`,
  so Bing results are JPEG-only. Baidu results may be WebP/JPEG; both are
  served with their real MIME type.

## Tests

Host tests use a fake `icrawler` module and do not need the real package:

```bash
cd /home/interset/workspace/pymobile
/usr/bin/python3 -m unittest tests.test_icrawler_core
```

Covered: input validation, auth, health, search lifecycle, cancellation and
partial results, new-search cleanup, error paths, save dedupe, library
listing/content/delete, persistence across restarts, corrupt index recovery.
