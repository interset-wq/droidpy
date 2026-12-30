"""Patch orjson's build.rs so feature selection uses the target, not the host.

orjson 3.13.0 gates AVX512 on `#[cfg(target_arch = "x86_64")]` inside build.rs.
That cfg is evaluated for the build host, so cross-compiling to aarch64 from an
x86_64 host enables AVX512 and fails to compile. Replace it with a runtime
check of Cargo's target environment variables. Idempotent.
"""

from __future__ import annotations

import sys
from pathlib import Path

OLD = """\
    #[cfg(all(target_arch = "x86_64", not(target_os = "macos")))]
    if is_64_bit_python {
        println!("cargo:rustc-cfg=feature=\\"avx512\\"");
    }
"""

NEW = """\
    if std::env::var("CARGO_CFG_TARGET_ARCH").as_deref() == Ok("x86_64")
        && std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("macos")
        && is_64_bit_python
    {
        println!("cargo:rustc-cfg=feature=\\"avx512\\"");
    }
"""


def main() -> int:
    source = Path(sys.argv[1])
    build_rs = source / "build.rs"
    text = build_rs.read_text(encoding="utf-8")
    if OLD in text:
        build_rs.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
        print(f"patched {build_rs} for target-based AVX512 selection")
    elif NEW in text:
        print(f"{build_rs} already patched")
    else:
        print(f"unexpected build.rs contents in {source}; patch skipped", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
