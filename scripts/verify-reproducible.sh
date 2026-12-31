#!/usr/bin/env bash
# Build hello_core twice from clean droidpy workspaces and compare AAR hashes.
# Usage: scripts/verify-reproducible.sh [arm64-v8a|x86_64]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ABI="${1:-arm64-v8a}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
OUT_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/droidpy-repro.XXXXXX")"
trap 'rm -rf "$OUT_ROOT"' EXIT

for run in 1 2; do
  echo "==> clean build $run ($ABI)" >&2
  mkdir -p "$OUT_ROOT/run$run"
  cd "$REPO_ROOT"
  PYTHONPATH="$REPO_ROOT" "$PYTHON_BIN" -m droidpy bind \
    -p "$REPO_ROOT/examples/hello_core" \
    --abis "$ABI" \
    -o "$OUT_ROOT/run$run" >/dev/null
done

FIRST="$OUT_ROOT/run1/hello_core-0.1.0-android.aar"
SECOND="$OUT_ROOT/run2/hello_core-0.1.0-android.aar"
FIRST_HASH="$(sha256sum "$FIRST" | awk '{print $1}')"
SECOND_HASH="$(sha256sum "$SECOND" | awk '{print $1}')"
if [ "$FIRST_HASH" != "$SECOND_HASH" ]; then
  echo "REPRODUCIBLE AAR: FAIL $ABI" >&2
  echo "  run1: $FIRST_HASH" >&2
  echo "  run2: $SECOND_HASH" >&2
  exit 1
fi
echo "REPRODUCIBLE AAR: PASS $ABI sha256=$FIRST_HASH"
