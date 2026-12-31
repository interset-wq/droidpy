"""Standalone dependency preflight worker.

Runs under a build Python that has pip (so ``pip._vendor.packaging`` is
available), fetches PyPI and configured index metadata, and prints a JSON report
to stdout.  The main droidpy process stays free of third-party imports.

Only the functions at the top of this file are pure stdlib, so they can be
imported directly by unit tests running on the host Python.
"""

from __future__ import annotations

import email
import gzip
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections import deque
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

PYPI_JSON = "https://pypi.org/pypi/"
CACHE_TTL_SECONDS = 24 * 60 * 60
FETCH_TIMEOUT_SECONDS = 20

SUGGESTIONS = {
    "pydantic-core": (
        "pydantic v2 requires this Rust extension and no compatible Android wheel "
        "was found. Build one with the droidpy pydantic-core recipe and add an "
        "index_url or wheelhouse, or pin pydantic==1.10.24 together with a FastAPI "
        "release that supports pydantic v1 (for example fastapi==0.120.0)."
    ),
    "curl-cffi": (
        "curl-cffi ships native TLS-impersonation bindings with no Android wheel; "
        "droidpy does not cover it."
    ),
    "uvloop": (
        "Optional uvicorn[standard] accelerator with no Android wheel. "
        "Install plain uvicorn without the [standard] extra."
    ),
    "httptools": (
        "Optional uvicorn[standard] accelerator with no Android wheel. "
        "Install plain uvicorn without the [standard] extra."
    ),
    "watchfiles": (
        "Optional uvicorn[standard] helper with no Android wheel. "
        "Install plain uvicorn without the [standard] extra."
    ),
    "pandas": (
        "pandas needs compiled extensions with no Android wheel configured; "
        "not covered by droidpy v0.1."
    ),
}


# ---------------------------------------------------------------------------
# Pure stdlib helpers (unit tested on the host interpreter)
# ---------------------------------------------------------------------------


def parse_wheel_filename(filename: str) -> dict | None:
    """Parse ``{dist}-{version}(-{build})?-{py}-{abi}-{plat}.whl``."""
    if not filename.endswith(".whl"):
        return None
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        return None
    return {
        "filename": filename,
        "name": parts[0],
        "version": parts[1],
        "build": parts[2] if len(parts) >= 6 else None,
        "python": parts[-3].split("."),
        "abi": parts[-2].split("."),
        "platform": parts[-1].split("."),
    }


def _pure_python_tag_ok(py_tag: str, python_version: str) -> bool:
    major, minor = python_version.split(".")
    return py_tag in (f"py{major}", f"py{major}{minor}", "py3")


def _cpython_abi_tag_ok(py_tag: str, abi_tag: str, python_version: str) -> bool:
    major, minor = python_version.split(".")
    cp = f"cp{major}{minor}"
    if py_tag == cp and abi_tag == cp:
        return True
    if abi_tag == "abi3" and py_tag.startswith("cp3") and py_tag[3:].isdigit():
        return int(py_tag[3:]) <= int(minor)
    return False


def wheel_supports(wheel: dict, python_version: str, abi: str, min_sdk: int) -> str | None:
    """Return ``"pure"``, ``"android"`` or ``None`` for one target ABI."""
    platform_abi = abi.replace("-", "_")
    for py_tag in wheel["python"]:
        for abi_tag in wheel["abi"]:
            for plat_tag in wheel["platform"]:
                if abi_tag == "none":
                    if plat_tag == "any":
                        if _pure_python_tag_ok(py_tag, python_version):
                            return "pure"
                        continue
                    # Platform-specific data/shared-library wheels such as
                    # Flet's flet-lib*.whl are tagged py3-none-android_24_*.
                    match = re.match(r"^android_(\d+)_(.+)$", plat_tag)
                    if not match:
                        continue
                    api, plat_abi = int(match.group(1)), match.group(2)
                    if (
                        api <= min_sdk
                        and plat_abi == platform_abi
                        and _pure_python_tag_ok(py_tag, python_version)
                    ):
                        return "android"
                    continue
                match = re.match(r"^android_(\d+)_(.+)$", plat_tag)
                if not match:
                    continue
                api, plat_abi = int(match.group(1)), match.group(2)
                if api <= min_sdk and plat_abi == platform_abi and _cpython_abi_tag_ok(
                    py_tag, abi_tag, python_version
                ):
                    return "android"
    return None


def local_wheel_requires_dist(path: str) -> list[str]:
    """Read ``Requires-Dist`` entries from a local wheel's METADATA file."""
    try:
        with zipfile.ZipFile(path) as archive:
            metadata_name = next(
                (name for name in archive.namelist() if name.endswith(".dist-info/METADATA")),
                None,
            )
            if metadata_name is None:
                return []
            message = email.message_from_string(
                archive.read(metadata_name).decode("utf-8", errors="replace")
            )
            return [str(value) for value in message.get_all("Requires-Dist", [])]
    except (OSError, zipfile.BadZipFile):
        return []


def wheel_requires_dist_from_url(
    url: str,
    cache_dir: str | Path | None,
    expected_sha256: str | None = None,
) -> list[str] | None:
    """Read Requires-Dist from a wheel URL and cache only the metadata list.

    Custom indexes such as pypi.flet.dev add platform support packages to the
    wheel's own METADATA (not to PyPI's project metadata), so dependency
    resolution must inspect the selected wheel when it comes from an index.
    """
    parsed = urlsplit(url)
    key = expected_sha256 or hashlib.sha256(url.encode("utf-8")).hexdigest()
    cache_path: Path | None = None
    if cache_dir:
        cache_path = Path(cache_dir) / "wheel-meta" / (key + ".json")
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and isinstance(cached.get("requires_dist"), list):
                    return [str(item) for item in cached["requires_dist"]]
            except (OSError, ValueError):
                pass
    temp_path: Path | None = None
    try:
        if parsed.scheme == "file":
            wheel_path = Path(unquote(parsed.path))
            if not wheel_path.is_file():
                return None
            requires_dist = local_wheel_requires_dist(str(wheel_path))
        elif parsed.scheme in ("http", "https"):
            cache_root = Path(cache_dir) if cache_dir else Path(tempfile.gettempdir())
            cache_root.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix="droidpy-wheel-", suffix=".whl", dir=cache_root)
            os.close(fd)
            temp_path = Path(name)
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "droidpy-preflight/0.1 (+https://github.com/)"},
            )
            with urllib.request.urlopen(request, timeout=120) as response, temp_path.open(
                "wb"
            ) as output:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    output.write(chunk)
            if expected_sha256:
                digest = hashlib.sha256()
                with temp_path.open("rb") as handle:
                    while True:
                        chunk = handle.read(1 << 20)
                        if not chunk:
                            break
                        digest.update(chunk)
                if digest.hexdigest() != expected_sha256:
                    return None
            requires_dist = local_wheel_requires_dist(str(temp_path))
        else:
            return None
    except (OSError, ValueError, urllib.error.URLError):
        return None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass
    if cache_path is not None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps({"requires_dist": list(requires_dist)}), encoding="utf-8"
            )
        except OSError:
            pass
    return list(requires_dist)


def marker_environment(python_version: str, abi: str) -> dict:
    major, minor = python_version.split(".")
    return {
        "implementation_name": "cpython",
        "implementation_version": f"{major}.{minor}.0",
        "os_name": "posix",
        "platform_machine": "aarch64" if abi == "arm64-v8a" else "x86_64",
        "platform_release": "",
        "platform_system": "Android",
        "platform_version": "",
        "platform_python_implementation": "CPython",
        "python_full_version": f"{major}.{minor}.0",
        "python_version": f"{major}.{minor}",
        "sys_platform": "android",
        "extra": "",
    }


# ---------------------------------------------------------------------------
# Network access with an on-disk cache
# ---------------------------------------------------------------------------


class Fetcher:
    def __init__(self, cache_dir: str | Path | None, *, timeout: float = FETCH_TIMEOUT_SECONDS):
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.timeout = timeout

    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".json")

    def get(self, url: str) -> tuple[int, str]:
        cache_path = self._cache_path(url)
        cached = None
        if cache_path is not None and cache_path.is_file():
            try:
                entry = json.loads(cache_path.read_text(encoding="utf-8"))
                cached = (int(entry["status"]), str(entry["body"]), float(entry.get("time", 0)))
                if time.time() - cached[2] < CACHE_TTL_SECONDS:
                    return cached[0], cached[1]
            except (OSError, ValueError, KeyError):
                cached = None
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "droidpy-preflight/0.1 (+https://github.com/)",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.status
                raw = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                body = raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            status = error.code
            body = ""
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            if cached is not None:
                return cached[0], cached[1]
            raise RuntimeError(f"network error fetching {url}: {error}") from error
        if cache_path is not None:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(
                    json.dumps({"status": status, "body": body, "time": time.time()}),
                    encoding="utf-8",
                )
            except OSError:
                pass
        return status, body


# ---------------------------------------------------------------------------
# Resolver (needs pip's vendored packaging module)
# ---------------------------------------------------------------------------


def _html_attr(attrs: str, name: str) -> str | None:
    match = re.search(
        r"\b" + re.escape(name) + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
        attrs,
        re.IGNORECASE,
    )
    if not match:
        return None
    value = match.group(1) if match.group(1) is not None else match.group(2)
    return html.unescape(value)


def parse_simple_index_entries(html_text: str, base_url: str) -> list[dict]:
    """Parse a PEP 503 page into wheel entries with URLs and optional hashes."""
    entries: list[dict] = []
    pattern = re.compile(r"<a\s+([^>]*)>(.*?)</a>", re.IGNORECASE | re.DOTALL)
    for match in pattern.finditer(html_text):
        attrs = match.group(1)
        href_value = _html_attr(attrs, "href")
        if not href_value:
            continue
        href = href_value.strip()
        path_name = unquote(urlsplit(href).path.rsplit("/", 1)[-1])
        text = html.unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        filename = path_name if path_name.endswith(".whl") else text
        if not filename.endswith(".whl"):
            continue
        fragment = urlsplit(href).fragment
        sha256 = None
        if fragment.startswith("sha256="):
            candidate = fragment[len("sha256="):]
            if re.fullmatch(r"[0-9a-fA-F]{64}", candidate):
                sha256 = candidate.lower()
        entries.append(
            {
                "filename": filename,
                "url": urljoin(base_url, href),
                "sha256": sha256,
                "requires_python": _html_attr(attrs, "data-requires-python"),
            }
        )
    return entries


def parse_simple_index(html_text: str, base_url: str) -> list[tuple[str, str]]:
    """Parse a PEP 503 project page into (wheel filename, absolute URL) pairs."""
    return [(item["filename"], item["url"]) for item in parse_simple_index_entries(html_text, base_url)]


def _read_requirement_lines(path: Path, warnings: list[str]) -> list[str]:
    lines: list[str] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        warnings.append(f"cannot read requirements file {path}: {error}")
        return lines
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Strip inline comments (" # ...").
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        if line.startswith(("-r", "--requirement")):
            parts = line.split(None, 1)
            if len(parts) == 2:
                nested = path.parent / parts[1].strip()
                lines.extend(_read_requirement_lines(nested, warnings))
            continue
        if line.startswith("-"):
            warnings.append(f"ignored pip option in {path.name}: {line}")
            continue
        lines.append(line)
    return lines


def _wheel_build_sort_key(wheel: dict) -> tuple[int, str]:
    tags = wheel.get("tags") or {}
    build = str(tags.get("build") or "")
    digits = ""
    for char in build:
        if char.isdigit():
            digits += char
        else:
            break
    return (int(digits) if digits else -1, build)


def resolve(request: dict, fetcher: Fetcher) -> dict:
    try:
        from pip._vendor.packaging.markers import Marker  # noqa: F401
        from pip._vendor.packaging.requirements import InvalidRequirement, Requirement
        from pip._vendor.packaging.specifiers import SpecifierSet
        from pip._vendor.packaging.utils import canonicalize_name
        from pip._vendor.packaging.version import InvalidVersion, Version
    except Exception as error:  # pragma: no cover - environment problem
        return {"fatal": f"build Python has no usable pip._vendor.packaging: {error}"}

    target_py = request["python_version"]
    abis = list(request["abis"])
    min_sdk = int(request["min_sdk"])
    cache_dir = request.get("cache_dir")
    warnings: list[str] = []
    problems: list[dict] = []

    raw_requirements = list(request.get("requirements") or [])
    if request.get("requirements_file"):
        raw_requirements.extend(
            _read_requirement_lines(Path(request["requirements_file"]), warnings)
        )

    env_base = marker_environment(target_py, abis[0])
    local_files_by_name: dict[str, list[dict]] = {}

    def register_local_wheel(path: str, filename: str, source: str, warn_incompatible: bool) -> None:
        tags = parse_wheel_filename(filename)
        if tags is None:
            warnings.append(f"{source} wheel has an unparsable filename: {filename}")
            return
        try:
            version = Version(tags["version"])
        except InvalidVersion:
            warnings.append(f"{source} wheel has an invalid version: {filename}")
            return
        name = canonicalize_name(tags["name"])
        compatible_abis = [
            abi for abi in abis if wheel_supports(tags, target_py, abi, min_sdk) is not None
        ]
        if warn_incompatible and not compatible_abis:
            warnings.append(
                f"local wheel {filename} is not compatible with CPython {target_py} on "
                f"Android ({', '.join(abis)})"
            )
        local_files_by_name.setdefault(name, []).append(
            {
                "kind": "wheel",
                "version": version,
                "version_key": str(version),
                "filename": filename,
                "source": source,
                "path": path,
                "tags": tags,
                "requires_dist": local_wheel_requires_dist(path),
            }
        )

    for item in request.get("local_wheels") or []:
        if not isinstance(item, dict) or not item.get("path") or not item.get("filename"):
            continue
        register_local_wheel(str(item["path"]), str(item["filename"]), "local", True)

    wheelhouse = request.get("wheelhouse")
    if wheelhouse:
        try:
            wheel_paths = sorted(Path(str(wheelhouse)).glob("*.whl"))
        except OSError as error:
            warnings.append(f"cannot scan wheelhouse {wheelhouse}: {error}")
            wheel_paths = []
        for path in wheel_paths:
            register_local_wheel(str(path), path.name, "wheelhouse", False)

    roots = []
    for line in raw_requirements:
        try:
            req = Requirement(line)
        except InvalidRequirement as error:
            warnings.append(f"cannot parse requirement {line!r}: {error}")
            continue
        if req.url:
            warnings.append(f"direct URL requirement is not preflighted: {req}")
            continue
        if req.marker is not None:
            try:
                if not req.marker.evaluate({**env_base, "extra": ""}):
                    continue
            except Exception:
                pass
        roots.append(req)

    # Cached network lookups keyed by URL.
    json_cache: dict[str, object] = {}
    text_cache: dict[str, str | None] = {}

    def get_json(url: str):
        if url in json_cache:
            return json_cache[url]
        try:
            status, body = fetcher.get(url)
        except RuntimeError as error:
            warnings.append(str(error))
            json_cache[url] = None
            return None
        if status != 200:
            json_cache[url] = None
            return None
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        json_cache[url] = data
        return data

    def get_text(url: str) -> str | None:
        if url in text_cache:
            return text_cache[url]
        try:
            status, body = fetcher.get(url)
        except RuntimeError as error:
            warnings.append(str(error))
            text_cache[url] = None
            return None
        value = body if status == 200 else None
        text_cache[url] = value
        return value

    def requires_python_ok(spec: str | None) -> bool:
        if not spec:
            return True
        try:
            return SpecifierSet(spec).contains(Version(f"{target_py}.0"), prereleases=True)
        except Exception:
            return True

    pypi_files_by_name: dict[str, list[dict]] = {}
    index_files_by_name: dict[str, list[dict]] = {}
    pypi_index_by_name: dict[str, object] = {}
    index_specs = [str(item) for item in (request.get("index_urls") or []) if str(item).strip()]
    reported_bad_indexes: set[str] = set()

    def load_index_files(name: str) -> list[dict]:
        if name in index_files_by_name:
            return index_files_by_name[name]
        files: list[dict] = []
        for spec in index_specs:
            if spec.startswith(("http://", "https://")):
                base = spec.rstrip("/") + "/" + name + "/"
                try:
                    status, body = fetcher.get(base)
                except RuntimeError as error:
                    if spec not in reported_bad_indexes:
                        warnings.append(f"custom index unreachable: {error}")
                        reported_bad_indexes.add(spec)
                    continue
                if status != 200:
                    continue
                entries = parse_simple_index_entries(body, base)
            else:
                page = Path(spec) / name / "index.html"
                if not page.is_file():
                    continue
                try:
                    entries = parse_simple_index_entries(
                        page.read_text(encoding="utf-8"), page.as_uri()
                    )
                except OSError as error:
                    warnings.append(f"cannot read custom index page {page}: {error}")
                    continue
            for entry in entries:
                filename = entry["filename"]
                tags = parse_wheel_filename(filename)
                if tags is None:
                    continue
                try:
                    version = Version(tags["version"])
                except InvalidVersion:
                    continue
                if not requires_python_ok(entry.get("requires_python")):
                    continue
                files.append(
                    {
                        "kind": "wheel",
                        "version": version,
                        "version_key": str(version),
                        "filename": filename,
                        "source": "index",
                        "index_url": spec,
                        "url": entry["url"],
                        "sha256": entry.get("sha256"),
                        "tags": tags,
                    }
                )
        index_files_by_name[name] = files
        return files

    def get_pypi_index(name: str):
        if name not in pypi_index_by_name:
            pypi_index_by_name[name] = get_json(f"{PYPI_JSON}{name}/json")
        return pypi_index_by_name[name]

    def load_pypi_files(name: str) -> list[dict]:
        if name in pypi_files_by_name:
            return pypi_files_by_name[name]
        files: list[dict] = []
        pypi = get_pypi_index(name)
        if isinstance(pypi, dict):
            for version_key, entries in (pypi.get("releases") or {}).items():
                try:
                    version = Version(version_key)
                except InvalidVersion:
                    continue
                for entry in entries or []:
                    filename = entry.get("filename", "")
                    if entry.get("yanked"):
                        continue
                    if filename.endswith((".tar.gz", ".zip", ".tar.bz2")):
                        files.append(
                            {
                                "kind": "sdist",
                                "version": version,
                                "version_key": version_key,
                                "filename": filename,
                                "source": "pypi",
                            }
                        )
                        continue
                    tags = parse_wheel_filename(filename)
                    if tags is None:
                        continue
                    if not requires_python_ok(entry.get("requires_python")):
                        continue
                    files.append(
                        {
                            "kind": "wheel",
                            "version": version,
                            "version_key": version_key,
                            "filename": filename,
                            "source": "pypi",
                            "url": entry.get("url"),
                            "sha256": (entry.get("digests") or {}).get("sha256"),
                            "tags": tags,
                        }
                    )
        pypi_files_by_name[name] = files
        return files

    def select_from(files: list[dict], specifier) -> tuple[dict | None, str | None]:
        grouped: dict = {}
        for item in files:
            grouped.setdefault(item["version"], []).append(item)
        first_issue: str | None = None
        for version in sorted(grouped, reverse=True):
            if not specifier.contains(version):
                continue
            entries = grouped[version]
            wheels = [entry for entry in entries if entry["kind"] == "wheel"]
            wheels.sort(key=_wheel_build_sort_key, reverse=True)
            pure = next(
                (
                    wheel
                    for wheel in wheels
                    if wheel_supports(wheel["tags"], target_py, abis[0], min_sdk) == "pure"
                ),
                None,
            )
            if pure is not None:
                return (
                    {
                        "version": version,
                        "version_key": pure["version_key"],
                        "kind": "pure",
                        "wheels": [pure],
                        "source": pure["source"],
                        "index_url": pure.get("index_url"),
                        "requires_dist": pure.get("requires_dist"),
                    },
                    None,
                )
            coverage: dict[str, dict | None] = {}
            for abi in abis:
                coverage[abi] = next(
                    (
                        wheel
                        for wheel in wheels
                        if wheel_supports(wheel["tags"], target_py, abi, min_sdk) == "android"
                    ),
                    None,
                )
            if all(coverage.values()):
                chosen = [coverage[abi] for abi in abis if coverage[abi] is not None]
                sources = sorted({wheel["source"] for wheel in chosen})
                return (
                    {
                        "version": version,
                        "version_key": chosen[0]["version_key"],
                        "kind": "native",
                        "wheels": chosen,
                        "source": sources[0] if len(sources) == 1 else "mixed",
                        "index_url": chosen[0].get("index_url")
                        if len(sources) == 1 and sources[0] == "index"
                        else None,
                        "requires_dist": chosen[0].get("requires_dist")
                        if all(wheel.get("requires_dist") is not None for wheel in chosen)
                        else None,
                    },
                    None,
                )
            if first_issue is None:
                if coverage and any(coverage.values()):
                    covered = ", ".join(abi for abi, wheel in coverage.items() if wheel)
                    first_issue = (
                        f"Android wheel exists only for: {covered}; configured ABIs are: "
                        f"{', '.join(abis)}"
                    )
                elif wheels:
                    sample = ", ".join(wheel["filename"] for wheel in wheels[:3])
                    first_issue = (
                        f"version {version} has no wheel compatible with CPython {target_py} on "
                        f"Android ({', '.join(abis)}); available handles: {sample}"
                    )
                else:
                    first_issue = (
                        f"version {version} only provides a source distribution; "
                        "droidpy packages binary Android wheels only"
                    )
        if first_issue is not None:
            return None, first_issue
        # Nothing satisfied the specifier at all.
        available = ", ".join(str(version) for version in sorted(grouped, reverse=True)[:5])
        return None, f"no release matches {specifier} (available: {available or 'none'})"

    pinned_files_cache: dict[str, list[dict] | None] = {}

    def load_pinned_pypi_files(name: str, pin: str) -> list[dict] | None:
        """Fetch a single release's files without downloading the full index."""
        key = f"{name}=={pin}"
        if key in pinned_files_cache:
            return pinned_files_cache[key]
        try:
            version = Version(pin)
        except InvalidVersion:
            pinned_files_cache[key] = None
            return None
        normalized = str(version)
        data = get_json(f"{PYPI_JSON}{name}/{normalized}/json")
        if not isinstance(data, dict):
            pinned_files_cache[key] = None
            return None
        files: list[dict] = []
        for entry in data.get("urls") or []:
            filename = entry.get("filename", "")
            if entry.get("yanked"):
                continue
            if filename.endswith((".tar.gz", ".zip", ".tar.bz2")):
                files.append(
                    {
                        "kind": "sdist",
                        "version": version,
                        "version_key": normalized,
                        "filename": filename,
                        "source": "pypi",
                    }
                )
                continue
            tags = parse_wheel_filename(filename)
            if tags is None:
                continue
            if not requires_python_ok(entry.get("requires_python")):
                continue
            files.append(
                {
                    "kind": "wheel",
                    "version": version,
                    "version_key": normalized,
                    "filename": filename,
                    "source": "pypi",
                    "url": entry.get("url"),
                    "sha256": (entry.get("digests") or {}).get("sha256"),
                    "tags": tags,
                }
            )
        pinned_files_cache[key] = files
        return files

    def exact_pin(specifier) -> str | None:
        pins: list[str] = []
        for spec in specifier:
            operator = getattr(spec, "operator", "")
            version_text = str(getattr(spec, "version", ""))
            if operator in ("==", "===") and "*" not in version_text:
                pins.append(version_text)
            else:
                # Ranges and other operators mean the full index is needed.
                return None
        return pins[0] if len(pins) == 1 else None

    def select_candidate(name: str, specifier) -> tuple[dict | None, str | None]:
        local = local_files_by_name.get(name, [])
        if local:
            candidate, _ = select_from(local, specifier)
            if candidate is not None:
                return candidate, None
        # Project-configured indexes take priority over PyPI.
        index_files = load_index_files(name)
        if index_files:
            candidate, _ = select_from(index_files, specifier)
            if candidate is not None:
                return candidate, None
        pin = exact_pin(specifier)
        if pin is not None:
            pinned = load_pinned_pypi_files(name, pin)
            if pinned is not None:
                candidate, _ = select_from(index_files + pinned, specifier)
                if candidate is not None:
                    return candidate, None
                combined = pinned + index_files + local
                return select_from(combined, specifier)
        pypi_files = load_pypi_files(name)
        candidate, _ = select_from(pypi_files, specifier)
        if candidate is not None:
            return candidate, None
        combined = pypi_files + index_files + local
        return select_from(combined, specifier)

    def get_requires_dist(name: str, version_key: str, version) -> list[str] | None:
        # A pinned release was already fetched through its version endpoint.
        version_url = f"{PYPI_JSON}{name}/{version_key}/json"
        if version_url in json_cache:
            data = json_cache[version_url]
            if isinstance(data, dict):
                return list((data.get("info") or {}).get("requires_dist") or [])
        index = get_pypi_index(name)
        if isinstance(index, dict):
            info = index.get("info") or {}
            try:
                if Version(str(info.get("version", ""))) == version:
                    return list(info.get("requires_dist") or [])
            except InvalidVersion:
                pass
        data = get_json(version_url)
        if not isinstance(data, dict):
            return None
        info = data.get("info") or {}
        return list(info.get("requires_dist") or [])

    selected: dict[str, dict] = {}
    queue: deque = deque()

    def expand(record: dict, extras_to_try: set[str], chain: list[str]) -> None:
        for raw in record["requires_dist"]:
            if raw in record["done"]:
                continue
            try:
                dep = Requirement(raw)
            except InvalidRequirement:
                continue
            included = dep.marker is None
            if not included:
                for extra in extras_to_try:
                    try:
                        if dep.marker.evaluate({**env_base, "extra": extra}):
                            included = True
                            break
                    except Exception:
                        pass
            if not included:
                continue
            record["done"].add(raw)
            if dep.url:
                warnings.append(f"direct URL dependency is not preflighted: {dep}")
                continue
            queue.append((dep, chain))

    for req in roots:
        queue.append((req, []))

    while queue:
        req, chain = queue.popleft()
        name = canonicalize_name(req.name)
        record = selected.get(name)
        if record is None:
            candidate, detail = select_candidate(name, req.specifier)
            if candidate is None:
                problems.append(
                    {
                        "name": name,
                        "requirement": str(req),
                        "kind": "missing-native",
                        "required_by": list(chain),
                        "detail": detail,
                        "suggestion": SUGGESTIONS.get(name),
                    }
                )
                continue
            if candidate.get("requires_dist") is not None:
                requires_dist = list(candidate["requires_dist"])
            else:
                requires_dist = None
                if candidate.get("source") in ("index", "mixed") or candidate.get("index_url"):
                    for wheel in candidate.get("wheels") or []:
                        wheel_url = wheel.get("url")
                        if not wheel_url:
                            continue
                        fetched = wheel_requires_dist_from_url(
                            str(wheel_url), cache_dir, wheel.get("sha256")
                        )
                        if fetched is not None:
                            requires_dist = fetched
                            break
                if requires_dist is None:
                    if candidate.get("index_url"):
                        warnings.append(
                            f"could not read wheel metadata for {name} "
                            f"{candidate['version']} from the index; using PyPI metadata"
                        )
                    requires_dist = get_requires_dist(
                        name, str(candidate["version_key"]), candidate["version"]
                    )
            if requires_dist is None:
                warnings.append(
                    f"could not fetch dependency metadata for {name} {candidate['version']}; "
                    "its transitive dependencies were not preflighted"
                )
                requires_dist = []
            record = {
                "name": name,
                "version": str(candidate["version"]),
                "kind": candidate["kind"],
                "source": candidate["source"],
                "index_url": candidate.get("index_url"),
                "wheels": [wheel["filename"] for wheel in candidate["wheels"]],
                "downloads": [
                    {
                        "filename": wheel["filename"],
                        "url": wheel.get("url"),
                        "path": wheel.get("path"),
                        "sha256": wheel.get("sha256"),
                    }
                    for wheel in candidate["wheels"]
                ],
                "required_by": list(chain),
                "extras": set(req.extras),
                "requires_dist": requires_dist,
                "done": set(),
            }
            selected[name] = record
            expand(record, {""} | set(req.extras), chain + [f"{name} {record['version']}"])
            continue
        if not req.specifier.contains(Version(record["version"])):
            problems.append(
                {
                    "name": name,
                    "requirement": str(req),
                    "kind": "conflict",
                    "required_by": list(chain),
                    "detail": (
                        f"{name}{req.specifier} was requested by "
                        f"{' -> '.join(chain) or 'the project'}, but "
                        f"{record['version']} was already selected earlier"
                    ),
                    "suggestion": "Pin a single compatible version of this package.",
                }
            )
            continue
        new_extras = set(req.extras) - record["extras"]
        if new_extras:
            record["extras"] |= new_extras
            expand(record, new_extras, chain + [f"{name} {record['version']}"])

    packages = []
    for record in sorted(selected.values(), key=lambda item: item["name"]):
        package = {
            "name": record["name"],
            "version": record["version"],
            "kind": record["kind"],
            "source": record["source"],
            "wheels": record["wheels"],
            "downloads": record["downloads"],
            "required_by": record["required_by"],
            "extras": sorted(record["extras"]),
        }
        if record.get("index_url"):
            package["index_url"] = record["index_url"]
        packages.append(package)
    return {
        "ok": not problems,
        "target": {"python_version": target_py, "min_sdk": min_sdk, "abis": abis},
        "packages": packages,
        "problems": problems,
        "warnings": warnings,
    }


def _prefer_ipv4() -> None:
    """Prefer IPv4 in this worker process (many CI hosts have broken IPv6)."""
    import socket

    original = socket.getaddrinfo

    def ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
        if family in (0, socket.AF_UNSPEC):
            try:
                return original(host, port, socket.AF_INET, type, proto, flags)
            except OSError:
                pass
        return original(host, port, family, type, proto, flags)

    socket.getaddrinfo = ipv4_first  # type: ignore[assignment]


def main() -> int:
    _prefer_ipv4()
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError as error:
        print(json.dumps({"fatal": f"invalid preflight request: {error}"}))
        return 2
    try:
        report = resolve(request, Fetcher(request.get("cache_dir")))
    except Exception as error:  # keep preflight non-fatal for the caller
        print(json.dumps({"fatal": f"preflight worker crashed: {type(error).__name__}: {error}"}))
        return 2
    print(json.dumps(report, ensure_ascii=False))
    return 0 if "fatal" not in report else 2


if __name__ == "__main__":
    raise SystemExit(main())
