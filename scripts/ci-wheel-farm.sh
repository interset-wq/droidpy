#!/usr/bin/env bash
# Build and verify Android wheels for one ABI from the repository recipes.
#
# Usage:
#   scripts/ci-wheel-farm.sh --python 3.14 --abi x86_64 [--out dist/wheels] [recipe ...]
#
# With no recipe arguments, every python recipe that declares the requested
# Python version and ABI is built sequentially. One ABI is built at a time.
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-python3}"
PYTHON_VERSION="3.14"
ABI="x86_64"
OUT="dist/wheels"
RECIPES=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --python)
      [ "$#" -ge 2 ] || { echo "error: --python needs a value" >&2; exit 2; }
      PYTHON_VERSION="$2"
      shift 2
      ;;
    --abi)
      [ "$#" -ge 2 ] || { echo "error: --abi needs a value" >&2; exit 2; }
      ABI="$2"
      shift 2
      ;;
    --out)
      [ "$#" -ge 2 ] || { echo "error: --out needs a value" >&2; exit 2; }
      OUT="$2"
      shift 2
      ;;
    -h|--help)
      sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    --)
      shift
      RECIPES+=("$@")
      break
      ;;
    -*)
      echo "error: unknown option '$1'" >&2
      exit 2
      ;;
    *)
      RECIPES+=("$1")
      shift
      ;;
  esac
done

case "$ABI" in
  arm64-v8a|x86_64) ;;
  *)
    echo "error: unsupported ABI '$ABI' (use arm64-v8a or x86_64)" >&2
    exit 2
    ;;
esac

export PYTHONPATH="${PYTHONPATH:-$PWD}"

if [ "${#RECIPES[@]}" -eq 0 ]; then
  mapfile -t RECIPES < <(
    "$PYTHON_BIN" - "$PYTHON_VERSION" "$ABI" <<'PY'
import sys
from pathlib import Path
from droidpy.wheel_recipes import load_recipe

version, abi = sys.argv[1], sys.argv[2]
root = Path("recipes")
for path in sorted(root.glob("*/recipe.toml")):
    recipe = load_recipe(path)
    if recipe.kind == "python" and version in recipe.python_versions and abi in recipe.abis:
        print(path.parent)
PY
  )
fi

if [ "${#RECIPES[@]}" -eq 0 ]; then
  echo "error: no python recipes match Python $PYTHON_VERSION on $ABI" >&2
  exit 1
fi

mkdir -p "$OUT"
built=0
for recipe in "${RECIPES[@]}"; do
  set +e
  "$PYTHON_BIN" - "$recipe" "$PYTHON_VERSION" "$ABI" <<'PY'
import sys
from droidpy.wheel_recipes import RecipeError, find_recipe

try:
    loaded = find_recipe(sys.argv[1])
except RecipeError as error:
    print(f"error: {error}", file=sys.stderr)
    raise SystemExit(2)
ok = (
    loaded.kind == "python"
    and sys.argv[2] in loaded.python_versions
    and sys.argv[3] in loaded.abis
)
raise SystemExit(0 if ok else 1)
PY
  status=$?
  set -e
  if [ "$status" -eq 2 ]; then
    exit 2
  elif [ "$status" -ne 0 ]; then
    echo "==> Skipping $recipe for Python $PYTHON_VERSION on $ABI (not declared)"
    continue
  fi
  echo "==> Building $recipe (Python $PYTHON_VERSION, $ABI)"
  "$PYTHON_BIN" -m droidpy wheel build "$recipe" \
    --python "$PYTHON_VERSION" --abis "$ABI" -o "$OUT"
  built=$((built + 1))
done

if [ "$built" -eq 0 ]; then
  echo "error: no wheels were built" >&2
  exit 1
fi

echo "==> Built $built recipe(s) for Python $PYTHON_VERSION on $ABI into $OUT"
