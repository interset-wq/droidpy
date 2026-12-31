#!/usr/bin/env bash
# Build the icrawler_core AAR with droidpy and then the Expo/React Native
# PicPocket APK for a single ABI (one ABI per build).
#
# Usage: scripts/build-android.sh [arm64|x86_64]
set -euo pipefail

TARGET="${1:-arm64}"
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

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$APP_DIR/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "==> Building icrawler_core AAR for $ABI"
cd "$REPO_ROOT"
PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m droidpy bind -p examples/icrawler_core --abis "$ABI"

echo "==> Copying AAR into the local Expo module"
mkdir -p "$APP_DIR/modules/icrawler/android/libs"
cp "$REPO_ROOT/examples/icrawler_core/dist/icrawler_core-0.1.0-android.aar" \
   "$APP_DIR/modules/icrawler/android/libs/"

echo "==> Installing JS dependencies with yarn"
cd "$APP_DIR"
yarn install --frozen-lockfile

echo "==> Generating the Android project"
yarn expo prebuild --platform android --no-install

echo "==> Building PicPocket APK for $ABI"
cd "$APP_DIR/android"
./gradlew :app:assembleRelease \
  -PreactNativeArchitectures="$ABI" \
  -Dorg.gradle.jvmargs="-Xmx1536m -XX:MaxMetaspaceSize=512m -Dfile.encoding=UTF-8" \
  -Dkotlin.daemon.jvmargs="-Xmx768m -XX:MaxMetaspaceSize=384m" \
  --no-daemon --console=plain

APK="$APP_DIR/android/app/build/outputs/apk/release/app-release.apk"
echo "APK: $APK"

mkdir -p "$APP_DIR/dist"
cp "$APK" "$APP_DIR/dist/app-release.apk"
PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m droidpy checksums \
  "$REPO_ROOT/examples/icrawler_core/dist/icrawler_core-0.1.0-android.aar" \
  "$APP_DIR/dist/app-release.apk" \
  -o "$APP_DIR/dist/SHA256SUMS"
echo "Checksums: $APP_DIR/dist/SHA256SUMS"
