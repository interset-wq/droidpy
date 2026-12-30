"""Run the dependency preflight worker and render its report."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .android import BuildError, detect_build_python
from .config import ProjectConfig

WORKER_PATH = Path(__file__).resolve().with_name("_preflight_worker.py")
WORKER_TIMEOUT_SECONDS = 240


def _base_report(config: ProjectConfig) -> dict:
    return {
        "ok": True,
        "target": {
            "python_version": config.android.python_version,
            "min_sdk": config.android.min_sdk,
            "abis": list(config.android.abis),
        },
        "packages": [],
        "problems": [],
        "warnings": [],
    }


def run_preflight(config: ProjectConfig) -> dict:
    """Resolve requirements for the Android target and report wheel availability.

    Infrastructure failures (no build Python, worker crash, offline) produce a
    report with ``skipped: True`` and ``ok: True`` so they never block a build;
    real dependency problems produce ``ok: False``.
    """
    base = _base_report(config)
    has_requirements = bool(config.requirements or config.requirements_file)
    if not has_requirements:
        return {**base, "empty": True}

    build_python = detect_build_python(config)
    requirements_file = None
    if config.requirements_file:
        requirements_file = str((config.root / config.requirements_file).resolve())
    request = {
        "requirements": list(config.index_requirements),
        "requirements_file": requirements_file,
        "local_wheels": [
            {"path": str(wheel), "filename": wheel.name} for wheel in config.local_wheels
        ],
        "wheelhouse": str(config.wheelhouse_dir) if config.wheelhouse_dir else None,
        "index_urls": list(config.index_urls),
        "python_version": config.android.python_version,
        "min_sdk": config.android.min_sdk,
        "abis": list(config.android.abis),
        "cache_dir": str(config.root / ".pymobile" / "cache" / "preflight"),
    }
    try:
        process = subprocess.run(
            [build_python, str(WORKER_PATH)],
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=WORKER_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {
            **base,
            "skipped": True,
            "reason": f"preflight worker could not run: {error}",
        }

    report = None
    try:
        report = json.loads(process.stdout or "")
    except ValueError:
        report = None
    if not isinstance(report, dict) or "fatal" in report or process.returncode not in (0, 1):
        reason = ""
        if isinstance(report, dict):
            reason = str(report.get("fatal") or "")
        if not reason:
            detail = (process.stderr or process.stdout or "").strip().splitlines()
            reason = detail[-1] if detail else f"worker exited with code {process.returncode}"
        return {**base, "skipped": True, "reason": f"preflight skipped: {reason}"}
    return report


def _target_label(report: dict) -> str:
    target = report.get("target") or {}
    return (
        f"Python {target.get('python_version', '?')}, "
        f"minSdk {target.get('min_sdk', '?')}, "
        f"ABIs {', '.join(target.get('abis') or [])}"
    )


def format_report(report: dict) -> str:
    """Render a preflight report for terminal output."""
    if report.get("skipped"):
        return f"Dependency preflight skipped: {report.get('reason', 'unknown reason')}"
    lines: list[str] = []
    target_line = f"Dependency preflight ({_target_label(report)})"
    if report.get("empty"):
        return f"{target_line}: no third-party requirements"
    lines.append(target_line)

    packages = report.get("packages") or []
    if packages:
        name_width = max(len(item["name"]) for item in packages)
        version_width = max(len(str(item["version"])) for item in packages)
        for item in packages:
            extras = item.get("extras") or []
            extras_label = f"[{','.join(extras)}]" if extras else ""
            source = item["source"]
            if source == "index" and item.get("index_url"):
                source = f"index {item['index_url']}"
            lines.append(
                f"  ok      {item['name']:<{name_width}}  "
                f"{str(item['version']):<{version_width}}  "
                f"{item['kind']:<6}  {source}{extras_label}"
            )

    problems = report.get("problems") or []
    if problems:
        lines.append("")
        lines.append(f"Problems ({len(problems)}):")
        for problem in problems:
            required_by = problem.get("required_by") or []
            origin = " -> ".join(required_by) if required_by else "direct requirement"
            lines.append(f"  - {problem['name']} (required by: {origin})")
            lines.append(f"      {problem.get('detail', '')}")
            if problem.get("suggestion"):
                lines.append(f"      hint: {problem['suggestion']}")

    warnings = report.get("warnings") or []
    if warnings:
        lines.append("")
        lines.append("Warnings:")
        for warning in warnings:
            lines.append(f"  - {warning}")

    if not problems:
        lines.append("")
        lines.append("Preflight result: all requirements look installable for this target.")
    else:
        lines.append("")
        lines.append("Preflight result: problems found; the Gradle build would fail.")
    return "\n".join(lines)


def resolve_for_build(config: ProjectConfig) -> dict:
    """Resolve requirements for packaging; raise BuildError when incomplete."""
    report = run_preflight(config)
    if report.get("skipped"):
        raise BuildError(f"dependency resolution failed: {report.get('reason', 'unknown reason')}")
    if not report.get("ok", True):
        lines = ["dependency resolution found problems:"]
        for problem in report.get("problems") or []:
            origin = " -> ".join(problem.get("required_by") or []) or "direct requirement"
            detail = problem.get("detail", "")
            hint = problem.get("suggestion")
            lines.append(f"  - {problem.get('name')} (required by: {origin}): {detail}")
            if hint:
                lines.append(f"      hint: {hint}")
        raise BuildError("\n".join(lines))
    return report
