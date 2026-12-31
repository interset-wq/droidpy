"""Static integration checks for Android apps that embed droidpy AARs."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .android import BuildError, inspect_aar
from .config import SUPPORTED_ABIS

_GRADLE_NAMES = ("build.gradle.kts", "build.gradle")
_AAR_REF_RE = re.compile(r"""["']([^"'\n]+\.aar)["']""")
_ABI_FILTER_RE = re.compile(
    r"""abiFilters(?:\s*\+?=|\s)\s*(?:\("([^)]*)"\)|\[([^\]]*)\]|([^\n]+))"""
)
_QUOTED_RE = re.compile(r"""["']([^"']+)["']""")
_MIN_SDK_RE = re.compile(r"""\bminSdk(?:Version)?\s*(?:=\s*)?(\d+)""")
_DYNAMIC_ABI_RE = re.compile(r"""providers\.gradleProperty\(\s*["']abi["']\s*\)""")
_LEGACY_RE = re.compile(r"""useLegacyPackaging\s*(?:=\s*true\b|\btrue\b)""")


def _find_app_module(app_dir: Path) -> tuple[Path | None, Path | None]:
    for module_dir in (app_dir / "app", app_dir):
        for name in _GRADLE_NAMES:
            candidate = module_dir / name
            if candidate.is_file():
                return module_dir, candidate
    return None, None


def _referenced_aars(module_dir: Path, build_text: str) -> list[Path]:
    found: list[Path] = []
    for match in _AAR_REF_RE.finditer(build_text):
        raw = match.group(1).strip()
        if raw.startswith(("${", "$")):
            continue
        path = Path(raw)
        if not path.is_absolute():
            path = module_dir / path
        path = path.resolve()
        if path not in found:
            found.append(path)
    libs_dir = module_dir / "libs"
    if libs_dir.is_dir():
        for candidate in sorted(libs_dir.glob("*.aar")):
            resolved = candidate.resolve()
            if resolved not in found:
                found.append(resolved)
    return found


def _static_abi_filters(build_text: str) -> list[str]:
    abis: list[str] = []
    for match in _ABI_FILTER_RE.finditer(build_text):
        chunk = next((group for group in match.groups() if group), "")
        for value in _QUOTED_RE.findall(chunk):
            if value in SUPPORTED_ABIS and value not in abis:
                abis.append(value)
    return abis


def _sidecar_metadata(aar: Path) -> dict:
    sidecar = aar.with_suffix(".json")
    if not sidecar.is_file():
        return {}
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def inspect_app(app_dir: str | Path, *, abi: str | None = None) -> dict:
    """Check an Android app's droidpy AAR wiring and return a JSON-ready report."""
    root = Path(app_dir).expanduser().resolve()
    module_dir, build_file = _find_app_module(root)
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    check(
        "gradle module",
        build_file is not None,
        str(build_file) if build_file else f"no app/build.gradle(.kts) under {root}",
    )
    build_text = build_file.read_text(encoding="utf-8") if build_file else ""

    wrapper = root / "gradlew"
    check(
        "gradle wrapper",
        wrapper.is_file(),
        str(wrapper) if wrapper.is_file() else "gradlew not found",
    )

    legacy = bool(_LEGACY_RE.search(build_text))
    check(
        "useLegacyPackaging",
        legacy,
        "packaging.jniLibs.useLegacyPackaging = true"
        if legacy
        else "set packaging { jniLibs { useLegacyPackaging = true } }",
    )

    min_sdk_match = _MIN_SDK_RE.search(build_text)
    if min_sdk_match:
        min_sdk = int(min_sdk_match.group(1))
        check("minSdk", min_sdk >= 24, f"minSdk={min_sdk} (requires >= 24)")
    else:
        check("minSdk", True, "not specified in app build file")

    static_abis = _static_abi_filters(build_text)
    dynamic_abis = bool(_DYNAMIC_ABI_RE.search(build_text))
    aars = _referenced_aars(module_dir, build_text) if module_dir else []
    existing_aars = [path for path in aars if path.is_file()]
    check(
        "AAR reference",
        bool(aars),
        ", ".join(str(path) for path in aars)
        if aars
        else "no .aar references or app/libs/*.aar found",
    )
    missing = [str(path) for path in aars if not path.is_file()]
    if missing:
        check("AAR files present", False, "missing: " + ", ".join(missing))

    aar_reports: list[dict] = []
    self_contained: list[Path] = []
    all_abis: list[str] = []
    for path in existing_aars:
        metadata = _sidecar_metadata(path)
        expected_class = metadata.get("bridge_class")
        try:
            summary = inspect_aar(path, expected_class=expected_class)
        except (BuildError, OSError, ValueError) as error:
            check(f"AAR {path.name}", False, str(error))
            continue
        has_runtime = any(
            "libdroidpy_bridge.so" in libs
            for libs in summary.get("native_libs", {}).values()
        )
        if has_runtime:
            self_contained.append(path)
        abis = list(summary.get("abis", []))
        all_abis.extend(abi for abi in abis if abi not in all_abis)
        aar_reports.append(
            {
                "path": str(path),
                "abis": abis,
                "size_bytes": summary.get("size_bytes", 0),
                "self_contained": has_runtime,
                "bridge_class_found": summary.get("bridge_class_found", False)
                if expected_class
                else None,
            }
        )
        if expected_class:
            check(
                f"AAR bridge {path.name}",
                bool(summary.get("bridge_class_found")),
                f"{expected_class} in classes.jar"
                if summary.get("bridge_class_found")
                else f"{expected_class} missing from classes.jar",
            )
        if not abis:
            check(f"AAR ABIs {path.name}", False, "no jni/<abi> native libraries found")
        else:
            check(f"AAR ABIs {path.name}", True, ", ".join(abis))

    if existing_aars:
        check(
            "single self-contained runtime",
            len(self_contained) <= 1,
            f"{len(self_contained)} AAR(s) embed the droidpy runtime",
        )

    if abi:
        if abi not in SUPPORTED_ABIS:
            check("ABI selection", False, f"unsupported ABI {abi!r}")
        else:
            static_conflict = bool(static_abis) and abi not in static_abis
            check(
                "ABI selection",
                bool(all_abis) and abi in all_abis and not static_conflict,
                f"app wants {abi}; AAR ABIs: {', '.join(all_abis) or 'none'}"
                + (
                    f"; static app filters: {', '.join(static_abis)}"
                    if static_conflict
                    else ""
                ),
            )
    elif static_abis:
        missing_abis = [item for item in static_abis if item not in all_abis]
        check(
            "ABI selection",
            bool(all_abis) and not missing_abis,
            f"app filters {', '.join(static_abis)}; AAR ABIs: "
            f"{', '.join(all_abis) or 'none'}",
        )
    elif dynamic_abis:
        check(
            "ABI selection",
            bool(all_abis),
            f"dynamic -Pabi filter; AAR ABIs: {', '.join(all_abis) or 'none'} "
            "(pass --abi to verify one)",
        )
    elif existing_aars:
        check(
            "ABI selection",
            bool(all_abis),
            "no static abiFilters found; AAR ABIs: " + (", ".join(all_abis) or "none"),
        )

    return {
        "app": str(root),
        "module": str(module_dir) if module_dir else None,
        "build_file": str(build_file) if build_file else None,
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
        "aars": aar_reports,
        "abi": abi,
        "static_abis": static_abis,
        "dynamic_abi": dynamic_abis,
    }
