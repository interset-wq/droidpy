#!/usr/bin/env python3
"""Generate qilv_core Java bindings for the M6.3 JNI runtime backend."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from pymobile.bindings import generate_bindings
from pymobile.config import load_config


def main() -> int:
    config = load_config(ROOT / "examples" / "qilv_core")
    files = generate_bindings(config, runtime="jni")
    output = (
        Path(__file__).resolve().parents[1]
        / "typed-app"
        / "src"
        / "main"
        / "java"
        / "io"
        / "github"
        / "intersetwq"
        / "pymobile"
        / "qilvcore"
    )
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    for name, source in files.items():
        (output / name).write_text(source, encoding="utf-8")
    print(f"generated {len(files)} qilv_core classes in {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
