"""Android AAR build pipeline backed by Chaquopy."""

from __future__ import annotations

import glob
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from . import CHAUQOPY_VERSION, GRADLE_VERSION, __version__
from .config import ProjectConfig
from .runtime_artifact import runtime_classifier
from .templates import (
    render_bridge_java,
    render_gradle_properties,
    render_local_properties,
    render_manifest,
    render_module_build_gradle,
    render_root_build_gradle,
    render_settings_gradle,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates" / "gradle-wrapper"
WORKSPACE_RELATIVE = Path(".pymobile") / "android"
MODULE_NAME = "pymobile-core"


class BuildError(Exception):
    """Raised when the Android build cannot be completed."""


@dataclass(frozen=True)
class BuildResult:
    aar: Path
    metadata_path: Path
    metadata: dict
    workspace: Path


def find_android_sdk() -> Path | None:
    """Locate the Android SDK from the environment or common install paths."""
    candidates: list[Path] = []
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(variable)
        if value:
            candidates.append(Path(value))
    candidates.extend(
        [
            Path.home() / "Android" / "Sdk",
            Path.home() / "Library" / "Android" / "sdk",
            Path("/opt/android-sdk"),
        ]
    )
    for candidate in candidates:
        if (candidate / "platforms").is_dir():
            return candidate
    return None


def _probe_python(executable: str, major_minor: str) -> str | None:
    """Return the pip version if *executable* has the requested Python version."""
    script = (
        "import sys\n"
        "expected = sys.argv[1]\n"
        "actual = '%d.%d' % sys.version_info[:2]\n"
        "if actual != expected:\n"
        "    print('VERSION:' + actual)\n"
        "    raise SystemExit(2)\n"
        "try:\n"
        "    import pip\n"
        "except Exception as exc:\n"
        "    print('NOPIP:' + str(exc))\n"
        "    raise SystemExit(3)\n"
        "print('OK:' + getattr(pip, '__version__', 'unknown'))\n"
    )
    try:
        result = subprocess.run(
            [executable, "-c", script, major_minor],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or "").strip().splitlines()
    if result.returncode == 0 and output and output[-1].startswith("OK:"):
        return output[-1][3:]
    return None


def _candidate_build_pythons(config: ProjectConfig) -> list[str]:
    major_minor = config.android.python_version
    major, minor = major_minor.split(".")
    candidates: list[str] = []
    if config.android.build_python:
        candidates.append(os.path.expanduser(config.android.build_python))
    if os.environ.get("PYMOBILE_BUILD_PYTHON"):
        candidates.append(os.environ["PYMOBILE_BUILD_PYTHON"])
    candidates.append(sys.executable)
    for name in (f"python{major_minor}", f"python{major}.{minor}", "python3", "python"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    uv_root = Path(os.environ.get("UV_PYTHON_INSTALL_DIR", str(Path.home() / ".local" / "share" / "uv" / "python")))
    patterns = [
        f"cpython-{major_minor}*/bin/python{major_minor}",
        f"cpython-{major_minor}*/bin/python{major}.{minor}",
        f"cpython-{major_minor}*/bin/python3",
    ]
    for pattern in patterns:
        candidates.extend(sorted(glob.glob(str(uv_root / pattern))))
    return candidates


def detect_build_python(config: ProjectConfig) -> str:
    """Find a build-machine Python that matches Chaquopy's major.minor requirement."""
    target = config.android.python_version
    seen: set[str] = set()
    for candidate in _candidate_build_pythons(config):
        if candidate in seen or not os.path.exists(candidate):
            continue
        seen.add(candidate)
        if _probe_python(candidate, target) is not None:
            return candidate
    raise BuildError(
        f"Chaquopy requires a build Python {target}.x with pip to be available. "
        f"Set [android] build_python to such an interpreter, or set PYMOBILE_BUILD_PYTHON. "
        f"Install one with: uv python install {target}"
    )


def _copy_wrapper(workspace: Path) -> None:
    if not (TEMPLATES_DIR / "gradlew").is_file():
        raise BuildError(f"Gradle wrapper templates are missing: {TEMPLATES_DIR}")
    for source in TEMPLATES_DIR.rglob("*"):
        relative = source.relative_to(TEMPLATES_DIR)
        destination = workspace / relative
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    for name in ("gradlew",):
        path = workspace / name
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _prepare_workspace(
    config: ProjectConfig,
    build_python: str,
    android_sdk: Path,
    shared_runtime: dict | None = None,
) -> Path:
    workspace = config.root / WORKSPACE_RELATIVE
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    _copy_wrapper(workspace)

    module_dir = workspace / MODULE_NAME
    java_package_dir = module_dir / "src" / "main" / "java" / Path(*config.android.namespace.split("."))
    python_dir = module_dir / "src" / "main" / "python"
    java_package_dir.mkdir(parents=True, exist_ok=True)
    (module_dir / "src" / "main").mkdir(parents=True, exist_ok=True)

    requirements_file: Path | None = None
    if config.requirements_file:
        requirements_file = (config.root / config.requirements_file).resolve()

    (workspace / "settings.gradle").write_text(render_settings_gradle(), encoding="utf-8")
    (workspace / "build.gradle").write_text(render_root_build_gradle(), encoding="utf-8")
    (workspace / "gradle.properties").write_text(render_gradle_properties(), encoding="utf-8")
    (workspace / "local.properties").write_text(
        render_local_properties(str(android_sdk)), encoding="utf-8"
    )
    (module_dir / "build.gradle").write_text(
        render_module_build_gradle(
            config, build_python, requirements_file, shared_runtime=shared_runtime
        ),
        encoding="utf-8",
    )
    (module_dir / "src" / "main" / "AndroidManifest.xml").write_text(
        render_manifest(config), encoding="utf-8"
    )
    (java_package_dir / f"{config.android.java_class}.java").write_text(
        render_bridge_java(config, shared_runtime=shared_runtime), encoding="utf-8"
    )
    if config.bind.exports:
        from .bindings import PYTHON_RUNTIME_SOURCE, generate_bindings

        for filename, source in generate_bindings(config, shared_runtime=shared_runtime).items():
            (java_package_dir / filename).write_text(source, encoding="utf-8")
    if config.android.extras.enabled:
        from .extras import render_extras

        for filename, source in render_extras(config).items():
            (java_package_dir / filename).write_text(source, encoding="utf-8")
    shutil.copytree(
        config.python_root,
        python_dir,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store"),
    )
    if config.bind.exports:
        (python_dir / "_pymobile_runtime.py").write_text(PYTHON_RUNTIME_SOURCE, encoding="utf-8")
    if config.android.extras.recovery:
        from .extras import recovery_helper_source

        (python_dir / "pymobile_recovery.py").write_text(recovery_helper_source(), encoding="utf-8")
    return workspace


def _run_gradle(workspace: Path, android_sdk: Path, extra_args: list[str], verbose: bool) -> str:
    command = [
        str(workspace / "gradlew"),
        f":{MODULE_NAME}:assembleRelease",
        "--no-daemon",
        "--console=plain",
        *extra_args,
    ]
    env = os.environ.copy()
    env["ANDROID_HOME"] = str(android_sdk)
    env["ANDROID_SDK_ROOT"] = str(android_sdk)
    tail: deque[str] = deque(maxlen=80)
    process = subprocess.Popen(
        command,
        cwd=str(workspace),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    for line in process.stdout:
        tail.append(line.rstrip("\n"))
        if verbose:
            print(line.rstrip("\n"), flush=True)
    returncode = process.wait()
    output = "\n".join(tail)
    if returncode != 0:
        raise BuildError(
            "Gradle build failed (exit code "
            f"{returncode}). Last lines:\n{output}\n\n"
            f"Generated project kept at: {workspace}\n"
            "Re-run with --verbose to see the full build log."
        )
    return output


def inspect_aar(path: str | Path, expected_class: str | None = None) -> dict:
    """Return a summary of an AAR's contents."""
    aar = Path(path)
    if not aar.is_file():
        raise BuildError(f"AAR not found: {aar}")
    data = aar.read_bytes()
    native_libs: dict[str, list[str]] = {}
    asset_entries = 0
    top_level: dict[str, int] = {}
    bridge_found = False
    class_count = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            head = name.split("/", 1)[0]
            top_level[head] = top_level.get(head, 0) + 1
            parts = name.split("/")
            if len(parts) == 3 and parts[0] == "jni" and parts[2].endswith(".so"):
                native_libs.setdefault(parts[1], []).append(parts[2])
            elif len(parts) >= 3 and parts[0] == "jni":
                native_libs.setdefault(parts[1], [])
            if name.startswith("assets/"):
                asset_entries += 1
            if name == "classes.jar":
                with zipfile.ZipFile(io.BytesIO(archive.read(name))) as classes:
                    entries = classes.namelist()
                class_count = sum(1 for entry in entries if entry.endswith(".class"))
                if expected_class and expected_class in entries:
                    bridge_found = True
    for abi in native_libs:
        native_libs[abi] = sorted(set(native_libs[abi]))
    abis = sorted(native_libs)
    return {
        "path": str(aar),
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "top_level_counts": dict(sorted(top_level.items())),
        "abis": abis,
        "native_libs": native_libs,
        "asset_entries": asset_entries,
        "class_count": class_count,
        "bridge_class_found": bridge_found,
    }


def build_android(
    config: ProjectConfig,
    *,
    output_dir: str | Path | None = None,
    gradle_extra_args: list[str] | None = None,
    verbose: bool = False,
    shared_runtime: bool = False,
    runtime_aar: str | Path | None = None,
) -> BuildResult:
    """Build a release AAR for the configured Python service core."""
    split_info: dict | None = None
    runtime_metadata: dict | None = None
    runtime_path: Path | None = None
    if shared_runtime:
        if not runtime_aar:
            raise BuildError(
                "--shared-runtime requires a runtime AAR (pass --runtime-aar PATH or place "
                "pymobile-runtime-<version>-<classifier>.aar in the project's dist/ directory)"
            )
        if len(config.android.abis) != 1:
            raise BuildError(
                "shared runtime builds require exactly one ABI; pass --abis arm64-v8a or x86_64"
            )
        from .runtime_artifact import (
            RuntimeArtifactError,
            core_asset_path,
            core_id_for,
            runtime_classifier,
            validate_runtime_for,
        )

        try:
            runtime_path, runtime_metadata = validate_runtime_for(
                runtime_aar, config.android.python_version, config.android.abis[0]
            )
        except RuntimeArtifactError as exc:
            raise BuildError(str(exc)) from exc
        core_id = core_id_for(config)
        split_info = {
            "core_id": core_id,
            "asset_path": core_asset_path(core_id),
            "runtime_aar": str(runtime_path),
            "runtime_version": runtime_metadata.get("runtime_version", __version__),
            "classifier": runtime_classifier(
                config.android.python_version, config.android.abis[0]
            ),
        }
    android_sdk = find_android_sdk()
    if android_sdk is None:
        raise BuildError(
            "Android SDK not found. Set ANDROID_HOME (or ANDROID_SDK_ROOT) to an SDK "
            "installation containing a platforms/ directory."
        )
    build_python = detect_build_python(config)
    workspace = _prepare_workspace(
        config, build_python, android_sdk, shared_runtime=split_info
    )
    _run_gradle(workspace, android_sdk, gradle_extra_args or [], verbose)

    built_aar = workspace / MODULE_NAME / "build" / "outputs" / "aar" / f"{MODULE_NAME}-release.aar"
    if not built_aar.is_file():
        raise BuildError(f"Gradle finished but the AAR was not found: {built_aar}")

    destination_dir = Path(output_dir).expanduser().resolve() if output_dir else config.root / "dist"
    destination_dir.mkdir(parents=True, exist_ok=True)
    aar_name = f"{config.name}-{config.version}-android.aar"
    destination = destination_dir / aar_name
    if split_info is not None:
        from .runtime_artifact import RuntimeArtifactError, split_feature_aar

        try:
            split_feature_aar(
                built_aar,
                destination,
                core_id=split_info["core_id"],
                abi=config.android.abis[0],
                python_version=config.android.python_version,
                runtime_version=split_info["runtime_version"],
            )
        except RuntimeArtifactError as exc:
            raise BuildError(str(exc)) from exc
    else:
        shutil.copy2(built_aar, destination)

    inspection = inspect_aar(destination, expected_class=config.class_file)
    if not inspection["bridge_class_found"]:
        raise BuildError(
            f"Generated bridge class {config.class_file} was not found in the AAR's classes.jar"
        )
    metadata = {
        "name": config.name,
        "version": config.version,
        "description": config.description,
        "platform": "android",
        "artifact": aar_name,
        "sha256": inspection["sha256"],
        "size_bytes": inspection["size_bytes"],
        "abis": (
            [config.android.abis[0]] if split_info is not None else inspection["abis"]
        ),
        "abi": config.android.abis[0] if len(config.android.abis) == 1 else None,
        "python_version": config.android.python_version,
        "build_python": build_python,
        "min_sdk": config.android.min_sdk,
        "namespace": config.android.namespace,
        "java_class": config.android.java_class,
        "bridge_class": config.class_file,
        "bridge_class_found": inspection["bridge_class_found"],
        "bindings": (
            {
                "client_class": config.bind_client_class,
                "exports": list(config.bind.exports),
            }
            if config.bind.exports
            else None
        ),
        "extras": [
            name
            for name in ("files", "media_store", "permissions", "foreground_service", "recovery")
            if getattr(config.android.extras, name)
        ],
        "service": {
            "module": config.module,
            "start": config.service.start,
            "stop": config.service.stop,
            "version": config.service.version,
        },
        "requirements": list(config.requirements),
        "requirements_file": config.requirements_file,
        "classifier": (
            split_info["classifier"]
            if split_info is not None
            else (
                runtime_classifier(
                    config.android.python_version, config.android.abis[0]
                )
                if len(config.android.abis) == 1
                else None
            )
        ),
        "runtime_version": (
            split_info["runtime_version"] if split_info is not None else None
        ),
        "runtime": (
            {
                "shared": True,
                "version": split_info["runtime_version"],
                "core_id": split_info["core_id"],
                "asset": split_info["asset_path"],
                "classifier": split_info["classifier"],
                "abi": config.android.abis[0],
                "python_version": config.android.python_version,
                "runtime_aar": runtime_path.name if runtime_path is not None else None,
            }
            if split_info is not None
            else None
        ),
        "chaquopy_version": CHAUQOPY_VERSION,
        "gradle_version": GRADLE_VERSION,
        "pymobile_version": __version__,
    }
    metadata_path = destination_dir / f"{config.name}-{config.version}-android.json"
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return BuildResult(aar=destination, metadata_path=metadata_path, metadata=metadata, workspace=workspace)
