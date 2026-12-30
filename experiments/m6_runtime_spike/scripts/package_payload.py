#!/usr/bin/env python3
"""Package the M6.2 runtime payload assets and native extension libraries."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

RUNTIME_LIBS = [
    "libpython3.14.so",
    "libpython3.so",
    "libssl_python.so",
    "libcrypto_python.so",
    "libsqlite3_python.so",
]
SKIP_DIRS = {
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
    "config-3.14-aarch64-linux-android",
    "config-3.14-x86_64-linux-android",
}
SKIP_NATIVE_PREFIXES = (
    "_test",
    "_ctypes_test",
    "xx",
    "_xxtestfuzz",
    "_remote_debugging",
)
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def zip_bytes(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


def build_stdlib_zip(
    python_stdlib: Path,
    loader: Path,
    runtime_helper: Path,
    output: Path,
) -> int:
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, files in sorted(os.walk(python_stdlib)):
            rel_root = Path(root).relative_to(python_stdlib)
            parts = list(rel_root.parts)
            if parts and (parts[0] in SKIP_DIRS or parts[0].startswith("config-")):
                dirs[:] = []
                continue
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in SKIP_DIRS and not d.startswith("config-")
            )
            for name in sorted(files):
                if name.endswith((".pyc", ".pyo")):
                    continue
                full = Path(root) / name
                relative = (rel_root / name).as_posix()
                archive.writestr(zip_bytes(relative), full.read_bytes())
                count += 1
        archive.writestr(zip_bytes("pymobile_loader.py"), loader.read_bytes())
        archive.writestr(zip_bytes("_pymobile_runtime.py"), runtime_helper.read_bytes())
        count += 2
    return count


def build_wheel(source: Path, output: Path, name: str = "m6probe") -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    version = "0.1.0"
    dist_info = f"{name}-{version}.dist-info"
    metadata = (
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        f"Summary: pymobile {name} wheel\n"
    ).encode()
    wheel_meta = (
        "Wheel-Version: 1.0\nGenerator: pymobile-m6-spike\n"
        "Root-Is-Purelib: true\nTag: py3-none-any\n"
    ).encode()
    entries = {
        f"{name}.py": source.read_bytes(),
        f"{dist_info}/METADATA": metadata,
        f"{dist_info}/WHEEL": wheel_meta,
    }
    record_lines = []
    for entry_name, data in entries.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record_lines.append(f"{entry_name},sha256={digest},{len(data)}")
    record_lines.append(f"{dist_info}/RECORD,,")
    entries[f"{dist_info}/RECORD"] = ("\n".join(record_lines) + "\n").encode()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for entry_name, data in entries.items():
            archive.writestr(zip_bytes(entry_name), data)


def build_package_wheel(source_dir: Path, name: str, version: str, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    dist_info = f"{name}-{version}.dist-info"
    metadata = (
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        "Summary: M6.3 runtime wheel\n"
    ).encode()
    wheel_meta = (
        "Wheel-Version: 1.0\nGenerator: pymobile-m6-spike\n"
        "Root-Is-Purelib: true\nTag: py3-none-any\n"
    ).encode()
    entries = {}
    for path in sorted(source_dir.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(source_dir).as_posix()
        entries[f"{name}/{relative}"] = path.read_bytes()
    entries[f"{dist_info}/METADATA"] = metadata
    entries[f"{dist_info}/WHEEL"] = wheel_meta
    record_lines = []
    for entry_name, data in entries.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record_lines.append(f"{entry_name},sha256={digest},{len(data)}")
    record_lines.append(f"{dist_info}/RECORD,,")
    entries[f"{dist_info}/RECORD"] = ("\n".join(record_lines) + "\n").encode()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for entry_name, data in entries.items():
            archive.writestr(zip_bytes(entry_name), data)


def package_stdlib_native(python_stdlib: Path, jni_dir: Path) -> int:
    dynload = python_stdlib / "lib-dynload"
    count = 0
    for source in sorted(dynload.glob("*.so")):
        if source.name.startswith(SKIP_NATIVE_PREFIXES):
            continue
        shutil.copy2(source, jni_dir / source.name)
        count += 1
    return count


def package_wheel_native(wheel: Path, jni_dir: Path, triple: str) -> list[str]:
    expected_suffix = f".cpython-314-{triple}.so"
    modules = []
    with zipfile.ZipFile(wheel) as archive:
        for entry in archive.namelist():
            if not entry.endswith(".so"):
                continue
            if not entry.endswith(expected_suffix):
                raise SystemExit(
                    f"{wheel.name}: {entry} does not match expected suffix {expected_suffix}"
                )
            stem = entry[: -len(expected_suffix)]
            parts = stem.split("/")
            module = ".".join(parts)
            target = jni_dir / f"{module}{expected_suffix}"
            target.write_bytes(archive.read(entry))
            modules.append(module)
    return modules


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--abi", required=True)
    parser.add_argument("--triple", required=True)
    parser.add_argument("--orjson-wheel", required=True)
    parser.add_argument("--qilv-source")
    parser.add_argument("--runtime-dir", required=True)
    parser.add_argument("--assets-dir", required=True)
    parser.add_argument("--jni-dir", required=True)
    parser.add_argument("--python-version", default="3.14.8")
    args = parser.parse_args()

    prefix = Path(args.prefix).resolve()
    abi = args.abi
    triple = args.triple
    runtime_dir = Path(args.runtime_dir).resolve()
    assets_root = Path(args.assets_dir).resolve()
    jni_root = Path(args.jni_dir).resolve()
    orjson_wheel = Path(args.orjson_wheel).resolve()

    python_stdlib = prefix / "lib" / "python3.14"
    if not (python_stdlib / "os.py").is_file():
        raise SystemExit(f"stdlib not found under {python_stdlib}")
    if not orjson_wheel.is_file():
        raise SystemExit(f"orjson wheel not found: {orjson_wheel}")

    payload_root = assets_root / "pymobile"
    if payload_root.exists():
        shutil.rmtree(payload_root)
    jni_dir = jni_root / abi
    if jni_dir.exists():
        shutil.rmtree(jni_dir)
    jni_dir.mkdir(parents=True)

    for lib in RUNTIME_LIBS:
        source = prefix / "lib" / lib
        if not source.is_file():
            raise SystemExit(f"missing runtime library: {source}")
        shutil.copy2(source, jni_dir / lib)

    staging = payload_root / ".staging"
    wheels_dir = staging / "wheels"
    wheels_dir.mkdir(parents=True)

    stdlib_zip = staging / "stdlib.zip"
    stdlib_files = build_stdlib_zip(
        python_stdlib,
        runtime_dir / "pymobile_loader.py",
        runtime_dir / "_pymobile_runtime.py",
        stdlib_zip,
    )
    build_wheel(
        runtime_dir / "m6probe" / "m6probe.py",
        wheels_dir / "m6probe-0.1.0-py3-none-any.whl",
    )
    build_wheel(
        runtime_dir / "m6platform" / "m6platform.py",
        wheels_dir / "m6platform-0.1.0-py3-none-any.whl",
        name="m6platform",
    )
    if args.qilv_source:
        build_package_wheel(
            Path(args.qilv_source).resolve(),
            "qilv_core",
            "0.1.0",
            wheels_dir / "qilv_core-0.1.0-py3-none-any.whl",
        )
    shutil.copy2(
        orjson_wheel,
        wheels_dir / orjson_wheel.name,
    )

    native_count = package_stdlib_native(python_stdlib, jni_dir)
    wheel_modules = package_wheel_native(orjson_wheel, jni_dir, triple)
    native_count += len(wheel_modules)

    payload_hash = hashlib.sha256()
    payload_files = []
    for path in sorted(p for p in staging.rglob("*") if p.is_file()):
        relative = path.relative_to(staging).as_posix()
        payload_hash.update(relative.encode())
        payload_hash.update(b"\0")
        payload_hash.update(path.read_bytes())
        payload_hash.update(b"\0")
        payload_files.append(path)
    payload_id = f"cp314-{abi}-{payload_hash.hexdigest()[:12]}"

    final_dir = payload_root / payload_id
    staging.rename(final_dir)
    manifest = {
        "format": 1,
        "payload_id": payload_id,
        "python": args.python_version,
        "abi": abi,
        "asset_dir": f"pymobile/{payload_id}",
        "stdlib": {
            "name": "stdlib.zip",
            "sha256": sha256_file(final_dir / "stdlib.zip"),
        },
        "wheels": [
            {
                "name": wheel.name,
                "sha256": sha256_file(wheel),
            }
            for wheel in sorted((final_dir / "wheels").glob("*.whl"))
        ],
    }
    (payload_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"payload_id={payload_id} stdlib_files={stdlib_files} "
        f"native_libs={native_count} wheel_native={','.join(wheel_modules)} "
        f"stdlib_zip={(final_dir / 'stdlib.zip').stat().st_size}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
