#!/usr/bin/env bash
# Record cold/warm startup timings for an installed droidpy app by parsing
# DroidpyBridge logcat lines. Prints one JSON object per run (cold first, then
# warm runs). The device/emulator must be attached and authorized.
#
# Usage:
#   scripts/benchmark-app-startup.sh --apk app-release.apk \
#     --package io.example.app --activity .MainActivity \
#     --serial SERIAL [--ready-tag ReadLater --ready-marker "Python runtime started"] \
#     [--warm-runs 3] [--timeout 300]
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-python3}"
APK=""
PACKAGE=""
ACTIVITY=".MainActivity"
SERIAL=""
READY_TAG=""
READY_MARKER=""
WARM_RUNS=1
TIMEOUT=300
ADB="${ADB:-adb}"

usage() {
  sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --apk) APK="$2"; shift 2 ;;
    --package) PACKAGE="$2"; shift 2 ;;
    --activity) ACTIVITY="$2"; shift 2 ;;
    --serial) SERIAL="$2"; shift 2 ;;
    --ready-tag) READY_TAG="$2"; shift 2 ;;
    --ready-marker) READY_MARKER="$2"; shift 2 ;;
    --warm-runs) WARM_RUNS="$2"; shift 2 ;;
    --timeout) TIMEOUT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option '$1'" >&2; usage >&2; exit 2 ;;
  esac
done

if [ -z "$APK" ] || [ -z "$PACKAGE" ]; then
  echo "error: --apk and --package are required" >&2
  usage >&2
  exit 2
fi
if [ ! -f "$APK" ]; then
  echo "error: APK not found: $APK" >&2
  exit 2
fi
if ! command -v "$ADB" >/dev/null 2>&1 && [ -z "${ANDROID_HOME:-}${ANDROID_SDK_ROOT:-}" ]; then
  echo "error: adb not found; add platform-tools to PATH or set ADB" >&2
  exit 2
fi
if ! command -v "$ADB" >/dev/null 2>&1; then
  for sdk in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}"; do
    if [ -n "$sdk" ] && [ -x "$sdk/platform-tools/adb" ]; then
      ADB="$sdk/platform-tools/adb"
      break
    fi
  done
fi
if [ -z "$SERIAL" ]; then
  SERIAL="$("$ADB" devices | awk 'NR > 1 && $2 == "device" { print $1; exit }')"
fi
if [ -z "$SERIAL" ]; then
  echo "error: no authorized adb device/emulator; pass --serial" >&2
  exit 2
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/droidpy-bench.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "==> Installing $APK on $SERIAL" >&2
"$ADB" -s "$SERIAL" install -r "$APK" >/dev/null

parse_log() {
  local mode="$1" log="$2"
  "$PYTHON_BIN" - "$mode" "$log" "$READY_MARKER" <<'PY'
import json
import re
import sys
from pathlib import Path

mode, log_path, ready_marker = sys.argv[1:4]
payload_re = re.compile(
    r"DroidpyBridge: payload id=(\S+) reused=(true|false) repaired=(true|false) totalMs=(\d+)"
)
init_re = re.compile(
    r"DroidpyBridge: Python initialized: .*?wheel_files=(\w+) wheels=(\d+) "
    r".*?native=\S+ preloaded=(\d+)"
)
extract_re = re.compile(r"site_packages=\S+ reused=(True|False) extract_ms=(\d+) bytes=(\d+)")
payload = None
init = None
ready_ts = None
for raw in Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines():
    parts = raw.split(None, 1)
    if len(parts) != 2:
        continue
    try:
        ts = float(parts[0])
    except ValueError:
        continue
    line = parts[1]
    if payload is None:
        match = payload_re.search(line)
        if match:
            payload = (ts, match)
            continue
    if init is None:
        match = init_re.search(line)
        if match:
            init = (ts, match)
            continue
    if ready_marker and ready_marker in line:
        ready_ts = ts
if payload is None or init is None:
    raise SystemExit("missing DroidpyBridge payload/Python initialized lines")
payload_ts, payload_match = payload
init_ts, init_match = init
extract = extract_re.search(Path(log_path).read_text(encoding="utf-8", errors="replace"))
result = {
    "mode": mode,
    "payload_id": payload_match.group(1),
    "payload_reused": payload_match.group(2) == "true",
    "payload_repaired": payload_match.group(3) == "true",
    "payload_total_ms": int(payload_match.group(4)),
    "python_init_ms": round((init_ts - payload_ts) * 1000),
    "wheel_files": init_match.group(1),
    "wheels": int(init_match.group(2)),
    "preloaded": int(init_match.group(3)),
    "extract_reused": extract.group(1) == "True" if extract else None,
    "extract_ms": int(extract.group(2)) if extract else None,
    "extracted_bytes": int(extract.group(3)) if extract else None,
    "ready_ms": round((ready_ts - payload_ts) * 1000) if ready_ts is not None else None,
}
print(json.dumps(result, sort_keys=True))
PY
}

run_once() {
  local mode="$1"
  local clear_data="$2"
  local log="$TMP_DIR/$1.log"
  "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE" >/dev/null 2>&1 || true
  if [ "$clear_data" = "1" ]; then
    "$ADB" -s "$SERIAL" shell pm clear "$PACKAGE" >/dev/null
  fi
  "$ADB" -s "$SERIAL" logcat -c >/dev/null 2>&1 || true
  "$ADB" -s "$SERIAL" shell am start -n "$PACKAGE/$ACTIVITY" >/dev/null
  local deadline=$((SECONDS + TIMEOUT))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if [ -n "$READY_TAG" ]; then
      "$ADB" -s "$SERIAL" logcat -d -v epoch -s DroidpyBridge:I "$READY_TAG":I >"$log" 2>/dev/null || true
    else
      "$ADB" -s "$SERIAL" logcat -d -v epoch -s DroidpyBridge:I >"$log" 2>/dev/null || true
    fi
    if grep -q "DroidpyBridge.*payload id=" "$log" && grep -q "Python initialized" "$log"; then
      if [ -z "$READY_MARKER" ] || grep -qF "$READY_MARKER" "$log"; then
        parse_log "$mode" "$log"
        return 0
      fi
    fi
    sleep 1
  done
  echo "error: timed out waiting for $mode startup (marker=${READY_MARKER:-none})" >&2
  tail -n 30 "$log" >&2 || true
  return 1
}

run_once cold 1
for index in $(seq 1 "$WARM_RUNS"); do
  run_once "warm$index" 0
done
