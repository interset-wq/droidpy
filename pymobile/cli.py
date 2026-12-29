"""Command line interface for pymobile."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from . import (
    ANDROID_GRADLE_PLUGIN_VERSION,
    CHAUQOPY_VERSION,
    GRADLE_VERSION,
    __version__,
)
from .android import (
    BuildError,
    TEMPLATES_DIR,
    build_android,
    detect_build_python,
    find_android_sdk,
    inspect_aar,
)
from .config import ConfigError, load_config, parse_abis
from .preflight import format_report, run_preflight


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


def _usage_snippet(config, aar: Path) -> str:
    android = config.android
    service = config.service
    package = android.namespace
    java_class = android.java_class
    call_args = "context, dataDir, token"
    lines = [
        f'implementation files("{aar.name}")',
    ]
    snippet = "\n".join(lines)
    stop_line = f"{java_class}.stop();" if service.stop else ""
    version_line = f"{java_class}.version();" if service.version else ""
    extra = "\n".join(line for line in (stop_line, version_line) if line)
    return f"""\
Add the AAR to your Android app module:

    {snippet}

Also make sure the app module keeps the ABI you need, for example:

    android {{ defaultConfig {{ ndk {{ abiFilters '{android.abis[0]}' }} }} }}

Then call the generated {package}.{java_class} bridge (Kotlin shown):

    val port = {java_class}.start({call_args})
    // Talk to http://127.0.0.1:$port with "Authorization: Bearer $token"

{extra}
"""


_NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


def _cmd_bind(args: argparse.Namespace) -> int:
    config = load_config(args.project)
    if args.abis:
        config = config.with_abis(parse_abis(args.abis))
    if args.namespace:
        if not _NAMESPACE_RE.match(args.namespace):
            raise ConfigError(
                "--namespace must be a lower-case Java package with at least two segments"
            )
        config = replace(config, android=replace(config.android, namespace=args.namespace))
    if not args.skip_preflight and (config.requirements or config.requirements_file):
        try:
            report = run_preflight(config)
        except BuildError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(format_report(report))
        print()
        if not report.get("skipped") and not report.get("ok", True):
            print(
                "error: dependency preflight found problems; fix the requirements or "
                "re-run with --skip-preflight to let Gradle try anyway.",
                file=sys.stderr,
            )
            return 1
    try:
        result = build_android(
            config,
            output_dir=args.output,
            gradle_extra_args=args.gradle_arg or [],
            verbose=args.verbose,
        )
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    metadata = result.metadata
    print()
    print(f"Built {config.name} {config.version} for Android")
    print(f"  AAR       : {result.aar}")
    print(f"  Metadata  : {result.metadata_path}")
    print(f"  Size      : {_format_size(metadata['size_bytes'])}")
    print(f"  ABIs      : {', '.join(metadata['abis']) or '(none detected)'}")
    print(f"  Python    : {metadata['python_version']} (build: {metadata['build_python']})")
    print(f"  Bridge    : {config.android.namespace}.{config.android.java_class}")
    if not metadata["bridge_class_found"]:
        print("  warning   : generated bridge class was not found in classes.jar", file=sys.stderr)
    print()
    print(_usage_snippet(config, result.aar))
    return 0


def _cmd_preflight(args: argparse.Namespace) -> int:
    config = load_config(args.project)
    if args.abis:
        config = config.with_abis(parse_abis(args.abis))
    report = run_preflight(config)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_report(report))
    if report.get("skipped"):
        return 0
    return 0 if report.get("ok", True) else 1


def _cmd_inspect(args: argparse.Namespace) -> int:
    expected_class = None
    metadata_path = Path(args.aar).with_suffix(".json")
    if metadata_path.is_file():
        try:
            expected_class = json.loads(metadata_path.read_text(encoding="utf-8")).get("bridge_class")
        except (OSError, ValueError):
            expected_class = None
    try:
        summary = inspect_aar(args.aar, expected_class=expected_class)
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def _check(label: str, detail: str, ok: bool) -> bool:
    mark = "ok" if ok else "FAIL"
    print(f"[{mark:4}] {label:<22} {detail}")
    return ok


def _cmd_doctor(_args: argparse.Namespace) -> int:
    ok = True
    print(f"pymobile {__version__}")
    print(f"  Chaquopy {CHAUQOPY_VERSION}, AGP {ANDROID_GRADLE_PLUGIN_VERSION}, Gradle {GRADLE_VERSION}")
    print()

    python_ok = sys.version_info >= (3, 11)
    ok &= _check("host Python", f"{sys.executable} ({sys.version.split()[0]})", python_ok)

    sdk = find_android_sdk()
    if sdk is None:
        ok &= _check("Android SDK", "not found (set ANDROID_HOME)", False)
    else:
        platforms = sorted(p.name for p in (sdk / "platforms").glob("android-*"))
        ok &= _check("Android SDK", f"{sdk} (platforms: {', '.join(platforms) or 'none'})", bool(platforms))

    adb = shutil.which("adb")
    if adb is None and sdk is not None:
        candidate = sdk / "platform-tools" / "adb"
        adb = str(candidate) if candidate.is_file() else None
    if adb:
        devices = ""
        try:
            result = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=15)
            lines = [line.strip() for line in result.stdout.splitlines()[1:] if line.strip()]
            devices = "; ".join(lines) or "no devices"
        except (OSError, subprocess.SubprocessError) as exc:
            devices = f"error: {exc}"
        _check("adb", f"{adb} ({devices})", True)
    else:
        _check("adb", "not found (optional for building)", False)

    java = shutil.which("java")
    if java:
        detail = java
        try:
            result = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=15)
            first = (result.stderr or result.stdout).splitlines()
            if first:
                detail = f"{java} ({first[0].strip()})"
        except (OSError, subprocess.SubprocessError):
            pass
        ok &= _check("Java", detail, True)
    else:
        ok &= _check("Java", "not found (JDK 17+ required)", False)

    wrapper_ok = (TEMPLATES_DIR / "gradlew").is_file() and (
        TEMPLATES_DIR / "gradle" / "wrapper" / "gradle-wrapper.jar"
    ).is_file()
    ok &= _check("Gradle wrapper", str(TEMPLATES_DIR), wrapper_ok)

    try:
        config = load_config(Path.cwd())
    except ConfigError:
        print("[----] project               no pymobile.toml in the current directory")
    else:
        ok &= _check(
            "project",
            f"{config.name} {config.version} -> {config.module} "
            f"(Python {config.android.python_version}, ABIs {', '.join(config.android.abis)})",
            True,
        )
        try:
            build_python = detect_build_python(config)
            ok &= _check(
                "build Python",
                f"{build_python} (has pip, matches {config.android.python_version})",
                True,
            )
        except BuildError as exc:
            ok &= _check("build Python", str(exc), False)

    print()
    print("Doctor result: " + ("ready" if ok else "some checks failed"))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pymobile",
        description="Embed a pure-Python service core into an Android AAR with one command.",
    )
    parser.add_argument("--version", action="version", version=f"pymobile {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    bind = subparsers.add_parser("bind", help="build an Android AAR from pymobile.toml")
    bind.add_argument("--project", "-p", default=".", help="project directory (default: current)")
    bind.add_argument(
        "--abis",
        help="comma-separated ABI override, e.g. arm64-v8a or arm64-v8a,x86_64",
    )
    bind.add_argument("--namespace", help="override the generated Java package")
    bind.add_argument("--output", "-o", help="output directory (default: <project>/dist)")
    bind.add_argument(
        "--gradle-arg",
        action="append",
        help="extra argument passed through to Gradle (repeatable)",
    )
    bind.add_argument("--verbose", "-v", action="store_true", help="stream the full Gradle log")
    bind.add_argument(
        "--skip-preflight",
        action="store_true",
        help="skip the dependency preflight check and go straight to Gradle",
    )
    bind.set_defaults(func=_cmd_bind)

    preflight = subparsers.add_parser(
        "preflight", help="check whether requirements have installable Android wheels"
    )
    preflight.add_argument("--project", "-p", default=".", help="project directory (default: current)")
    preflight.add_argument("--abis", help="comma-separated ABI override")
    preflight.add_argument("--json", action="store_true", help="print the raw JSON report")
    preflight.set_defaults(func=_cmd_preflight)

    inspect = subparsers.add_parser("inspect", help="print a summary of a built AAR")
    inspect.add_argument("aar")
    inspect.set_defaults(func=_cmd_inspect)

    doctor = subparsers.add_parser("doctor", help="check the local build environment")
    doctor.set_defaults(func=_cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
