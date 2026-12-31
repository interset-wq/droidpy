"""Android AAR build pipeline backed by the self-hosted droidpy runtime."""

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

from . import GRADLE_VERSION, __version__
from .config import (
    AndroidConfig,
    ProjectConfig,
    ServiceConfig,
    SUPPORTED_ABIS,
    SUPPORTED_PYTHON_VERSIONS,
)
from .runtime_artifact import (
    RUNTIME_ARTIFACT_ID,
    RUNTIME_BRIDGE_CLASS,
    RUNTIME_NAMESPACE,
    RuntimeArtifactError,
    core_asset_path,
    core_id_for,
    render_runtime_host_java,
    rewrite_deterministic_aar,
    runtime_aar_name,
    runtime_classifier,
    stamp_feature_aar,
    validate_runtime_for,
)
from .supply_chain import write_supply_chain
from .templates import (
    render_bridge_java,
    render_consumer_rules,
    render_cmake_lists,
    render_gradle_properties,
    render_local_properties,
    render_manifest,
    render_module_build_gradle,
    render_root_build_gradle,
    render_settings_gradle,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates" / "gradle-wrapper"
RUNTIME_ANDROID_DIR = Path(__file__).resolve().parent / "runtime" / "android"
WORKSPACE_RELATIVE = Path(".droidpy") / "android"
MODULE_NAME = "droidpy-core"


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


def _wheel_cache() -> Path:
    return Path(
        os.environ.get(
            "DROIDPY_WHEEL_CACHE",
            str(Path.home() / ".cache" / "droidpy" / "wheel-build"),
        )
    ).expanduser()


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
    if os.environ.get("DROIDPY_BUILD_PYTHON"):
        candidates.append(os.environ["DROIDPY_BUILD_PYTHON"])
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
    """Find a build-machine Python matching the target major.minor with pip."""
    target = config.android.python_version
    seen: set[str] = set()
    for candidate in _candidate_build_pythons(config):
        if candidate in seen or not os.path.exists(candidate):
            continue
        seen.add(candidate)
        if _probe_python(candidate, target) is not None:
            return candidate
    raise BuildError(
        f"A build Python {target}.x with pip is required for dependency resolution. "
        f"Set [android] build_python to such an interpreter, or set DROIDPY_BUILD_PYTHON. "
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


def _copy_runtime_java(module_dir: Path) -> None:
    source_root = RUNTIME_ANDROID_DIR / "java"
    destination_root = module_dir / "src" / "main" / "java"
    for source in sorted(source_root.rglob("*.java")):
        relative = source.relative_to(source_root)
        destination = destination_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def _copy_runtime_c(module_dir: Path) -> None:
    source_root = RUNTIME_ANDROID_DIR / "c"
    destination_root = module_dir / "src" / "main" / "c"
    destination_root.mkdir(parents=True, exist_ok=True)
    for source in sorted(source_root.glob("*")):
        if source.is_file():
            shutil.copy2(source, destination_root / source.name)


def _ndk_version() -> str | None:
    from .wheel import find_ndk

    try:
        return find_ndk().name
    except BuildError:
        return None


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


def _uses_kotlin_bindings(config: ProjectConfig) -> bool:
    return bool(config.bind.exports and config.bind.language in ("kotlin", "both"))


def _kotlin_namespace(config: ProjectConfig) -> str:
    namespace = config.android.namespace
    return namespace + ".kt" if config.bind.language == "both" else namespace


def _create_workspace(config: ProjectConfig, android_sdk: Path) -> tuple[Path, Path]:
    workspace = config.root / WORKSPACE_RELATIVE
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    _copy_wrapper(workspace)
    module_dir = workspace / MODULE_NAME
    (module_dir / "src" / "main").mkdir(parents=True)
    (workspace / "settings.gradle").write_text(render_settings_gradle(), encoding="utf-8")
    (workspace / "build.gradle").write_text(
        render_root_build_gradle(kotlin=_uses_kotlin_bindings(config)), encoding="utf-8"
    )
    (workspace / "gradle.properties").write_text(render_gradle_properties(), encoding="utf-8")
    (workspace / "local.properties").write_text(
        render_local_properties(str(android_sdk)), encoding="utf-8"
    )
    return workspace, module_dir


def _write_java(module_dir: Path, package: str, filename: str, source: str) -> None:
    directory = module_dir / "src" / "main" / "java" / Path(*package.split("."))
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_text(source, encoding="utf-8")


def _runtime_bridge_stub(python_version: str) -> str:
    return f"""\
package {RUNTIME_NAMESPACE};

import io.github.intersetwq.droidpy.runtime.DroidpyBridge;

/** Generated by droidpy. Do not edit. */
public final class {RUNTIME_BRIDGE_CLASS} {{
    private {RUNTIME_BRIDGE_CLASS}() {{}}

    public static boolean isStarted() {{
        return DroidpyBridge.isStarted();
    }}

    public static String version() {{
        return "{__version__}";
    }}
}}
"""


def _prepare_workspace(
    config: ProjectConfig,
    android_sdk: Path,
    *,
    mode: str,
    shared_runtime: dict | None = None,
    prefix_map: dict[str, str] | None = None,
    report: dict | None = None,
    cache_dir: Path | None = None,
    workspace_root: Path | None = None,
) -> tuple[Path, dict]:
    if workspace_root is None:
        workspace, module_dir = _create_workspace(config, android_sdk)
    else:
        workspace = workspace_root
        if workspace.exists():
            shutil.rmtree(workspace)
        workspace.mkdir(parents=True)
        _copy_wrapper(workspace)
        module_dir = workspace / MODULE_NAME
        (module_dir / "src" / "main").mkdir(parents=True)
        (workspace / "settings.gradle").write_text(render_settings_gradle(), encoding="utf-8")
        (workspace / "build.gradle").write_text(
            render_root_build_gradle(kotlin=_uses_kotlin_bindings(config)), encoding="utf-8"
        )
        (workspace / "gradle.properties").write_text(render_gradle_properties(), encoding="utf-8")
        (workspace / "local.properties").write_text(
            render_local_properties(str(android_sdk)), encoding="utf-8"
        )

    namespace = config.android.namespace
    java_package_dir = module_dir / "src" / "main" / "java" / Path(*namespace.split("."))
    java_package_dir.mkdir(parents=True, exist_ok=True)
    kotlin_namespace = _kotlin_namespace(config)
    kotlin_package_dir = module_dir / "src" / "main" / "kotlin" / Path(*kotlin_namespace.split("."))
    if _uses_kotlin_bindings(config):
        kotlin_package_dir.mkdir(parents=True, exist_ok=True)
    include_runtime = mode in ("full", "runtime")
    ndk_version = _ndk_version() if include_runtime else None
    (module_dir / "build.gradle").write_text(
        render_module_build_gradle(
            config,
            prefix_map,
            include_runtime=include_runtime,
            shared_runtime=shared_runtime,
            ndk_version=ndk_version,
            kotlin=_uses_kotlin_bindings(config),
        ),
        encoding="utf-8",
    )
    (module_dir / "src" / "main" / "AndroidManifest.xml").write_text(
        render_manifest(config, include_runtime=include_runtime), encoding="utf-8"
    )
    (module_dir / "consumer-rules.pro").write_text(
        render_consumer_rules(namespace), encoding="utf-8"
    )

    payloads: list[dict] = []
    licenses: list[dict] = []
    native_modules: list[str] = []
    native_libraries: list[dict] = []
    feature_asset = ""

    if mode == "runtime":
        assert prefix_map is not None and cache_dir is not None
        _copy_runtime_java(module_dir)
        _copy_runtime_c(module_dir)
        host_dir = module_dir / "src" / "main" / "java" / Path(*RUNTIME_NAMESPACE.split("."))
        (host_dir / "DroidpyRuntimeHost.java").write_text(
            render_runtime_host_java(config.android.python_version), encoding="utf-8"
        )
        (module_dir / "CMakeLists.txt").write_text(
            render_cmake_lists(prefix_map, config.android.python_version), encoding="utf-8"
        )
        _write_java(
            module_dir,
            RUNTIME_NAMESPACE,
            f"{RUNTIME_BRIDGE_CLASS}.java",
            _runtime_bridge_stub(config.android.python_version),
        )
        from .payload import prepare_runtime_payload

        abi = config.android.abis[0]
        info = prepare_runtime_payload(
            config,
            abi=abi,
            python_version=config.android.python_version,
            prefix=Path(prefix_map[abi]),
            report=None,
            assets_dir=module_dir / "src" / "main" / "assets",
            jni_dir=module_dir / "src" / "main" / "jniLibs" / abi,
            cache_dir=cache_dir,
            include_app=False,
            shared_feature=False,
            existing_manifests=[],
        )
        payloads.append(info.manifest_entry())
        license_rows = list(info.licenses)
        native_modules = list(info.native_modules)
        native_libraries = list(info.native_libraries)
    else:
        _write_java(
            module_dir,
            namespace,
            f"{config.android.java_class}.java",
            render_bridge_java(config, shared_runtime=shared_runtime),
        )
        if config.bind.exports:
            from .bindings import generate_bindings

            for filename, source in generate_bindings(
                config, shared_runtime=shared_runtime
            ).items():
                target_dir = kotlin_package_dir if filename.endswith(".kt") else java_package_dir
                (target_dir / filename).write_text(source, encoding="utf-8")
        if config.android.extras.enabled:
            from .extras import render_extras

            for filename, source in render_extras(config).items():
                (java_package_dir / filename).write_text(source, encoding="utf-8")

        if mode == "full":
            assert prefix_map is not None and cache_dir is not None
            _copy_runtime_java(module_dir)
            _copy_runtime_c(module_dir)
            (module_dir / "CMakeLists.txt").write_text(
                render_cmake_lists(prefix_map, config.android.python_version), encoding="utf-8"
            )
        from .payload import prepare_runtime_payload

        if mode == "feature":
            assert shared_runtime is not None and cache_dir is not None
            for abi in config.android.abis:
                info = prepare_runtime_payload(
                    config,
                    abi=abi,
                    python_version=config.android.python_version,
                    prefix=Path(prefix_map[abi]) if prefix_map else Path("."),
                    report=report,
                    assets_dir=module_dir / "src" / "main" / "assets",
                    jni_dir=module_dir / "src" / "main" / "jniLibs" / abi,
                    cache_dir=cache_dir,
                    include_app=True,
                    shared_feature=True,
                )
                native_modules.extend(info.native_modules)
                native_libraries.extend(info.native_libraries)
                licenses = info.licenses
            feature_asset = core_asset_path(core_id_for(config))
        else:
            assert prefix_map is not None and cache_dir is not None
            existing: list[dict] = []
            for abi in config.android.abis:
                info = prepare_runtime_payload(
                    config,
                    abi=abi,
                    python_version=config.android.python_version,
                    prefix=Path(prefix_map[abi]),
                    report=report,
                    assets_dir=module_dir / "src" / "main" / "assets",
                    jni_dir=module_dir / "src" / "main" / "jniLibs" / abi,
                    cache_dir=cache_dir,
                    include_app=True,
                    shared_feature=False,
                    existing_manifests=list(existing),
                )
                existing.append(info.manifest_entry())
                payloads.append(info.manifest_entry())
                native_modules.extend(info.native_modules)
                native_libraries.extend(info.native_libraries)
                licenses.extend(info.licenses)
            # Deduplicate license rows across ABIs.
            seen: set[tuple] = set()
            deduped: list[dict] = []
            for row in licenses:
                key = (row.get("name"), row.get("version"), row.get("license"))
                if key in seen:
                    continue
                seen.add(key)
                deduped.append(row)
            licenses = deduped

    deduped_libraries: list[dict] = []
    seen_libraries: set[tuple] = set()
    for row in native_libraries:
        key = (row.get("name"), row.get("file"))
        if key in seen_libraries:
            continue
        seen_libraries.add(key)
        deduped_libraries.append(row)
    return workspace, {
        "payloads": payloads,
        "licenses": licenses,
        "native_modules": sorted(set(native_modules)),
        "native_libraries": sorted(
            deduped_libraries, key=lambda row: (row.get("name", ""), row.get("file", ""))
        ),
        "feature_asset": feature_asset,
    }


def _ensure_prefixes(config: ProjectConfig) -> tuple[dict[str, str], Path, dict[str, str]]:
    from .wheel import ensure_python_prefix

    cache = _wheel_cache()
    prefixes: dict[str, str] = {}
    details: dict[str, str] = {}
    for abi in config.android.abis:
        prefix = ensure_python_prefix(cache, config.android.python_version, abi)
        prefixes[abi] = str(prefix)
        details[abi] = str(prefix)
    return prefixes, cache / "wheels", details


def build_runtime_artifact(
    python_version: str,
    abi: str,
    *,
    output_dir: str | Path | None = None,
    verbose: bool = False,
) -> tuple[Path, Path, dict]:
    """Build the shared droidpy runtime AAR."""
    if python_version not in SUPPORTED_PYTHON_VERSIONS:
        raise RuntimeArtifactError(
            f"unsupported Python {python_version}; supported: "
            + ", ".join(SUPPORTED_PYTHON_VERSIONS)
        )
    if abi not in SUPPORTED_ABIS:
        raise RuntimeArtifactError(
            f"unsupported ABI {abi}; supported: " + ", ".join(SUPPORTED_ABIS)
        )
    android_sdk = find_android_sdk()
    if android_sdk is None:
        raise RuntimeArtifactError(
            "Android SDK not found. Set ANDROID_HOME (or ANDROID_SDK_ROOT) to an SDK "
            "installation containing a platforms/ directory."
        )
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="droidpy-runtime-"))
    config = ProjectConfig(
        root=root,
        name=RUNTIME_ARTIFACT_ID,
        version=__version__,
        module="droidpy_runtime",
        description="Shared droidpy CPython runtime for feature cores",
        requirements=(),
        requirements_file=None,
        wheelhouse=None,
        service=ServiceConfig(start="start", stop="stop", version="version"),
        android=AndroidConfig(
            namespace=RUNTIME_NAMESPACE,
            java_class=RUNTIME_BRIDGE_CLASS,
            abis=(abi,),
            min_sdk=24,
            compile_sdk=36,
            python_version=python_version,
            runtime="droidpy",
        ),
    )
    prefix_map, cache_dir, _ = _ensure_prefixes(config)
    workspace, info = _prepare_workspace(
        config,
        android_sdk,
        mode="runtime",
        prefix_map=prefix_map,
        cache_dir=cache_dir,
        workspace_root=root / WORKSPACE_RELATIVE,
    )
    _run_gradle(workspace, android_sdk, [], verbose)
    built = workspace / MODULE_NAME / "build" / "outputs" / "aar" / f"{MODULE_NAME}-release.aar"
    if not built.is_file():
        raise RuntimeArtifactError(f"Gradle finished but the runtime AAR was not found: {built}")
    destination_dir = Path(output_dir).expanduser().resolve() if output_dir else root / "dist"
    destination_dir.mkdir(parents=True, exist_ok=True)
    aar = destination_dir / runtime_aar_name(python_version, abi)
    shutil.copy2(built, aar)
    classifier = runtime_classifier(python_version, abi)
    embedded = {
        "kind": "runtime",
        "artifact_id": RUNTIME_ARTIFACT_ID,
        "runtime_version": __version__,
        "runtime_engine": "droidpy",
        "python_version": python_version,
        "abi": abi,
        "classifier": classifier,
        "min_sdk": 24,
    }
    from .runtime_artifact import _write_embedded_json

    _write_embedded_json(aar, "META-INF/droidpy/runtime.json", embedded)
    inspection = inspect_aar(aar, expected_class=config.class_file)
    if not inspection["bridge_class_found"]:
        raise RuntimeArtifactError(
            f"runtime host class {config.class_file} was not found in the AAR"
        )
    metadata = {
        "kind": "runtime",
        "name": RUNTIME_ARTIFACT_ID,
        "artifact_id": RUNTIME_ARTIFACT_ID,
        "version": __version__,
        "runtime_version": __version__,
        "runtime_engine": "droidpy",
        "description": "Shared droidpy CPython runtime for feature cores",
        "platform": "android",
        "artifact": aar.name,
        "classifier": classifier,
        "abi": abi,
        "sha256": inspection["sha256"],
        "size_bytes": inspection["size_bytes"],
        "abis": inspection["abis"],
        "python_version": python_version,
        "build_python": sys.executable,
        "min_sdk": 24,
        "namespace": RUNTIME_NAMESPACE,
        "java_class": RUNTIME_BRIDGE_CLASS,
        "host_class": f"{RUNTIME_NAMESPACE}.DroidpyRuntimeHost",
        "bridge_class": config.class_file,
        "bridge_class_found": inspection["bridge_class_found"],
        "gradle_version": GRADLE_VERSION,
        "droidpy_version": __version__,
        "requirements": [],
        "extras": [],
        "payloads": info["payloads"],
        "native_modules": info["native_modules"],
        "native_libraries": info.get("native_libraries", []),
        "licenses": info["licenses"],
    }
    metadata_path = aar.with_suffix(".json")
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    write_supply_chain(metadata, metadata_path)
    return aar, metadata_path, metadata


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
                "droidpy-runtime-<version>-<classifier>.aar in the project's dist/ directory)"
            )
        if len(config.android.abis) != 1:
            raise BuildError(
                "shared runtime builds require exactly one ABI; pass --abis arm64-v8a or x86_64"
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
    from .preflight import resolve_for_build

    report = resolve_for_build(config)
    if split_info is not None:
        prefix_map = None
        cache_dir = _wheel_cache() / "wheels"
    else:
        prefix_map, cache_dir, _ = _ensure_prefixes(config)
    workspace, info = _prepare_workspace(
        config,
        android_sdk,
        mode="feature" if split_info is not None else "full",
        shared_runtime=split_info,
        prefix_map=prefix_map,
        report=report,
        cache_dir=cache_dir,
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
        try:
            stamp_feature_aar(
                built_aar,
                destination,
                core_id=split_info["core_id"],
                abi=config.android.abis[0],
                python_version=config.android.python_version,
                runtime_version=split_info["runtime_version"],
                embedded_metadata={
                    "native_modules": info["native_modules"],
                    "native_libraries": info.get("native_libraries", []),
                },
            )
        except RuntimeArtifactError as exc:
            raise BuildError(str(exc)) from exc
    else:
        rewrite_deterministic_aar(built_aar, destination)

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
            split_info["runtime_version"]
            if split_info is not None
            else __version__
        ),
        "runtime_engine": "droidpy",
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
        "payloads": info["payloads"],
        "native_modules": info["native_modules"],
        "native_libraries": info.get("native_libraries", []),
        "licenses": info["licenses"],
        "gradle_version": GRADLE_VERSION,
        "droidpy_version": __version__,
    }
    if split_info is not None:
        metadata["feature_asset"] = info["feature_asset"]
    metadata_path = destination_dir / f"{config.name}-{config.version}-android.json"
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    write_supply_chain(metadata, metadata_path)
    return BuildResult(aar=destination, metadata_path=metadata_path, metadata=metadata, workspace=workspace)
