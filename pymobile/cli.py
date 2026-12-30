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
from .bindings import BindingError, generate_bindings
from .config import ConfigError, load_config, parse_abis
from .preflight import format_report, run_preflight
from .wheel import build_index, build_recipe, verify_wheel
from .wheel_recipes import RecipeError, find_recipe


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
    typed = ""
    if config.bind.exports:
        client = config.bind_client_class
        typed = (
            f"\nTyped bindings are available through {package}.{client}:\n\n"
            f"    {client}.initialize(context)\n"
            "    // call generated static methods / wrapper classes directly\n"
        )
    return f"""\
Add the AAR to your Android app module:

    {snippet}

Also make sure the app module keeps the ABI you need, for example:

    android {{ defaultConfig {{ ndk {{ abiFilters '{android.abis[0]}' }} }} }}

Then call the generated {package}.{java_class} bridge (Kotlin shown):

    val port = {java_class}.start({call_args})
    // Talk to http://127.0.0.1:$port with "Authorization: Bearer $token"

{extra}{typed}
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
    if config.bind.exports:
        try:
            generate_bindings(config)
        except BindingError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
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
    except RecipeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except BindingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    metadata = result.metadata
    print()
    print(f"Built {config.name} {config.version} for Android")
    print(f"  AAR       : {result.aar}")
    print(f"  Metadata  : {result.metadata_path}")
    print(f"  Size      : {_format_size(metadata['size_bytes'])}")
    print(f"  ABIs      : {', '.join(metadata['abis']) or '(none detected)'}")
    print(f"  Python    : {metadata['python_version']} (build: {metadata['build_python']})")
    print(f"  Bridge    : {config.android.namespace}.{config.android.java_class}")
    if config.bind.exports:
        print(f"  Typed API : {config.android.namespace}.{config.bind_client_class} ({len(config.bind.exports)} exports)")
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
    except RecipeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except BindingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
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


def _cmd_wheel_build(args: argparse.Namespace) -> int:
    recipe = find_recipe(args.recipe, recipes_root=args.recipes_dir)
    versions: list[str] | None = None
    if args.python:
        versions = []
        for raw in args.python:
            for item in raw.split(","):
                item = item.strip()
                if item and item not in versions:
                    versions.append(item)
    abis = parse_abis(args.abis) if args.abis else None
    output = Path(args.output).expanduser() if args.output else Path("dist/wheels")
    work = Path(args.work_dir).expanduser() if args.work_dir else None
    built = build_recipe(
        recipe,
        python_versions=versions,
        abis=list(abis) if abis else None,
        output_dir=output,
        work_dir=work,
        force=args.force,
        verbose=args.verbose,
    )
    if recipe.kind == "library":
        for prefix in built:
            print(f"Installed {recipe.name} {recipe.version}: {prefix}")
        return 0
    for wheel in built:
        print(f"Built: {wheel} ({_format_size(wheel.stat().st_size)})")
    return 0


def _cmd_wheel_verify(args: argparse.Namespace) -> int:
    abis = parse_abis(args.abis) if args.abis else None
    results = [
        verify_wheel(path, python_version=args.python, abis=abis, min_sdk=args.min_sdk)
        for path in args.wheels
    ]
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        for result in results:
            status = "ok" if result["ok"] else "FAIL"
            print(f"[{status:4}] {result['path']}")
            for error in result.get("errors", []):
                print(f"  error: {error}")
            for warning in result.get("warnings", []):
                print(f"  warning: {warning}")
            for entry in result.get("files", []):
                if not result["ok"] and not entry.get("ok"):
                    continue
                needed = ", ".join(entry.get("needed") or []) or "none"
                print(
                    f"  {entry['path']}: {entry.get('machine', '?')}, "
                    f"16 KB pages: {'yes' if entry.get('pages_16kb') else 'no'}, "
                    f"imports: {', '.join(entry.get('pyinit_symbols') or []) or 'none'}, "
                    f"needs: {needed}"
                )
    return 0 if all(result["ok"] for result in results) else 1


def _cmd_wheel_index(args: argparse.Namespace) -> int:
    target = build_index(args.wheels_dir, args.output, base_url=args.base_url)
    print(f"Index written to {target}")
    return 0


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

    wheel = subparsers.add_parser("wheel", help="build, verify and index Android wheels")
    wheel_sub = wheel.add_subparsers(dest="wheel_command", required=True)

    wheel_build = wheel_sub.add_parser(
        "build", help="build a wheel or native library from recipes/<name>/recipe.toml"
    )
    wheel_build.add_argument(
        "recipe", help="recipe name under recipes/ or a path to a recipe directory/recipe.toml"
    )
    wheel_build.add_argument(
        "--python",
        action="append",
        help="Python major.minor to build, e.g. 3.14 (repeatable or comma-separated; default: all in the recipe)",
    )
    wheel_build.add_argument("--abis", help="comma-separated ABI override")
    wheel_build.add_argument(
        "--output", "-o", default="dist/wheels", help="output wheel directory (default: dist/wheels)"
    )
    wheel_build.add_argument(
        "--work-dir", help="cache/build directory (default: ~/.cache/pymobile/wheel-build)"
    )
    wheel_build.add_argument("--recipes-dir", help="recipe root (default: recipes/ under cwd or repo)")
    wheel_build.add_argument("--force", action="store_true", help="rebuild cached native libraries")
    wheel_build.add_argument("--verbose", "-v", action="store_true", help="stream build output")
    wheel_build.set_defaults(func=_cmd_wheel_build)

    wheel_verify = wheel_sub.add_parser(
        "verify", help="verify Android wheel tags, ELF architecture, 16 KB alignment and dependencies"
    )
    wheel_verify.add_argument("wheels", nargs="+")
    wheel_verify.add_argument("--python", help="expected Python major.minor, e.g. 3.14")
    wheel_verify.add_argument("--abis", help="expected ABI(s), comma-separated")
    wheel_verify.add_argument("--min-sdk", type=int, default=24)
    wheel_verify.add_argument("--json", action="store_true", help="print JSON results")
    wheel_verify.set_defaults(func=_cmd_wheel_verify)

    wheel_index = wheel_sub.add_parser("index", help="generate a PEP 503 simple index from wheels")
    wheel_index.add_argument("wheels_dir")
    wheel_index.add_argument("--output", "-o", required=True)
    wheel_index.add_argument("--base-url", help="public base URL where the index root is served")
    wheel_index.set_defaults(func=_cmd_wheel_index)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except RecipeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except BindingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
