#!/usr/bin/env bash
# Builds one example app for a single ABI, installs it, launches it, and
# verifies that its embedded Python core starts. ReadLater additionally taps
# "Offline sample" and waits for READLATER_SAMPLE_RESULT: PASS.
#
# Usage:
#   scripts/ci-app-smoke.sh --app readlater|pockettube|picpocket \
#     [--abi arm64-v8a|x86_64] [--serial SERIAL] [--skip-build] \
#     [--timeout SECONDS]
#
# With --skip-build the script uses the existing
# apps/<app>/dist/app-release.apk built for the selected ABI.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
LOG_DIR="${CI_SMOKE_LOG_DIR:-$REPO_ROOT/build/ci-smoke}"
APP=""
ABI="x86_64"
SERIAL=""
SKIP_BUILD=0
TIMEOUT=300
ADB="${ADB:-adb}"

usage() {
  sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --app) APP="$2"; shift 2 ;;
    --abi) ABI="$2"; shift 2 ;;
    --serial) SERIAL="$2"; shift 2 ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    --timeout) TIMEOUT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option '$1'" >&2; usage >&2; exit 2 ;;
  esac
done

case "$APP" in
  readlater)
    PACKAGE="io.github.intersetwq.droidpy.readlater"
    APK="$REPO_ROOT/apps/readlater/dist/app-release.apk"
    ;;
  pockettube)
    PACKAGE="io.github.intersetwq.pockettube"
    APK="$REPO_ROOT/apps/pockettube/dist/app-release.apk"
    ;;
  picpocket)
    PACKAGE="io.github.intersetwq.picpocket"
    APK="$REPO_ROOT/apps/picpocket/dist/app-release.apk"
    ;;
  *)
    echo "error: --app must be readlater, pockettube or picpocket" >&2
    exit 2
    ;;
esac

case "$ABI" in
  arm64-v8a) TARGET="arm64" ;;
  x86_64) TARGET="x86_64" ;;
  *)
    echo "error: unsupported ABI '$ABI' (use arm64-v8a or x86_64)" >&2
    exit 2
    ;;
esac

if ! command -v "$ADB" >/dev/null 2>&1; then
  for sdk in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}"; do
    if [ -n "$sdk" ] && [ -x "$sdk/platform-tools/adb" ]; then
      ADB="$sdk/platform-tools/adb"
      break
    fi
  done
fi
if ! command -v "$ADB" >/dev/null 2>&1; then
  echo "error: adb not found; add platform-tools to PATH or set ADB" >&2
  exit 2
fi
if [ -z "$SERIAL" ]; then
  SERIAL="$("$ADB" devices | awk 'NR > 1 && $2 == "device" { print $1; exit }')"
fi
if [ -z "$SERIAL" ]; then
  echo "error: no authorized adb device/emulator; pass --serial" >&2
  exit 2
fi
if ! "$ADB" -s "$SERIAL" get-state >/dev/null 2>&1; then
  echo "error: device '$SERIAL' is not available in adb" >&2
  exit 2
fi

mkdir -p "$LOG_DIR"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/droidpy-app-smoke.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT
LOG_FILE="$LOG_DIR/app-smoke-$APP-$ABI.log"

if [ "$SKIP_BUILD" != "1" ]; then
  export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"
  echo "==> Building $APP ($ABI)"
  if [ "$APP" = "readlater" ]; then
    "$REPO_ROOT/apps/readlater/scripts/build-android.sh" "$TARGET" release
  else
    "$REPO_ROOT/apps/$APP/scripts/build-android.sh" "$TARGET"
  fi
fi
if [ ! -f "$APK" ]; then
  echo "error: APK not found: $APK (run without --skip-build first)" >&2
  exit 1
fi

echo "==> Installing $APP on $SERIAL"
"$ADB" -s "$SERIAL" install -r "$APK" >/dev/null
"$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE" >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL" shell pm clear "$PACKAGE" >/dev/null
"$ADB" -s "$SERIAL" logcat -c >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL" shell am start -n "$PACKAGE/.MainActivity" >/dev/null

wait_for_log() {
  local tag="$1" pattern="$2" deadline=$((SECONDS + TIMEOUT))
  while [ "$SECONDS" -lt "$deadline" ]; do
    "$ADB" -s "$SERIAL" logcat -d -v threadtime -s DroidpyBridge:I "$tag":I >"$LOG_FILE" 2>/dev/null || true
    if grep -qE "$pattern" "$LOG_FILE"; then
      return 0
    fi
    sleep 2
  done
  echo "error: $APP timed out waiting for /$pattern/" >&2
  tail -n 30 "$LOG_FILE" >&2 || true
  return 1
}

case "$APP" in
  readlater)
    wait_for_log ReadLater "Python runtime started"
    tap_output=""
    for _attempt in 1 2 3 4 5; do
      if "$ADB" -s "$SERIAL" shell uiautomator dump /sdcard/droidpy-smoke-ui.xml >/dev/null 2>&1; then
        "$ADB" -s "$SERIAL" exec-out cat /sdcard/droidpy-smoke-ui.xml > "$TMP_DIR/ui.xml"
        tap_output="$("$PYTHON_BIN" - "$TMP_DIR/ui.xml" <<'PY'
import re
import sys
import xml.etree.ElementTree as ET

try:
    root = ET.parse(sys.argv[1]).getroot()
except Exception:
    raise SystemExit(0)
for node in root.iter("node"):
    if node.attrib.get("text") == "Offline sample" or node.attrib.get("content-desc") == "Offline sample":
        bounds = node.attrib.get("bounds", "")
        values = [int(value) for value in re.findall(r"\d+", bounds)]
        if len(values) == 4:
            print((values[0] + values[2]) // 2, (values[1] + values[3]) // 2)
            raise SystemExit(0)
PY
)"
        if [ -n "$tap_output" ]; then
          break
        fi
      fi
      sleep 2
    done
    if [ -z "$tap_output" ]; then
      echo "error: could not locate the Offline sample button on $SERIAL" >&2
      tail -n 30 "$LOG_FILE" >&2 || true
      exit 1
    fi
    read -r TAP_X TAP_Y <<<"$tap_output"
    "$ADB" -s "$SERIAL" shell input -d 0 tap "$TAP_X" "$TAP_Y"
    wait_for_log ReadLater "READLATER_SAMPLE_RESULT: (PASS|FAIL)"
    if ! grep -q "READLATER_SAMPLE_RESULT: PASS" "$LOG_FILE"; then
      echo "error: ReadLater offline sample failed" >&2
      tail -n 30 "$LOG_FILE" >&2 || true
      exit 1
    fi
    ;;
  pockettube|picpocket)
    wait_for_log DroidpyBridge "Python initialized"
    if ! grep -q "payload id=" "$LOG_FILE" || ! grep -q "Python initialized" "$LOG_FILE"; then
      echo "error: $APP core did not initialize" >&2
      tail -n 30 "$LOG_FILE" >&2 || true
      exit 1
    fi
    sleep 2
    if [ -z "$("$ADB" -s "$SERIAL" shell pidof "$PACKAGE" 2>/dev/null | tr -d '\r')" ]; then
      echo "error: $APP process is not running after core initialization" >&2
      tail -n 30 "$LOG_FILE" >&2 || true
      exit 1
    fi
    ;;
esac

echo "APP_SMOKE_RESULT: PASS app=$APP abi=$ABI serial=$SERIAL"
