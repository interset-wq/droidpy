"""Shared runtime artifact helpers and feature metadata (M5/M6)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from . import GRADLE_VERSION, __version__
from .config import ProjectConfig

RUNTIME_NAMESPACE = "io.github.intersetwq.droidpy.runtime"
RUNTIME_BRIDGE_CLASS = "DroidpyRuntimeBridge"
RUNTIME_HOST_CLASS = "DroidpyRuntimeHost"
RUNTIME_MODULE = "droidpy_runtime"
RUNTIME_ARTIFACT_ID = "droidpy-runtime"
RUNTIME_ENGINE = "droidpy"
FEATURE_ASSET_PREFIX = "droidpy/cores"
META_PREFIX = "META-INF/droidpy"
ZIP_FIXED_TIME = (1980, 1, 1, 0, 0, 0)


class RuntimeArtifactError(Exception):
    """Raised when a runtime or split feature artifact cannot be produced."""


def runtime_classifier(python_version: str, abi: str) -> str:
    return f"cp{python_version.replace('.', '')}-{abi}"


def runtime_aar_name(python_version: str, abi: str) -> str:
    return (
        f"{RUNTIME_ARTIFACT_ID}-{__version__}-"
        f"{runtime_classifier(python_version, abi)}.aar"
    )


def core_id_for(config: ProjectConfig) -> str:
    raw = config.name.strip()
    cleaned = "".join(ch if ch.isalnum() or ch in "_.-" else "_" for ch in raw)
    if not cleaned:
        raise RuntimeArtifactError(f"cannot derive a core id from project name {config.name!r}")
    return cleaned


def core_asset_path(core_id: str) -> str:
    return f"{FEATURE_ASSET_PREFIX}/{core_id}.imy"


def render_runtime_host_java(python_version: str) -> str:
    template = (
        Path(__file__).resolve().parent
        / "runtime"
        / "android"
        / "java"
        / "io"
        / "github"
        / "intersetwq"
        / "droidpy"
        / "runtime"
        / "DroidpyRuntimeHost.java.tmpl"
    )
    source = template.read_text(encoding="utf-8")
    return source.replace("__RUNTIME_VERSION__", __version__).replace(
        "__PYTHON_VERSION__", python_version
    )


def _deterministic_info(
    name: str, *, is_dir: bool = False, compress_type: int = zipfile.ZIP_DEFLATED
) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, ZIP_FIXED_TIME)
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED if is_dir else compress_type
    if is_dir:
        info.external_attr = (0o040755 << 16) | 0x10
    else:
        info.external_attr = 0o100644 << 16
    return info


def _build_deterministic_zip(entries: dict[str, tuple[bytes, bool]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for name in sorted(entries):
            data, is_dir = entries[name]
            target.writestr(
                _deterministic_info(
                    name,
                    is_dir=is_dir,
                    compress_type=zipfile.ZIP_STORED if is_dir else zipfile.ZIP_DEFLATED,
                ),
                data,
            )
    return buffer.getvalue()


def _normalize_nested_jar(data: bytes) -> bytes:
    """Rewrite a nested jar (classes.jar) with fixed metadata and sorted entries."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries: dict[str, tuple[bytes, bool]] = {}
            for info in archive.infolist():
                if info.is_dir():
                    entries[info.filename] = (b"", True)
                else:
                    entries[info.filename] = (archive.read(info.filename), False)
    except zipfile.BadZipFile:
        return data
    return _build_deterministic_zip(entries)


def rewrite_deterministic_aar(
    source: Path,
    destination: Path,
    *,
    extra_entries: dict[str, bytes] | None = None,
    remove_entries: set[str] | None = None,
) -> None:
    """Rewrite an AAR with sorted entries, fixed timestamps and normalized classes.jar."""
    if not source.is_file():
        raise RuntimeArtifactError(f"AAR not found: {source}")
    remove = remove_entries or set()
    extra = extra_entries or {}
    entries: dict[str, tuple[bytes, bool]] = {}
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            name = info.filename
            if name in remove or name in extra:
                continue
            if info.is_dir():
                entries[name] = (b"", True)
                continue
            data = archive.read(name)
            if name == "classes.jar":
                data = _normalize_nested_jar(data)
            entries[name] = (data, False)
    for name, data in extra.items():
        entries[name] = (data, False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(destination.name + ".tmp")
    temp.write_bytes(_build_deterministic_zip(entries))
    temp.replace(destination)


def _write_embedded_json(aar: Path, entry_name: str, payload: dict) -> None:
    extra = {
        entry_name: (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    }
    rewrite_deterministic_aar(aar, aar, extra_entries=extra, remove_entries={entry_name})


def build_runtime_aar(
    python_version: str,
    abi: str,
    *,
    output_dir: str | Path | None = None,
    verbose: bool = False,
) -> tuple[Path, Path, dict]:
    """Build the shared droidpy runtime AAR for one Python version and one ABI."""
    from .android import build_runtime_artifact

    return build_runtime_artifact(
        python_version, abi, output_dir=output_dir, verbose=verbose
    )


def load_runtime_metadata(runtime_aar: str | Path) -> dict:
    path = Path(runtime_aar).expanduser().resolve()
    if not path.is_file():
        raise RuntimeArtifactError(f"runtime AAR not found: {path}")
    sidecar = path.with_suffix(".json")
    if sidecar.is_file():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeArtifactError(f"invalid runtime metadata {sidecar}: {exc}") from exc
    else:
        with zipfile.ZipFile(path) as archive:
            try:
                data = json.loads(
                    archive.read(f"{META_PREFIX}/runtime.json").decode("utf-8")
                )
            except (KeyError, ValueError, OSError) as exc:
                raise RuntimeArtifactError(
                    f"{path} is not a droidpy runtime AAR (missing runtime metadata)"
                ) from exc
    if data.get("kind") != "runtime":
        raise RuntimeArtifactError(f"{path} is not a droidpy runtime AAR")
    return data


def validate_runtime_for(
    runtime_aar: str | Path, python_version: str, abi: str
) -> tuple[Path, dict]:
    path = Path(runtime_aar).expanduser().resolve()
    data = load_runtime_metadata(path)
    if data.get("runtime_engine") not in (None, RUNTIME_ENGINE):
        raise RuntimeArtifactError(
            f"runtime {path.name} uses unsupported engine {data.get('runtime_engine')}"
        )
    if data.get("python_version") != python_version:
        raise RuntimeArtifactError(
            f"runtime {path.name} targets Python {data.get('python_version')}, "
            f"but the feature needs Python {python_version}"
        )
    runtime_abi = data.get("abi") or (data.get("abis") or [None])[0]
    if runtime_abi != abi:
        raise RuntimeArtifactError(
            f"runtime {path.name} targets ABI {runtime_abi}, but the feature needs {abi}"
        )
    return path, data


def feature_metadata(
    *,
    core_id: str,
    asset: str,
    abi: str,
    python_version: str,
    runtime_version: str,
) -> dict:
    return {
        "kind": "feature",
        "core_id": core_id,
        "asset": asset,
        "abi": abi,
        "python_version": python_version,
        "runtime_version": runtime_version,
        "runtime_engine": RUNTIME_ENGINE,
    }


def stamp_feature_aar(
    full_aar: Path,
    destination: Path,
    *,
    core_id: str,
    abi: str,
    python_version: str,
    runtime_version: str,
    embedded_metadata: dict | None = None,
) -> dict:
    """Copy a feature AAR and embed its droidpy feature descriptor."""
    if not full_aar.is_file():
        raise RuntimeArtifactError(f"AAR not found: {full_aar}")
    asset_path = core_asset_path(core_id)
    embedded = feature_metadata(
        core_id=core_id,
        asset=asset_path,
        abi=abi,
        python_version=python_version,
        runtime_version=runtime_version,
    )
    if embedded_metadata:
        embedded.update(embedded_metadata)
    extra = {
        f"{META_PREFIX}/feature.json": (
            json.dumps(embedded, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
    }
    rewrite_deterministic_aar(
        full_aar,
        destination,
        extra_entries=extra,
        remove_entries={f"{META_PREFIX}/feature.json"},
    )
    return embedded


__all__ = [
    "FEATURE_ASSET_PREFIX",
    "GRADLE_VERSION",
    "META_PREFIX",
    "RUNTIME_ARTIFACT_ID",
    "RUNTIME_BRIDGE_CLASS",
    "RUNTIME_ENGINE",
    "RUNTIME_HOST_CLASS",
    "RUNTIME_MODULE",
    "RUNTIME_NAMESPACE",
    "RuntimeArtifactError",
    "build_runtime_aar",
    "core_asset_path",
    "core_id_for",
    "feature_metadata",
    "load_runtime_metadata",
    "render_runtime_host_java",
    "rewrite_deterministic_aar",
    "runtime_aar_name",
    "runtime_classifier",
    "stamp_feature_aar",
    "validate_runtime_for",
]
