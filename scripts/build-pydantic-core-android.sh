#!/usr/bin/env bash
# Build pydantic-core wheels for CPython 3.14 / Android (API 24+).
# Thin wrapper around build-pyo3-wheel-android.sh; see that script for the
# supported environment overrides (ABIS, PYTHON_VERSION, ANDROID_API, mirrors).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/build-pyo3-wheel-android.sh" \
  pydantic-core "${PYDANTIC_CORE_VERSION:-2.50.5}" "$@" \
  "$SCRIPT_DIR/../examples/fastapi_v2/wheels"
