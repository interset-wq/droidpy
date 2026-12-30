#!/usr/bin/env bash
# Build the trafilatura_core AAR with pymobile and then the ReadLater APK for
# a single ABI (one ABI per build, as required for low-memory machines).
#
# Usage: scripts/build-android.sh [arm64|x86_64] [debug|release]
set -euo pipefail

TARGET="${1:-arm64}"
VARIANT="${2:-release}"
case "$TARGET" in
  arm64|arm64-v8a)
    ABI="arm64-v8a"
    ;;
  x86_64|x64)
    ABI="x86_64"
    ;;
  *)
    echo "Unsupported target '$TARGET'. Use arm64 or x86_64." >&2
    exit 2
    ;;
esac
case "$VARIANT" in
  debug)
    TASK="assembleDebug"
    APK_NAME="app-debug.apk"
    ;;
  release)
    TASK="assembleRelease"
    APK_NAME="app-release.apk"
    ;;
  *)
    echo "Unsupported variant '$VARIANT'. Use debug or release." >&2
    exit 2
    ;;
esac

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$APP_DIR/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "==> Building trafilatura_core AAR for $ABI"
cd "$REPO_ROOT"
PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m pymobile bind -p examples/trafilatura_core --abis "$ABI"

echo "==> Copying AAR into the app"
mkdir -p "$APP_DIR/app/libs"
cp "$REPO_ROOT/examples/trafilatura_core/dist/trafilatura_core-0.1.0-android.aar" \
   "$APP_DIR/app/libs/"

if ! grep -q '^sdk.dir=' "$APP_DIR/local.properties" 2>/dev/null; then
  SDK_DIR="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
  if [ -n "$SDK_DIR" ]; then
    echo "sdk.dir=$SDK_DIR" > "$APP_DIR/local.properties"
  fi
fi

echo "==> Building ReadLater APK ($VARIANT, $ABI)"
cd "$APP_DIR"
./gradlew ":app:$TASK" -Pabi="$ABI" --no-daemon --console=plain

echo "APK: $APP_DIR/app/build/outputs/apk/$VARIANT/$APK_NAME"
