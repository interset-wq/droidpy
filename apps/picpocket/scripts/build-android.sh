#!/usr/bin/env bash
# Builds the icrawler_core AAR with pymobile and then the PicPocket APK for a
# single ABI (one ABI per build, as required for low-memory machines).
#
# Usage: scripts/build-android.sh [arm64|x86_64]
set -euo pipefail

TARGET="${1:-arm64}"
case "$TARGET" in
  arm64|arm64-v8a)
    ABI="arm64-v8a"
    FLUTTER_PLATFORM="android-arm64"
    ;;
  x86_64|x64)
    ABI="x86_64"
    FLUTTER_PLATFORM="android-x64"
    ;;
  *)
    echo "Unsupported target '$TARGET'. Use arm64 or x86_64." >&2
    exit 2
    ;;
esac

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$APP_DIR/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "==> Building icrawler_core AAR for $ABI"
cd "$REPO_ROOT"
PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m pymobile bind -p examples/icrawler_core --abis "$ABI"

echo "==> Copying AAR into the Flutter app"
mkdir -p "$APP_DIR/android/app/libs"
cp "$REPO_ROOT/examples/icrawler_core/dist/icrawler_core-0.1.0-android.aar" "$APP_DIR/android/app/libs/"

echo "==> Building PicPocket APK for $FLUTTER_PLATFORM"
cd "$APP_DIR"
flutter pub get
flutter build apk --release --target-platform "$FLUTTER_PLATFORM"

echo "APK: $APP_DIR/build/app/outputs/flutter-apk/app-release.apk"
