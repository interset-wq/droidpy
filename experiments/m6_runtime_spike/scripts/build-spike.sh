#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

ABI="${1:?usage: build-spike.sh <arm64-v8a|x86_64> [runtime-aar]}"
RUNTIME_AAR="${2:-}"
PYTHON_VERSION="${PYTHON_VERSION:-3.14.8}"
case "$ABI" in
  arm64-v8a)
    TRIPLE=aarch64-linux-android
    ABI_TAG=arm64_v8a
    ;;
  x86_64)
    TRIPLE=x86_64-linux-android
    ABI_TAG=x86_64
    ;;
  *) echo "unsupported ABI: $ABI" >&2; exit 2 ;;
esac

CACHE="${PYMOBILE_WHEEL_CACHE:-$HOME/.cache/pymobile/wheel-build}"
PREFIX="${PYMOBILE_PYTHON_PREFIX_3_14:-$CACHE/pythons/python-$PYTHON_VERSION-$TRIPLE/prefix}"
if [ ! -f "$PREFIX/lib/libpython3.14.so" ]; then
  echo "CPython prefix not found at $PREFIX" >&2
  exit 1
fi

REPO_ROOT="$(cd ../.. && pwd)"
ORJSON_WHEEL="${ORJSON_WHEEL:-$REPO_ROOT/examples/fastapi_v2/wheels/orjson-3.13.0-cp314-cp314-android_24_${ABI_TAG}.whl}"
if [ ! -f "$ORJSON_WHEEL" ]; then
  echo "orjson wheel not found: $ORJSON_WHEEL" >&2
  exit 1
fi

rm -rf spike-core/src/main/jniLibs spike-core/src/main/assets
mkdir -p spike-core/src/main/jniLibs spike-core/src/main/assets baseline-app/libs

python3 scripts/package_payload.py \
  --prefix "$PREFIX" \
  --abi "$ABI" \
  --triple "$TRIPLE" \
  --orjson-wheel "$ORJSON_WHEEL" \
  --qilv-source "$REPO_ROOT/examples/qilv_core/src/qilv_core" \
  --runtime-dir runtime \
  --assets-dir spike-core/src/main/assets \
  --jni-dir spike-core/src/main/jniLibs \
  --python-version "$PYTHON_VERSION"

if [ -n "$RUNTIME_AAR" ]; then
  cp "$RUNTIME_AAR" baseline-app/libs/
fi
if [ -f local.properties ]; then :; else
  SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/mnt/data/apps/Android/Sdk}}"
  printf 'sdk.dir=%s\n' "$SDK" > local.properties
fi

python3 scripts/generate_typed_bindings.py
./gradlew :spike-core:assembleRelease :spike-app:assembleDebug :typed-app:assembleDebug \
  -Pabi="$ABI" -PpythonPrefix="$PREFIX" --no-daemon --console=plain
