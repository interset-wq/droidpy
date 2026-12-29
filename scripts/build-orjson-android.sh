#!/usr/bin/env bash
# Build orjson wheels for CPython 3.14 / Android (API 24+).
# Thin wrapper around build-pyo3-wheel-android.sh; see that script for the
# supported environment overrides (ABIS, PYTHON_VERSION, ANDROID_API, mirrors).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# orjson 3.13.0's build.rs selects AVX512 using host cfg; patch it for cross builds.
export PREBUILD_PATCH_SCRIPT="$SCRIPT_DIR/patches/orjson-build-rs.py"
exec "$SCRIPT_DIR/build-pyo3-wheel-android.sh" \
  orjson "${ORJSON_VERSION:-3.13.0}" "$@" \
  "$SCRIPT_DIR/../examples/fastapi_v2/wheels"
