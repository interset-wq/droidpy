"""Build and package the self-hosted droidpy CPython runtime payload."""

from __future__ import annotations

import base64
import email
import hashlib
import io
import json
import os
import re
import shutil
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from ._preflight_worker import (
    parse_wheel_filename,
    wheel_supports,
)
from .config import ProjectConfig
from .runtime_artifact import core_id_for

RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"
LOADER_SOURCE = RUNTIME_DIR / "droidpy_loader.py"
RUNTIME_HELPER_SOURCE = RUNTIME_DIR / "_droidpy_runtime.py"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
RUNTIME_LIBS = (
    "libssl_python.so",
    "libcrypto_python.so",
    "libsqlite3_python.so",
)
SKIP_STDLIB_DIRS = {
    "test",
    "tests",
    "idlelib",
    "tkinter",
    "turtledemo",
    "ensurepip",
    "venv",
    "pydoc_data",
    "curses",
    "lib2to3",
    "site-packages",
    "__pycache__",
    "lib-dynload",
}
SKIP_NATIVE_PREFIXES = (
    "_test",
    "_ctypes_test",
    "xx",
    "_xxtestfuzz",
    "_remote_debugging",
)
TRIPLETS = {
    "arm64-v8a": "aarch64-linux-android",
    "x86_64": "x86_64-linux-android",
}
PLATFORM_ABIS = {
    "arm64-v8a": "arm64_v8a",
    "x86_64": "x86_64",
}
# Android's package installer only extracts native libraries whose filenames
# start with "lib" (and end with ".so") into nativeLibraryDir for release
# builds, even when extractNativeLibs is true. Keep Python's extension suffix
# but add a lib-prefixed, droidpy-specific basename; droidpy_loader maps
# module names back to this filename.
NATIVE_MODULE_PREFIX = "libdroidpy_ext_"
# Extra shared libraries bundled in wheels are namespaced per feature/payload
# so jniLibs from multiple AARs cannot overwrite each other. Format:
# libdroidpy_dep_<namespace>__<original-basename>.so
NATIVE_LIBRARY_PREFIX = "libdroidpy_dep_"


def native_module_filename(module: str, suffix: str) -> str:
    return f"{NATIVE_MODULE_PREFIX}{module}{suffix}"


def native_library_namespace(name: str) -> str:
    """Return a filesystem-safe, delimiter-free namespace for a core/payload."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    return slug or "core"


def native_library_filename(namespace: str, basename: str) -> str:
    return f"{NATIVE_LIBRARY_PREFIX}{namespace}__{basename}"


class PayloadError(Exception):
    """Raised when the runtime payload cannot be assembled."""


@dataclass
class ResolvedWheel:
    name: str
    version: str
    filename: str
    path: Path
    sha256: str
    license: str = ""
    license_classifiers: tuple[str, ...] = ()


@dataclass
class PayloadInfo:
    abi: str
    python_version: str
    payload_id: str = ""
    asset_dir: str = ""
    stdlib_sha256: str = ""
    stdlib_size: int = 0
    wheels: list[dict] = field(default_factory=list)
    native_modules: list[str] = field(default_factory=list)
    native_libraries: list[dict] = field(default_factory=list)
    licenses: list[dict] = field(default_factory=list)
    feature_asset: str = ""
    wheel_files: str = "zip"

    def manifest_entry(self) -> dict:
        return {
            "abi": self.abi,
            "payload_id": self.payload_id,
            "asset_dir": self.asset_dir,
            "stdlib": {"name": "stdlib.zip", "sha256": self.stdlib_sha256},
            "wheels": self.wheels,
            "wheel_files": self.wheel_files,
            "droidpy_version": __version__,
        }


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


def write_zip(path: Path, entries: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries):
            archive.writestr(zip_info(name), entries[name])


def _wheel_dist_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def _dist_info_entries(
    name: str,
    version: str,
    files: dict[str, bytes],
    *,
    summary: str,
) -> dict[str, bytes]:
    dist = _wheel_dist_name(name)
    dist_info = f"{dist}-{version}.dist-info"
    metadata = (
        "Metadata-Version: 2.1\n"
        f"Name: {name}\n"
        f"Version: {version}\n"
        f"Summary: {summary}\n"
    ).encode("utf-8")
    wheel_meta = (
        "Wheel-Version: 1.0\n"
        "Generator: droidpy\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
    ).encode("utf-8")
    entries = dict(files)
    entries[f"{dist_info}/METADATA"] = metadata
    entries[f"{dist_info}/WHEEL"] = wheel_meta
    record_lines: list[str] = []
    for entry_name in sorted(entries):
        data = entries[entry_name]
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record_lines.append(f"{entry_name},sha256={digest},{len(data)}")
    record_lines.append(f"{dist_info}/RECORD,,")
    entries[f"{dist_info}/RECORD"] = ("\n".join(record_lines) + "\n").encode("utf-8")
    return entries


def build_app_wheel_entries(config: ProjectConfig) -> dict[str, bytes]:
    entries: dict[str, bytes] = {}
    root = config.python_root
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root).as_posix()
        parts = relative.split("/")
        if "__pycache__" in parts or relative.endswith((".pyc", ".pyo", ".DS_Store")):
            continue
        entries[relative] = path.read_bytes()
    if config.android.extras.recovery:
        entries["droidpy_recovery.py"] = (
            RUNTIME_DIR / "droidpy_recovery.py"
        ).read_bytes()
    return _dist_info_entries(
        config.name,
        config.version,
        entries,
        summary=config.description or f"Embedded {config.module} core",
    )


def build_app_wheel(config: ProjectConfig, output: Path) -> Path:
    entries = build_app_wheel_entries(config)
    write_zip(output, entries)
    return output


def build_stdlib_zip(
    prefix: Path,
    python_version: str,
    output: Path,
    *,
    exclude: tuple[str, ...] = (),
) -> tuple[int, int]:
    stdlib = prefix / "lib" / f"python{python_version}"
    if not (stdlib / "os.py").is_file():
        raise PayloadError(f"CPython stdlib not found under {stdlib}")
    excluded = tuple(item.strip("/") for item in exclude if item.strip("/"))
    entries: dict[str, bytes] = {}
    for path in sorted(stdlib.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(stdlib).as_posix()
        parts = relative.split("/")
        if any(part in SKIP_STDLIB_DIRS for part in parts):
            continue
        if any(part.startswith("config-") for part in parts):
            continue
        if relative.endswith((".pyc", ".pyo")):
            continue
        if any(relative == item or relative.startswith(item + "/") for item in excluded):
            continue
        entries[relative] = path.read_bytes()
    entries["droidpy_loader.py"] = LOADER_SOURCE.read_bytes()
    entries["_droidpy_runtime.py"] = RUNTIME_HELPER_SOURCE.read_bytes()
    write_zip(output, entries)
    return len(entries), output.stat().st_size


def _wheel_metadata(path: Path) -> tuple[str, tuple[str, ...]]:
    try:
        with zipfile.ZipFile(path) as archive:
            name = next(
                (n for n in archive.namelist() if n.endswith(".dist-info/METADATA")),
                None,
            )
            if name is None:
                return "", ()
            message = email.message_from_bytes(archive.read(name))
    except (OSError, zipfile.BadZipFile):
        return "", ()
    license_text = str(
        message.get("License-Expression") or message.get("License") or ""
    ).strip()
    classifiers = tuple(
        str(value)
        for value in message.get_all("Classifier", [])
        if str(value).startswith("License ::")
    )
    if not license_text and classifiers:
        license_text = classifiers[0].removeprefix("License :: OSI Approved :: ").strip()
    return license_text, classifiers


def _reject_forbidden_license(name: str, license_text: str, classifiers: tuple[str, ...]) -> None:
    combined = " | ".join([license_text, *classifiers])
    for classifier in classifiers:
        if re.search(r"GNU (Affero )?General Public License", classifier, re.IGNORECASE):
            raise PayloadError(f"{name} uses a GPL/AGPL license: {classifier}")
    tokens = re.findall(r"[A-Za-z0-9.+-]+", license_text)
    for token in tokens:
        if token.upper() in {"GPL", "GPL-2.0", "GPL-3.0", "AGPL", "AGPL-3.0"} or token.upper().startswith(
            ("GPL-", "AGPL-")
        ):
            raise PayloadError(f"{name} uses a forbidden license: {license_text}")
    _ = combined


def select_wheel_download(
    package: dict, python_version: str, abi: str, min_sdk: int
) -> dict:
    downloads = package.get("downloads") or []
    compatible = []
    for item in downloads:
        filename = str(item.get("filename") or "")
        tags = parse_wheel_filename(filename)
        if tags is None:
            continue
        kind = wheel_supports(tags, python_version, abi, min_sdk)
        if kind is not None:
            compatible.append((kind, item))
    if not compatible:
        raise PayloadError(
            f"no wheel for {package.get('name')} {package.get('version')} matches "
            f"CPython {python_version} on {abi}"
        )
    # Pure wheels are shared by all ABIs; prefer them when present.
    compatible.sort(key=lambda pair: 0 if pair[0] == "pure" else 1)
    return compatible[0][1]


def download_wheel(
    item: dict,
    *,
    config: ProjectConfig,
    cache_dir: Path,
) -> Path:
    filename = str(item.get("filename") or "")
    expected = item.get("sha256")
    local_path = item.get("path")
    if local_path:
        source = Path(str(local_path))
        if not source.is_file():
            raise PayloadError(f"local wheel not found: {source}")
        return source.resolve()
    if item.get("url"):
        parsed = urllib.parse.urlsplit(str(item["url"]))
        if parsed.scheme == "file":
            path = Path(urllib.parse.unquote(parsed.path))
            if not path.is_file():
                raise PayloadError(f"index wheel not found: {path}")
            return path.resolve()
    if config.wheelhouse_dir is not None:
        candidate = config.wheelhouse_dir / filename
        if candidate.is_file():
            return candidate.resolve()
    for wheel in config.local_wheels:
        if wheel.name == filename:
            return wheel
    url = item.get("url")
    if not url:
        raise PayloadError(f"no download URL for wheel {filename}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_name = (str(expected) + "-" + filename) if expected else filename
    destination = cache_dir / cache_name
    if destination.is_file():
        if not expected or sha256_file(destination) == expected:
            return destination
        destination.unlink()
    mirror = os.environ.get("DROIDPY_PYPI_PACKAGES_MIRROR", "").rstrip("/")
    fetch_url = str(url)
    if mirror and fetch_url.startswith("https://files.pythonhosted.org/"):
        fetch_url = mirror + "/" + fetch_url[len("https://files.pythonhosted.org/") :]
    temp = destination.with_name(destination.name + ".part")
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                fetch_url, headers={"User-Agent": "droidpy"}
            )
            with urllib.request.urlopen(request, timeout=120) as response, temp.open("wb") as out:
                shutil.copyfileobj(response, out, length=65536)
            actual = sha256_file(temp)
            if expected and actual != expected:
                raise PayloadError(
                    f"sha256 mismatch for {filename}: expected {expected}, got {actual}"
                )
            temp.replace(destination)
            return destination
        except Exception as error:  # noqa: BLE001 - retry network errors
            last_error = error
            try:
                temp.unlink()
            except OSError:
                pass
    raise PayloadError(f"cannot download {filename} from {url}: {last_error}")


def resolve_wheels(
    config: ProjectConfig,
    report: dict,
    *,
    python_version: str,
    abi: str,
    cache_dir: Path,
) -> list[ResolvedWheel]:
    wheels: list[ResolvedWheel] = []
    licenses: list[dict] = []
    seen: set[str] = set()
    for package in report.get("packages") or []:
        item = select_wheel_download(
            package, python_version, abi, config.android.min_sdk
        )
        filename = str(item["filename"])
        if filename in seen:
            continue
        seen.add(filename)
        path = download_wheel(item, config=config, cache_dir=cache_dir)
        sha = sha256_file(path)
        if item.get("sha256") and sha != item["sha256"]:
            raise PayloadError(
                f"sha256 mismatch for {path.name}: expected {item['sha256']}, got {sha}"
            )
        license_text, classifiers = _wheel_metadata(path)
        _reject_forbidden_license(str(package.get("name")), license_text, classifiers)
        wheels.append(
            ResolvedWheel(
                name=str(package.get("name")),
                version=str(package.get("version")),
                filename=filename,
                path=path,
                sha256=sha,
                license=license_text,
                license_classifiers=classifiers,
            )
        )
        licenses.append(
            {
                "name": str(package.get("name")),
                "version": str(package.get("version")),
                "license": license_text,
                "classifiers": list(classifiers),
            }
        )
    return wheels


def _copy_runtime_libs(prefix: Path, python_version: str, jni_dir: Path) -> int:
    libs = [f"libpython{python_version}.so", f"libpython{python_version.split('.')[0]}.so", *RUNTIME_LIBS]
    count = 0
    for name in libs:
        source = prefix / "lib" / name
        if not source.is_file():
            raise PayloadError(f"missing CPython runtime library: {source}")
        shutil.copy2(source, jni_dir / name)
        count += 1
    return count


def _package_stdlib_native(
    prefix: Path, python_version: str, abi: str, jni_dir: Path
) -> list[str]:
    triple = TRIPLETS[abi]
    digits = python_version.replace(".", "")
    suffix = f".cpython-{digits}-{triple}.so"
    dynload = prefix / "lib" / f"python{python_version}" / "lib-dynload"
    if not dynload.is_dir():
        raise PayloadError(f"CPython native module directory not found: {dynload}")
    modules: list[str] = []
    for source in sorted(dynload.glob("*.so")):
        if source.name.startswith(SKIP_NATIVE_PREFIXES):
            continue
        if not source.name.endswith(suffix):
            continue
        module = source.name[: -len(suffix)]
        shutil.copy2(source, jni_dir / native_module_filename(module, suffix))
        modules.append(module)
    if not modules:
        raise PayloadError(f"no stdlib native modules found under {dynload}")
    return modules


def _package_wheel_native(
    wheel: ResolvedWheel,
    python_version: str,
    abi: str,
    jni_dir: Path,
    *,
    namespace: str,
    seen_libraries: dict[str, str],
) -> tuple[list[str], list[dict]]:
    triple = TRIPLETS[abi]
    digits = python_version.replace(".", "")
    expected = f".cpython-{digits}-{triple}.so"
    extension_suffixes = (expected, ".abi3.so")
    modules: list[str] = []
    libraries: list[dict] = []
    try:
        with zipfile.ZipFile(wheel.path) as archive:
            for entry in archive.namelist():
                if not entry.endswith(".so"):
                    continue
                matched_suffix = next(
                    (suffix for suffix in extension_suffixes if entry.endswith(suffix)),
                    None,
                )
                if matched_suffix is not None:
                    stem = entry[: -len(matched_suffix)]
                    if any(part.endswith(".libs") for part in stem.split("/")):
                        raise PayloadError(
                            f"{wheel.filename}: native extension in shared-library directory is not supported: {entry}"
                        )
                    module = ".".join(stem.split("/"))
                    if any(part in ("", ".", "..") for part in module.split(".")):
                        raise PayloadError(f"{wheel.filename}: unsafe native module path: {entry}")
                    target = jni_dir / native_module_filename(module, matched_suffix)
                    target.write_bytes(archive.read(entry))
                    modules.append(module)
                    continue
                if ".cpython-" in entry:
                    raise PayloadError(
                        f"{wheel.filename}: native module {entry} does not match suffix {expected}"
                    )
                if entry.startswith("/") or ".." in entry.split("/"):
                    raise PayloadError(f"{wheel.filename}: unsafe shared library path: {entry}")
                basename = entry.rsplit("/", 1)[-1]
                if not re.match(r"^[A-Za-z0-9_.+-]+\.so$", basename):
                    raise PayloadError(
                        f"{wheel.filename}: unsupported shared library name: {entry}"
                    )
                previous = seen_libraries.get(basename)
                if previous is not None and previous != wheel.filename:
                    raise PayloadError(
                        f"shared library {basename} is bundled by both {previous} "
                        f"and {wheel.filename}"
                    )
                seen_libraries[basename] = wheel.filename
                target_name = native_library_filename(namespace, basename)
                target = jni_dir / target_name
                data = archive.read(entry)
                if target.exists() and target.read_bytes() != data:
                    raise PayloadError(
                        f"{wheel.filename}: conflicting shared library {basename} "
                        f"for namespace {namespace}"
                    )
                target.write_bytes(data)
                libraries.append({"name": basename, "file": target_name})
    except zipfile.BadZipFile as error:
        raise PayloadError(f"invalid wheel {wheel.path}: {error}") from error
    return modules, libraries


def _copy_wheel_without_native(wheel: ResolvedWheel, destination: Path) -> None:
    """Copy a wheel asset without native libraries already shipped in jniLibs."""
    try:
        with zipfile.ZipFile(wheel.path) as source, zipfile.ZipFile(destination, "w") as target:
            for info in source.infolist():
                if info.filename.endswith("/") or info.filename.endswith(".so"):
                    continue
                target.writestr(info, source.read(info))
    except zipfile.BadZipFile as error:
        raise PayloadError(f"invalid wheel {wheel.path}: {error}") from error


def _package_wheel_pure(
    wheel: ResolvedWheel, destination: Path
) -> None:
    try:
        with zipfile.ZipFile(wheel.path) as archive:
            for entry in archive.namelist():
                if entry.endswith("/") or entry.endswith(".so"):
                    continue
                if entry.startswith("/") or ".." in entry.split("/"):
                    raise PayloadError(f"{wheel.filename}: unsafe wheel entry {entry}")
                target = destination / entry
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(entry))
    except zipfile.BadZipFile as error:
        raise PayloadError(f"invalid wheel {wheel.path}: {error}") from error


def _payload_hash(staging: Path, *, wheel_files: str = "zip") -> str:
    digest = hashlib.sha256()
    digest.update(b"wheel_files=" + wheel_files.encode("utf-8") + b"\0")
    for path in sorted(p for p in staging.rglob("*") if p.is_file()):
        relative = path.relative_to(staging).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _write_feature_zip(
    destination: Path,
    app_entries: dict[str, bytes],
    wheels: list[ResolvedWheel],
) -> None:
    staging = destination.parent / ".feature-staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for name, data in app_entries.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for wheel in wheels:
        _package_wheel_pure(wheel, staging)
    entries: dict[str, bytes] = {}
    for path in sorted(p for p in staging.rglob("*") if p.is_file()):
        entries[path.relative_to(staging).as_posix()] = path.read_bytes()
    shutil.rmtree(staging)
    write_zip(destination, entries)


def prepare_runtime_payload(
    config: ProjectConfig,
    *,
    abi: str,
    python_version: str,
    prefix: Path,
    report: dict | None,
    assets_dir: Path,
    jni_dir: Path,
    cache_dir: Path,
    include_app: bool = True,
    shared_feature: bool = False,
    existing_manifests: list[dict] | None = None,
) -> PayloadInfo:
    """Populate assets and jniLibs for one ABI and return build metadata."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    jni_dir.mkdir(parents=True, exist_ok=True)
    info = PayloadInfo(
        abi=abi, python_version=python_version, wheel_files=config.wheel_files
    )
    wheels: list[ResolvedWheel] = []
    if include_app and report is not None:
        wheels = resolve_wheels(
            config,
            report,
            python_version=python_version,
            abi=abi,
            cache_dir=cache_dir,
        )
        info.licenses = [
            {
                "name": wheel.name,
                "version": wheel.version,
                "license": wheel.license,
                "classifiers": list(wheel.license_classifiers),
            }
            for wheel in wheels
        ]

    core_id = core_id_for(config)
    namespace = native_library_namespace(core_id)
    seen_libraries: dict[str, str] = {}
    if shared_feature:
        feature_path = f"droidpy/cores/{core_id}.imy"
        target = assets_dir / feature_path
        _write_feature_zip(target, build_app_wheel_entries(config), wheels)
        info.feature_asset = feature_path
        for wheel in wheels:
            modules, libraries = _package_wheel_native(
                wheel,
                python_version,
                abi,
                jni_dir,
                namespace=namespace,
                seen_libraries=seen_libraries,
            )
            info.native_modules.extend(modules)
            info.native_libraries.extend(libraries)
        return info

    staging = assets_dir / ".payload-staging"
    if staging.exists():
        shutil.rmtree(staging)
    wheels_dir = staging / "wheels"
    wheels_dir.mkdir(parents=True)
    stdlib_count, stdlib_size = build_stdlib_zip(
        prefix,
        python_version,
        staging / "stdlib.zip",
        exclude=config.stdlib_exclude,
    )
    _ = stdlib_count
    if include_app:
        app_wheel = wheels_dir / (
            f"{_wheel_dist_name(config.name)}-{config.version}-py3-none-any.whl"
        )
        build_app_wheel(config, app_wheel)
        for wheel in wheels:
            _copy_wheel_without_native(wheel, wheels_dir / wheel.filename)
            modules, libraries = _package_wheel_native(
                wheel,
                python_version,
                abi,
                jni_dir,
                namespace=namespace,
                seen_libraries=seen_libraries,
            )
            info.native_modules.extend(modules)
            info.native_libraries.extend(libraries)
    info.native_modules.extend(
        _package_stdlib_native(prefix, python_version, abi, jni_dir)
    )
    _copy_runtime_libs(prefix, python_version, jni_dir)

    info.stdlib_size = stdlib_size
    info.stdlib_sha256 = sha256_file(staging / "stdlib.zip")
    info.wheels = [
        {"name": path.name, "sha256": sha256_file(path)}
        for path in sorted(wheels_dir.glob("*.whl"))
    ]
    digest = _payload_hash(staging, wheel_files=config.wheel_files)
    cp = "cp" + python_version.replace(".", "")
    payload_id = f"{cp}-{abi}-{digest[:12]}"
    info.payload_id = payload_id
    info.asset_dir = f"droidpy/{payload_id}"
    final_dir = assets_dir / "droidpy" / payload_id
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    if final_dir.exists():
        shutil.rmtree(final_dir)
    staging.rename(final_dir)

    payloads = list(existing_manifests or [])
    payloads.append(info.manifest_entry())
    manifest = {"format": 2, "payloads": payloads}
    (assets_dir / "droidpy" / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return info
