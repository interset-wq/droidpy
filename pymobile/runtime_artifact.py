"""Shared runtime artifact helpers and feature metadata (M5/M6)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from . import GRADLE_VERSION, __version__
from .config import ProjectConfig

RUNTIME_NAMESPACE = "io.github.intersetwq.pymobile.runtime"
RUNTIME_BRIDGE_CLASS = "PymobileRuntimeBridge"
RUNTIME_HOST_CLASS = "PymobileRuntimeHost"
RUNTIME_MODULE = "pymobile_runtime"
RUNTIME_ARTIFACT_ID = "pymobile-runtime"
RUNTIME_ENGINE = "pymobile"
FEATURE_ASSET_PREFIX = "pymobile/cores"
META_PREFIX = "META-INF/pymobile"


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
        / "pymobile"
        / "runtime"
        / "PymobileRuntimeHost.java.tmpl"
    )
    source = template.read_text(encoding="utf-8")
    return source.replace("__RUNTIME_VERSION__", __version__).replace(
        "__PYTHON_VERSION__", python_version
    )


def _write_embedded_json(aar: Path, entry_name: str, payload: dict) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(aar, "r") as source, zipfile.ZipFile(
        buffer, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            if info.filename == entry_name:
                continue
            target.writestr(info, source.read(info.filename))
        target.writestr(entry_name, json.dumps(payload, indent=2, sort_keys=True) + "\n")
    aar.write_bytes(buffer.getvalue())


def build_runtime_aar(
    python_version: str,
    abi: str,
    *,
    output_dir: str | Path | None = None,
    verbose: bool = False,
) -> tuple[Path, Path, dict]:
    """Build the shared pymobile runtime AAR for one Python version and one ABI."""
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
                    f"{path} is not a pymobile runtime AAR (missing runtime metadata)"
                ) from exc
    if data.get("kind") != "runtime":
        raise RuntimeArtifactError(f"{path} is not a pymobile runtime AAR")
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
    """Copy a feature AAR and embed its pymobile feature descriptor."""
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
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(full_aar) as source, zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            if info.filename == f"{META_PREFIX}/feature.json":
                continue
            target.writestr(info, source.read(info.filename))
        target.writestr(
            f"{META_PREFIX}/feature.json",
            json.dumps(embedded, indent=2, sort_keys=True) + "\n",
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
    "runtime_aar_name",
    "runtime_classifier",
    "stamp_feature_aar",
    "validate_runtime_for",
]
