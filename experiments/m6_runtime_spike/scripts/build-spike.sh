#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

ABI="${1:?usage: build-spike.sh <arm64-v8a|x86_64> [runtime-aar]}"
RUNTIME_AAR="${2:-}"
PYTHON_VERSION="${PYTHON_VERSION:-3.14.8}"
case "$ABI" in
  arm64-v8a) TRIPLE=aarch64-linux-android ;;
  x86_64) TRIPLE=x86_64-linux-android ;;
  *) echo "unsupported ABI: $ABI" >&2; exit 2 ;;
esac

CACHE="${PYMOBILE_WHEEL_CACHE:-$HOME/.cache/pymobile/wheel-build}"
PREFIX="${PYMOBILE_PYTHON_PREFIX_3_14:-$CACHE/pythons/python-$PYTHON_VERSION-$TRIPLE/prefix}"
if [ ! -f "$PREFIX/lib/libpython3.14.so" ]; then
  echo "CPython prefix not found at $PREFIX" >&2
  exit 1
fi

rm -rf spike-core/src/main/jniLibs spike-core/src/main/assets
mkdir -p "spike-core/src/main/jniLibs/$ABI" spike-core/src/main/assets baseline-app/libs
cp "$PREFIX/lib/libpython3.14.so" "$PREFIX/lib/libpython3.so" \
   "$PREFIX/lib/libssl_python.so" "$PREFIX/lib/libcrypto_python.so" \
   "$PREFIX/lib/libsqlite3_python.so" "spike-core/src/main/jniLibs/$ABI/"

python3 - "$PREFIX/lib/python3.14" spike-core/src/main/assets/python314.zip <<'PY'
import os
import sys
import zipfile

source, output = sys.argv[1], sys.argv[2]
skip_dirs = {
    "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv",
    "pydoc_data", "curses", "lib2to3", "site-packages", "__pycache__",
    "config-3.14-aarch64-linux-android", "config-3.14-x86_64-linux-android",
}
count = 0
with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for root, dirs, files in os.walk(source):
        rel_root = os.path.relpath(root, source)
        parts = [] if rel_root == "." else rel_root.split(os.sep)
        if parts and (parts[0] in skip_dirs or parts[0].startswith("config-")):
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith("config-")]
        for name in sorted(files):
            if name.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(root, name)
            relative = os.path.relpath(full, source).replace(os.sep, "/")
            archive.write(full, f"lib/python3.14/{relative}")
            count += 1
print(f"python314.zip: {count} files, {os.path.getsize(output)} bytes")
PY

if [ -n "$RUNTIME_AAR" ]; then
  cp "$RUNTIME_AAR" baseline-app/libs/
fi
if [ -f local.properties ]; then :; else
  SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/mnt/data/apps/Android/Sdk}}"
  printf 'sdk.dir=%s\n' "$SDK" > local.properties
fi

./gradlew :spike-core:assembleRelease :spike-app:assembleDebug \
  -Pabi="$ABI" -PpythonPrefix="$PREFIX" --no-daemon --console=plain
