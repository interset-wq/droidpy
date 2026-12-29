#!/usr/bin/env bash
# Build a PyO3/maturin Python package from its PyPI sdist for CPython 3.14 on
# Android (API 24+), one wheel per ABI.
#
#   ./scripts/build-pyo3-wheel-android.sh <pypi-name> <version> [dest-dir]
#
# Examples:
#   ./scripts/build-pyo3-wheel-android.sh pydantic-core 2.50.5
#   ABIS=arm64-v8a ./scripts/build-pyo3-wheel-android.sh orjson 3.13.0
#
# Verified with: pydantic-core 2.50.5, orjson 3.13.0, CPython 3.14.8 Android
# embeddable package (same build as Chaquopy's 3.14.8 runtime), NDK
# 28.2.13676358, Rust 1.100.1, maturin 1.17.3.
#
# Requirements: bash, curl, tar, rustup/cargo, Android NDK, uv (or maturin on
# PATH). Output wheels are copied into examples/fastapi_v2/wheels/ by default.
#
# Environment overrides:
#   PYTHON_VERSION        (default 3.14.8; major.minor must match Chaquopy, 3.14)
#   ANDROID_API           (default 24)
#   ABIS                  (default arm64-v8a,x86_64)
#   ANDROID_NDK_HOME      (default: newest $ANDROID_HOME/ndk/*)
#   WORK_DIR              (default /tmp/pymobile-pyo3-build)
#   RUSTUP_DIST_SERVER    (default https://rsproxy.cn)
#   PYPI_MIRROR           (default https://mirrors.ustc.edu.cn/pypi/simple)
#   PYPI_PACKAGES_MIRROR  (default https://mirrors.ustc.edu.cn/pypi; rewrite
#                          files.pythonhosted.org URLs; set empty to use PyPI)
#   PYTHON_MIRROR         (default https://mirrors.ustc.edu.cn/python)
#   SKIP_RUSTUP_TARGET=1  to skip `rustup target add`
set -euo pipefail

PKG_NAME="${1:?usage: build-pyo3-wheel-android.sh <pypi-name> <version> [dest-dir]}"
PYPI_NAME="$PKG_NAME"
PKG_VERSION="${2:?missing package version}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DEST="${3:-$REPO_ROOT/examples/fastapi_v2/wheels}"

PY_VERSION="${PYTHON_VERSION:-3.14.8}"
PY_MM="${PY_VERSION%.*}"
PY_TAG="cp${PY_MM//./}"
API="${ANDROID_API:-24}"
ABIS="${ABIS:-arm64-v8a,x86_64}"
WORK="${WORK_DIR:-/tmp/pymobile-pyo3-build}"
SAFE_NAME="${PKG_NAME//-/_}"
SLUG="${PKG_NAME}-${PKG_VERSION}"

need() {
  command -v "$1" >/dev/null 2>&1 || { echo "missing required command: $1" >&2; exit 1; }
}
for tool in curl tar python3 cargo rustc; do need "$tool"; done

if [ -z "${ANDROID_NDK_HOME:-}" ]; then
  if [ -n "${ANDROID_HOME:-}" ] && [ -d "$ANDROID_HOME/ndk" ]; then
    ANDROID_NDK_HOME="$(find "$ANDROID_HOME/ndk" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -1)"
  fi
fi
[ -n "${ANDROID_NDK_HOME:-}" ] && [ -d "$ANDROID_NDK_HOME" ] || {
  echo "ANDROID_NDK_HOME is not set and no NDK was found under ANDROID_HOME" >&2; exit 1;
}
NDK_BIN="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin"

rust_target_for_abi() {
  case "$1" in
    arm64-v8a) echo "aarch64-linux-android" ;;
    x86_64) echo "x86_64-linux-android" ;;
    *) echo "unsupported ABI: $1" >&2; exit 1 ;;
  esac
}

platform_tag_for_abi() {
  case "$1" in
    arm64-v8a) echo "arm64_v8a" ;;
    x86_64) echo "x86_64" ;;
  esac
}

mkdir -p "$WORK"
cd "$WORK"

# 1. CPython for Android (headers + libpython) per ABI.
for ABI in ${ABIS//,/ }; do
  RUST_TARGET="$(rust_target_for_abi "$ABI")"
  PY_DIR="$WORK/python-$PY_VERSION-$RUST_TARGET"
  PREFIX="$PY_DIR/prefix"
  if [ ! -x "$PREFIX/lib/libpython$PY_MM.so" ]; then
    PY_TARBALL="$WORK/python-$PY_VERSION-$RUST_TARGET.tar.gz"
    if [ ! -f "$PY_TARBALL" ]; then
      URL="${PYTHON_MIRROR:-https://mirrors.ustc.edu.cn/python}/$PY_VERSION/python-$PY_VERSION-$RUST_TARGET.tar.gz"
      echo "==> downloading $URL"
      curl -4 -fL --retry 3 -o "$PY_TARBALL" "$URL"
    fi
    mkdir -p "$PY_DIR"
    tar xzf "$PY_TARBALL" -C "$PY_DIR"
  fi
  [ -f "$PREFIX/include/python$PY_MM/Python.h" ] || {
    echo "Python headers not found under $PREFIX/include/python$PY_MM" >&2; exit 1;
  }
  [ -f "$PREFIX/lib/libpython$PY_MM.so" ] || {
    echo "libpython$PY_MM.so not found under $PREFIX/lib" >&2; exit 1;
  }
done

# 2. Package source distribution (cached per package/version).
SRC_BASE="$WORK/src-$PKG_NAME-$PKG_VERSION"
SRC=""
if [ -d "$SRC_BASE" ]; then
  FIRST="$(ls "$SRC_BASE" | head -1 || true)"
  if [ -n "$FIRST" ]; then SRC="$SRC_BASE/$FIRST"; fi
fi
if [ -z "$SRC" ] || [ ! -f "$SRC/Cargo.toml" ]; then
  echo "==> downloading $PKG_NAME $PKG_VERSION sdist"
  rm -rf "$SRC_BASE"
  mkdir -p "$SRC_BASE"
  curl -4 -fsSL --retry 3 "https://pypi.org/pypi/$PKG_NAME/$PKG_VERSION/json" -o "$WORK/$SLUG.json"
  SDIST_URL="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(next(u["url"] for u in d["urls"] if u["filename"].endswith(".tar.gz")))' "$WORK/$SLUG.json")"
  PACKAGES_MIRROR="${PYPI_PACKAGES_MIRROR-https://mirrors.ustc.edu.cn/pypi}"
  if [ -n "$PACKAGES_MIRROR" ]; then
    SDIST_URL="${PACKAGES_MIRROR%/}/${SDIST_URL#https://files.pythonhosted.org/}"
  fi
  curl -4 -fL --retry 3 -o "$WORK/$SLUG.tar.gz" "$SDIST_URL"
  tar xzf "$WORK/$SLUG.tar.gz" -C "$SRC_BASE"
  SRC="$SRC_BASE/$(ls "$SRC_BASE" | head -1)"
fi
[ -n "$SRC" ] || { echo "failed to locate sdist source for $PKG_NAME $PKG_VERSION" >&2; exit 1; }
[ -f "$SRC/Cargo.toml" ] || { echo "unexpected sdist layout: $SRC" >&2; exit 1; }
grep -qi 'maturin' "$SRC/pyproject.toml" 2>/dev/null || {
  echo "$PKG_NAME $PKG_VERSION does not use maturin (pyproject.toml); this recipe targets PyO3/maturin packages" >&2; exit 1;
}
if [ -n "${PREBUILD_PATCH_SCRIPT:-}" ]; then
  python3 "$PREBUILD_PATCH_SCRIPT" "$SRC"
fi

# 3. Rust Android targets (rustup), using a fast mirror by default.
if [ "${SKIP_RUSTUP_TARGET:-0}" != "1" ] && command -v rustup >/dev/null 2>&1; then
  for ABI in ${ABIS//,/ }; do
    RUST_TARGET="$(rust_target_for_abi "$ABI")"
    if ! rustup target list --installed | grep -qx "$RUST_TARGET"; then
      echo "==> installing Rust target $RUST_TARGET"
      RUSTUP_DIST_SERVER="${RUSTUP_DIST_SERVER:-https://rsproxy.cn}" \
        RUSTUP_UPDATE_ROOT="${RUSTUP_UPDATE_ROOT:-https://rsproxy.cn/rustup}" \
        rustup target add "$RUST_TARGET"
    fi
  done
fi

# 4. Cargo config: crates mirror + NDK linker for every requested target.
if [ ! -f "$SRC/.cargo/config.toml" ] || ! grep -q 'rsproxy-sparse' "$SRC/.cargo/config.toml"; then
  mkdir -p "$SRC/.cargo"
  {
    echo '[source.crates-io]'
    echo 'replace-with = "rsproxy-sparse"'
    echo
    echo '[source.rsproxy-sparse]'
    echo 'registry = "sparse+https://rsproxy.cn/index/"'
    echo
    echo '[net]'
    echo 'git-fetch-with-cli = true'
    for ABI in ${ABIS//,/ }; do
      RUST_TARGET="$(rust_target_for_abi "$ABI")"
      CLANG="$NDK_BIN/${RUST_TARGET}${API}-clang"
      [ -x "$CLANG" ] || { echo "NDK clang not found: $CLANG" >&2; exit 1; }
      echo
      echo "[target.$RUST_TARGET]"
      echo "linker = \"$CLANG\""
    done
  } > "$SRC/.cargo/config.toml"
fi

# 5. Build one wheel per ABI. PyO3 cross-compilation only needs the target lib dir.
export PYO3_CROSS=1
export PYO3_CROSS_PYTHON_VERSION="$PY_MM"
export PYO3_CROSS_PYTHON_IMPLEMENTATION=CPython
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}"
export CARGO_PROFILE_RELEASE_LTO="${CARGO_PROFILE_RELEASE_LTO:-thin}"
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS="${CARGO_PROFILE_RELEASE_CODEGEN_UNITS:-4}"
export UV_DEFAULT_INDEX="${PYPI_MIRROR:-https://mirrors.ustc.edu.cn/pypi/simple}"

OUT="$WORK/out"
mkdir -p "$OUT" "$DEST"
cd "$SRC"
for ABI in ${ABIS//,/ }; do
  RUST_TARGET="$(rust_target_for_abi "$ABI")"
  PLATFORM="$(platform_tag_for_abi "$ABI")"
  export PYO3_CROSS_LIB_DIR="$WORK/python-$PY_VERSION-$RUST_TARGET/prefix/lib"
  # Some crates (e.g. orjson's C dependencies) compile C code via cc-rs.
  TARGET_ENV="${RUST_TARGET//-/_}"
  export "CC_${TARGET_ENV}=$NDK_BIN/${RUST_TARGET}${API}-clang"
  export "CXX_${TARGET_ENV}=$NDK_BIN/${RUST_TARGET}${API}-clang++"
  export "AR_${TARGET_ENV}=$NDK_BIN/llvm-ar"
  echo "==> building $PKG_NAME $PKG_VERSION for $RUST_TARGET (API $API)"
  if command -v uvx >/dev/null 2>&1; then
    uvx maturin build --release --target "$RUST_TARGET" --out "$OUT" --strip
  else
    maturin build --release --target "$RUST_TARGET" --out "$OUT" --strip
  fi
  WHEEL=""
  for candidate in "$OUT/$SAFE_NAME-$PKG_VERSION-$PY_TAG-$PY_TAG-android_${API}_${PLATFORM}.whl" \
                   "$OUT"/*-"$PKG_VERSION"-"$PY_TAG"-"$PY_TAG"-android_"${API}"_"${PLATFORM}".whl; do
    if [ -f "$candidate" ]; then WHEEL="$candidate"; break; fi
  done
  [ -n "$WHEEL" ] || { echo "wheel for $PKG_NAME $ABI not found under $OUT" >&2; ls -la "$OUT" >&2; exit 1; }
  cp -f "$WHEEL" "$DEST/"
  echo "Built: $DEST/$(basename "$WHEEL")"
done
