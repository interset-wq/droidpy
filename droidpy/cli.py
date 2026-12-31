"""Command line interface for droidpy."""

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
from .appcheck import inspect_app
from .bindings import BindingError, generate_bindings
from .checksums import ChecksumError, verify_sha256sums, write_sha256sums
from .config import ConfigError, load_config, parse_abis
from .preflight import format_report, run_preflight
from .publish import DEFAULT_GROUP_ID, PublishError, publish_artifact
from .runtime_artifact import (
    RuntimeArtifactError,
    build_runtime_aar,
    runtime_aar_name,
    runtime_classifier,
)
from .scaffold import scaffold_project
from .supply_chain import (
    SupplyChainError,
    audit_artifact,
    load_artifact_metadata,
    render_cyclonedx_sbom,
    render_notice,
    supply_chain_paths,
)
from .wheel import build_index, build_recipe, verify_wheel
from .wheel_recipes import RecipeError, find_recipe


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


def _usage_snippet(config, aar: Path, metadata: dict | None = None) -> str:
    android = config.android
    service = config.service
    package = android.namespace
    java_class = android.java_class
    call_args = "context, dataDir, token"
    lines = []
    runtime_info = (metadata or {}).get("runtime")
    if runtime_info and runtime_info.get("runtime_aar"):
        lines.append(f'implementation files("{runtime_info["runtime_aar"]}")')
    lines.append(f'implementation files("{aar.name}")')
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

Also make sure the app module keeps the ABI you need and extracts native
libraries for the runtime loader, for example:

    android {{
        defaultConfig {{ ndk {{ abiFilters '{android.abis[0]}' }} }}
        packaging {{ jniLibs {{ useLegacyPackaging = true }} }}
    }}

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
                "re-run with --skip-preflight to skip the check.",
                file=sys.stderr,
            )
            return 1
    runtime_aar = args.runtime_aar
    if runtime_aar and not args.shared_runtime:
        print("error: --runtime-aar requires --shared-runtime", file=sys.stderr)
        return 2
    if args.shared_runtime and not runtime_aar:
        if len(config.android.abis) == 1:
            name = runtime_aar_name(config.android.python_version, config.android.abis[0])
            candidates = []
            if args.output:
                candidates.append(Path(args.output).expanduser().resolve() / name)
            candidates.append(config.root / "dist" / name)
            candidates.append(Path.cwd() / "dist" / name)
            for candidate in candidates:
                if candidate.is_file():
                    runtime_aar = str(candidate)
                    break
    try:
        result = build_android(
            config,
            output_dir=args.output,
            gradle_extra_args=args.gradle_arg or [],
            verbose=args.verbose,
            shared_runtime=args.shared_runtime,
            runtime_aar=runtime_aar,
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
    except SupplyChainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except RuntimeArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except PublishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    metadata = result.metadata
    print()
    sbom_path, notice_path = supply_chain_paths(result.metadata_path)
    print(f"Built {config.name} {config.version} for Android")
    print(f"  AAR       : {result.aar}")
    print(f"  Metadata  : {result.metadata_path}")
    print(f"  SBOM      : {sbom_path}")
    print(f"  NOTICE    : {notice_path}")
    print(f"  Size      : {_format_size(metadata['size_bytes'])}")
    print(f"  ABIs      : {', '.join(metadata['abis']) or '(none detected)'}")
    print(f"  Python    : {metadata['python_version']} (build: {metadata['build_python']})")
    print(f"  Bridge    : {config.android.namespace}.{config.android.java_class}")
    if config.bind.exports:
        print(f"  Typed API : {config.android.namespace}.{config.bind_client_class} ({len(config.bind.exports)} exports)")
    runtime_info = metadata.get("runtime")
    if runtime_info:
        print(
            "  Runtime   : shared "
            f"{runtime_info['version']} ({runtime_info['classifier']}, core {runtime_info['core_id']})"
        )
    if not metadata["bridge_class_found"]:
        print("  warning   : generated bridge class was not found in classes.jar", file=sys.stderr)
    print()
    print(_usage_snippet(config, result.aar, metadata))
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
    if args.app and args.aar:
        print("error: pass either an AAR or --app DIR, not both", file=sys.stderr)
        return 2
    if args.app:
        report = inspect_app(args.app, abi=args.abi)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["ok"] else 1
    if not args.aar:
        print("error: pass an AAR path or --app DIR", file=sys.stderr)
        return 2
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


def _cmd_new(args: argparse.Namespace) -> int:
    root = scaffold_project(
        args.name,
        args.output,
        template=args.template,
        namespace=args.package,
    )
    print(f"Created {root}")
    print()
    print("Next steps:")
    print(f"  cd {root}")
    print("  ./scripts/build-android.sh arm64 release")
    print("  ./scripts/build-android.sh x86_64 debug")
    print()
    print("The generated app calls the Kotlin bindings and shows runtime diagnostics.")
    return 0


def _check(label: str, detail: str, ok: bool) -> bool:
    mark = "ok" if ok else "FAIL"
    print(f"[{mark:4}] {label:<22} {detail}")
    return ok


def _cmd_doctor(_args: argparse.Namespace) -> int:
    ok = True
    print(f"droidpy {__version__}")
    print(f"  Runtime: droidpy; AGP {ANDROID_GRADLE_PLUGIN_VERSION}, Gradle {GRADLE_VERSION}")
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
        print("[----] project               no droidpy.toml in the current directory")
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

    cwd = Path.cwd()
    if (cwd / "app" / "build.gradle.kts").is_file() or (
        cwd / "app" / "build.gradle"
    ).is_file():
        app_report = inspect_app(cwd)
        failed = [item["name"] for item in app_report["checks"] if not item["ok"]]
        detail = (
            f"{cwd} ({len(app_report['checks'])} checks passed)"
            if app_report["ok"]
            else f"{cwd} (failed: {', '.join(failed)})"
        )
        ok &= _check("app integration", detail, app_report["ok"])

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


def _cmd_checksums(args: argparse.Namespace) -> int:
    try:
        if args.verify:
            if args.files:
                print("error: --verify does not accept positional files", file=sys.stderr)
                return 2
            failures = verify_sha256sums(args.verify, base=args.base)
        else:
            if not args.files:
                print("error: no files to checksum (or pass --verify FILE)", file=sys.stderr)
                return 2
            output = write_sha256sums(args.files, args.output, base=args.base)
    except ChecksumError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.verify:
        if failures:
            for failure in failures:
                print(f"FAILED {failure}", file=sys.stderr)
            return 1
        print(f"OK {args.verify}")
        return 0
    print(output)
    return 0


def _cmd_sbom(args: argparse.Namespace) -> int:
    try:
        metadata, metadata_path, _ = load_artifact_metadata(args.artifact)
    except SupplyChainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    default_sbom, default_notice = supply_chain_paths(metadata_path)
    sbom_path = Path(args.output).expanduser() if args.output else default_sbom
    if args.notice:
        notice_path = Path(args.notice).expanduser()
    elif args.output:
        stem = sbom_path.name
        if stem.endswith(".cdx.json"):
            stem = stem[: -len(".cdx.json")]
        else:
            stem = sbom_path.stem
        notice_path = sbom_path.with_name(stem + ".NOTICE")
    else:
        notice_path = default_notice
    sbom_path.parent.mkdir(parents=True, exist_ok=True)
    notice_path.parent.mkdir(parents=True, exist_ok=True)
    sbom_path.write_text(
        json.dumps(render_cyclonedx_sbom(metadata), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    notice_path.write_text(render_notice(metadata), encoding="utf-8")
    print(f"SBOM: {sbom_path}")
    print(f"NOTICE: {notice_path}")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    try:
        result = audit_artifact(args.artifact, args.advisory_db)
    except SupplyChainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(
            f"Audited {result['name']} {result['version']}: "
            f"{result['packages']} package(s), "
            f"{result['advisoryDbEntries']} offline advisory entries"
        )
        for finding in result["findings"]:
            print(
                f"  {finding['id']}  {finding['package']} {finding['version']} "
                f"(affected {finding['affected']}, fixed {finding['fixed']}): "
                f"{finding['summary']}"
            )
    if result["findings"]:
        if not args.json:
            print(f"FAILED: {len(result['findings'])} advisory match(es)", file=sys.stderr)
        return 1
    if not args.json:
        print("OK: no offline advisories matched")
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    try:
        result = publish_artifact(
            args.aar,
            group_id=args.group_id,
            artifact_id=args.artifact_id,
            version=args.version,
            metadata_path=args.metadata,
            repo_dir=args.repo_dir,
            remote_url=args.url,
            username=args.username,
            password=args.password,
            gpg_key=args.gpg_key,
        )
    except PublishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"Published {result.group_id}:{result.artifact_id}:{result.version} "
        f"({len(result.files)} files)"
    )
    if result.local_dir is not None:
        print(f"  Maven directory : {result.local_dir}")
    if result.remote_url is not None:
        print(f"  Remote repository: {result.remote_url}")
    return 0


def _cmd_runtime_build(args: argparse.Namespace) -> int:
    abis = parse_abis(args.abis)
    if len(abis) != 1:
        print(
            "error: runtime builds require exactly one ABI (for example --abis arm64-v8a)",
            file=sys.stderr,
        )
        return 2
    try:
        aar, metadata_path, metadata = build_runtime_aar(
            args.python,
            abis[0],
            output_dir=args.output,
            verbose=args.verbose,
        )
    except (RuntimeArtifactError, BuildError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sbom_path, notice_path = supply_chain_paths(metadata_path)
    print(f"Built shared droidpy runtime {metadata['runtime_version']}")
    print(f"  AAR        : {aar}")
    print(f"  Metadata   : {metadata_path}")
    print(f"  SBOM       : {sbom_path}")
    print(f"  NOTICE     : {notice_path}")
    print(f"  Size       : {_format_size(metadata['size_bytes'])}")
    print(f"  Classifier : {metadata['classifier']}")
    print(f"  Python     : {metadata['python_version']} (build: {metadata['build_python']})")
    print(f"  ABI        : {metadata['abi']}")
    print()
    print(f'implementation files("{aar.name}")')
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="droidpy",
        description="Embed a pure-Python service core into an Android AAR with one command.",
    )
    parser.add_argument("--version", action="version", version=f"droidpy {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    bind = subparsers.add_parser("bind", help="build an Android AAR from droidpy.toml")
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
        help="skip the pre-build dependency report (packaging still resolves wheels)",
    )
    bind.add_argument(
        "--shared-runtime",
        action="store_true",
        help="emit a feature-only AAR that relies on a droidpy runtime AAR",
    )
    bind.add_argument(
        "--runtime-aar",
        help="runtime AAR for --shared-runtime (default: matching file in <project>/dist)",
    )
    bind.set_defaults(func=_cmd_bind)

    preflight = subparsers.add_parser(
        "preflight", help="check whether requirements have installable Android wheels"
    )
    preflight.add_argument("--project", "-p", default=".", help="project directory (default: current)")
    preflight.add_argument("--abis", help="comma-separated ABI override")
    preflight.add_argument("--json", action="store_true", help="print the raw JSON report")
    preflight.set_defaults(func=_cmd_preflight)

    inspect = subparsers.add_parser(
        "inspect", help="print a built AAR summary or check Android app integration"
    )
    inspect.add_argument("aar", nargs="?", help="AAR path to summarize")
    inspect.add_argument(
        "--app",
        metavar="DIR",
        help="check an Android app project that embeds a droidpy AAR",
    )
    inspect.add_argument(
        "--abi",
        help="expected app ABI for --app checks (arm64-v8a or x86_64)",
    )
    inspect.set_defaults(func=_cmd_inspect)

    new = subparsers.add_parser(
        "new", help="scaffold a droidpy core and Jetpack Compose Android app"
    )
    new.add_argument("name", help="project name (also the default output directory)")
    new.add_argument(
        "--template",
        default="compose",
        help="project template (default: compose)",
    )
    new.add_argument(
        "--output",
        "-o",
        metavar="DIR",
        help="project directory (default: ./<name>)",
    )
    new.add_argument(
        "--package",
        help="Android/Java namespace (default: com.example.<module>)",
    )
    new.set_defaults(func=_cmd_new)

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
        "--work-dir", help="cache/build directory (default: ~/.cache/droidpy/wheel-build)"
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

    checksums = subparsers.add_parser(
        "checksums", help="write or verify SHA256SUMS for release artifacts"
    )
    checksums.add_argument("files", nargs="*", help="artifact files to checksum")
    checksums.add_argument(
        "-o",
        "--output",
        default="SHA256SUMS",
        help="output checksum file (default: SHA256SUMS)",
    )
    checksums.add_argument(
        "--verify",
        metavar="FILE",
        help="verify an existing SHA256SUMS file instead of writing one",
    )
    checksums.add_argument(
        "--base",
        help="base directory for relative entries (default: output/checksum directory)",
    )
    checksums.set_defaults(func=_cmd_checksums)

    sbom = subparsers.add_parser(
        "sbom", help="generate a CycloneDX SBOM and NOTICE summary for an artifact"
    )
    sbom.add_argument("artifact", help="AAR file or metadata JSON sidecar")
    sbom.add_argument("-o", "--output", help="SBOM output path (default: next to metadata)")
    sbom.add_argument("--notice", help="NOTICE output path (default: next to SBOM)")
    sbom.set_defaults(func=_cmd_sbom)

    audit = subparsers.add_parser(
        "audit", help="check artifact wheels against an offline advisory database"
    )
    audit.add_argument("artifact", help="AAR file or metadata JSON sidecar")
    audit.add_argument(
        "--advisory-db",
        help="offline advisory JSON file (default: bundled droidpy/advisories.json)",
    )
    audit.add_argument("--json", action="store_true", help="print JSON results")
    audit.set_defaults(func=_cmd_audit)

    publish = subparsers.add_parser(
        "publish", help="publish an AAR and generated POM to a Maven repository"
    )
    publish.add_argument("aar", help="feature or runtime AAR built by droidpy")
    publish.add_argument("--metadata", help="metadata JSON sidecar (default: next to the AAR)")
    publish.add_argument("--group-id", default=DEFAULT_GROUP_ID, help=f"Maven group id (default: {DEFAULT_GROUP_ID})")
    publish.add_argument("--artifact-id", help="override the Maven artifact id")
    publish.add_argument("--version", help="override the Maven version")
    publish.add_argument("--repo-dir", help="local Maven repository directory to publish into")
    publish.add_argument("--url", help="remote Maven repository URL (for example GitHub Packages)")
    publish.add_argument("--username", help="remote repository username")
    publish.add_argument("--password", help="remote repository password or token")
    publish.add_argument("--gpg-key", help="GPG key id; writes detached .asc signatures for AAR and POM")
    publish.set_defaults(func=_cmd_publish)

    runtime = subparsers.add_parser(
        "runtime", help="build the shared droidpy runtime artifact"
    )
    runtime_sub = runtime.add_subparsers(dest="runtime_command", required=True)
    runtime_build = runtime_sub.add_parser(
        "build", help="build a droidpy-runtime AAR for one Python version and one ABI"
    )
    runtime_build.add_argument(
        "--python", default="3.14", help="Python major.minor (default: 3.14)"
    )
    runtime_build.add_argument(
        "--abis", default="arm64-v8a", help="single ABI (default: arm64-v8a)"
    )
    runtime_build.add_argument("-o", "--output", help="output directory (default: a temp dist/ dir)")
    runtime_build.add_argument("--verbose", "-v", action="store_true", help="stream the Gradle log")
    runtime_build.set_defaults(func=_cmd_runtime_build)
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
