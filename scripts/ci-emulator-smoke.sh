#!/usr/bin/env bash
# Builds hello_core and the Android consumer app for one ABI, runs the consumer
# smoke test on an emulator or connected physical device, and checks logcat for
# PYMOBILE_TEST_RESULT: PASS.
#
# Used by .github/workflows/emulator-smoke.yml and device-smoke.yml, but also
# runs locally:
#   scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64
#   scripts/ci-emulator-smoke.sh --serial emulator-5554 --skip-build
#   scripts/ci-emulator-smoke.sh --serial ADAD6R2805004487 --abi arm64-v8a --skip-build
#
# Options:
#   --abi ABI          arm64-v8a | x86_64 (default: x86_64)
#   --serial SERIAL    Use an already running device/emulator (adb serial).
#   --avd NAME         Boot this AVD headless when no emulator is running.
#   --skip-build       Reuse the existing AAR and consumer debug APK.
#   --keep-running     Leave an emulator started by this script running.
#   --timeout SECONDS  Maximum wait for boot (default: 300).
#   --result-timeout SECONDS  Maximum wait for the PASS/FAIL log line (default: 120).
#   -h, --help         Show this help.
#
# Environment: PYTHON_BIN (default: python3), ADB, ANDROID_HOME, ANDROID_SDK_ROOT,
# CI_SMOKE_LOG_DIR (default: <repo>/build/ci-smoke).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
LOG_DIR="${CI_SMOKE_LOG_DIR:-$REPO_ROOT/build/ci-smoke}"
APP_ID="io.github.intersetwq.pymobile.consumer"
ACTIVITY="$APP_ID/.MainActivity"
ABI="x86_64"
SERIAL=""
AVD_NAME=""
SKIP_BUILD=0
KEEP_RUNNING=0
BOOT_TIMEOUT=300
RESULT_TIMEOUT=120
STARTED_EMULATOR=0
EMULATOR_PID=""
SERIAL_CHOSEN=""

usage() {
  sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --abi)
      [ "$#" -ge 2 ] || { echo "error: --abi needs a value" >&2; exit 2; }
      ABI="$2"
      shift 2
      ;;
    --abi=*)
      ABI="${1#*=}"
      shift
      ;;
    --serial)
      [ "$#" -ge 2 ] || { echo "error: --serial needs a value" >&2; exit 2; }
      SERIAL="$2"
      shift 2
      ;;
    --serial=*)
      SERIAL="${1#*=}"
      shift
      ;;
    --avd)
      [ "$#" -ge 2 ] || { echo "error: --avd needs a value" >&2; exit 2; }
      AVD_NAME="$2"
      shift 2
      ;;
    --avd=*)
      AVD_NAME="${1#*=}"
      shift
      ;;
    --skip-build)
      SKIP_BUILD=1
      shift
      ;;
    --keep-running)
      KEEP_RUNNING=1
      shift
      ;;
    --timeout)
      [ "$#" -ge 2 ] || { echo "error: --timeout needs a value" >&2; exit 2; }
      BOOT_TIMEOUT="$2"
      shift 2
      ;;
    --timeout=*)
      BOOT_TIMEOUT="${1#*=}"
      shift
      ;;
    --result-timeout)
      [ "$#" -ge 2 ] || { echo "error: --result-timeout needs a value" >&2; exit 2; }
      RESULT_TIMEOUT="$2"
      shift 2
      ;;
    --result-timeout=*)
      RESULT_TIMEOUT="${1#*=}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown option '$1'" >&2
      usage >&2
      exit 2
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

mkdir -p "$LOG_DIR"

find_sdk() {
  local candidate line
  for candidate in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}"; do
    if [ -n "$candidate" ] && [ -d "$candidate" ]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  local local_props="$REPO_ROOT/tests/android-consumer/local.properties"
  if [ -f "$local_props" ]; then
    line="$(grep -E '^sdk\.dir=' "$local_props" | tail -1 | cut -d= -f2- || true)"
    if [ -n "$line" ] && [ -d "$line" ]; then
      printf '%s\n' "$line"
      return 0
    fi
  fi
  return 1
}

SDK_DIR="$(find_sdk || true)"
if [ -n "$SDK_DIR" ]; then
  export ANDROID_HOME="$SDK_DIR"
  export ANDROID_SDK_ROOT="$SDK_DIR"
fi

ADB="${ADB:-}"
if [ -z "$ADB" ]; then
  if command -v adb >/dev/null 2>&1; then
    ADB="$(command -v adb)"
  elif [ -n "$SDK_DIR" ] && [ -x "$SDK_DIR/platform-tools/adb" ]; then
    ADB="$SDK_DIR/platform-tools/adb"
  fi
fi
if [ -z "$ADB" ] || [ ! -x "$ADB" ]; then
  echo "error: adb not found. Add platform-tools to PATH or set ADB." >&2
  exit 2
fi

EMULATOR_BIN="${EMULATOR:-}"
if [ -z "$EMULATOR_BIN" ]; then
  if [ -n "$SDK_DIR" ] && [ -x "$SDK_DIR/emulator/emulator" ]; then
    EMULATOR_BIN="$SDK_DIR/emulator/emulator"
  elif command -v emulator >/dev/null 2>&1; then
    EMULATOR_BIN="$(command -v emulator)"
  fi
fi

all_emulators() {
  "$ADB" devices | awk 'NR > 1 && $1 ~ /^emulator-/ { print $1 }'
}

online_emulators() {
  "$ADB" devices | awk 'NR > 1 && $2 == "device" && $1 ~ /^emulator-/ { print $1 }'
}

boot_completed() {
  local serial="$1" booted anim
  booted="$("$ADB" -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
  anim="$("$ADB" -s "$serial" shell getprop init.svc.bootanim 2>/dev/null | tr -d '\r' || true)"
  [ "$booted" = "1" ] && [ "$anim" != "running" ]
}

wait_for_boot() {
  local serial="$1" deadline=$((SECONDS + BOOT_TIMEOUT))
  "$ADB" -s "$serial" wait-for-device >/dev/null 2>&1 || true
  while [ "$SECONDS" -lt "$deadline" ]; do
    if boot_completed "$serial"; then
      return 0
    fi
    sleep 2
  done
  return 1
}

cleanup() {
  local status=$?
  if [ "$STARTED_EMULATOR" = "1" ] && [ "$KEEP_RUNNING" != "1" ] && [ -n "$SERIAL_CHOSEN" ]; then
    echo "==> Stopping emulator $SERIAL_CHOSEN"
    "$ADB" -s "$SERIAL_CHOSEN" emu kill >/dev/null 2>&1 || true
    if [ -n "$EMULATOR_PID" ]; then
      local i
      for i in $(seq 1 20); do
        if ! kill -0 "$EMULATOR_PID" 2>/dev/null; then
          break
        fi
        sleep 0.5
      done
      kill "$EMULATOR_PID" >/dev/null 2>&1 || true
    fi
  fi
  exit "$status"
}
trap cleanup EXIT

start_emulator() {
  local avd="$1" before after candidate deadline
  if [ -z "$EMULATOR_BIN" ] || [ ! -x "$EMULATOR_BIN" ]; then
    echo "error: emulator binary not found; set EMULATOR or ANDROID_HOME." >&2
    exit 2
  fi
  before="$(all_emulators)"
  echo "==> Booting AVD $avd (headless, log: $LOG_DIR/emulator.log)"
  "$EMULATOR_BIN" -avd "$avd" \
    -no-window -no-audio -no-boot-anim \
    -gpu swiftshader_indirect \
    -no-snapshot-load -no-snapshot-save \
    >"$LOG_DIR/emulator.log" 2>&1 &
  EMULATOR_PID=$!
  deadline=$((SECONDS + 120))
  while [ "$SECONDS" -lt "$deadline" ]; do
    after="$(all_emulators)"
    for candidate in $after; do
      if ! printf '%s\n' "$before" | grep -qx "$candidate"; then
        SERIAL_CHOSEN="$candidate"
        break 2
      fi
    done
    if ! kill -0 "$EMULATOR_PID" 2>/dev/null; then
      echo "error: emulator exited early; last lines of $LOG_DIR/emulator.log:" >&2
      tail -n 20 "$LOG_DIR/emulator.log" >&2 || true
      exit 1
    fi
    sleep 1
  done
  if [ -z "$SERIAL_CHOSEN" ]; then
    echo "error: no emulator appeared in 'adb devices' within 120s." >&2
    tail -n 20 "$LOG_DIR/emulator.log" >&2 || true
    exit 1
  fi
  STARTED_EMULATOR=1
  echo "==> Waiting for $SERIAL_CHOSEN to finish booting (timeout ${BOOT_TIMEOUT}s)"
  if ! wait_for_boot "$SERIAL_CHOSEN"; then
    echo "error: $SERIAL_CHOSEN did not finish booting within ${BOOT_TIMEOUT}s." >&2
    exit 1
  fi
}

# Pick or start the device before spending time on builds.
if [ -n "$SERIAL" ]; then
  if ! "$ADB" -s "$SERIAL" get-state >/dev/null 2>&1; then
    echo "error: device '$SERIAL' is not available in adb." >&2
    exit 1
  fi
  SERIAL_CHOSEN="$SERIAL"
  if ! wait_for_boot "$SERIAL_CHOSEN"; then
    echo "error: $SERIAL_CHOSEN did not finish booting within ${BOOT_TIMEOUT}s." >&2
    exit 1
  fi
elif [ -n "$AVD_NAME" ]; then
  start_emulator "$AVD_NAME"
else
  mapfile -t RUNNING_EMULATORS < <(online_emulators)
  if [ "${#RUNNING_EMULATORS[@]}" -eq 1 ]; then
    SERIAL_CHOSEN="${RUNNING_EMULATORS[0]}"
    if ! wait_for_boot "$SERIAL_CHOSEN"; then
      echo "error: $SERIAL_CHOSEN did not finish booting within ${BOOT_TIMEOUT}s." >&2
      exit 1
    fi
  elif [ "${#RUNNING_EMULATORS[@]}" -gt 1 ]; then
    echo "error: several emulators are running (${RUNNING_EMULATORS[*]}); pass --serial." >&2
    exit 2
  else
    echo "error: no running emulator found; pass --avd NAME to boot one, or --serial." >&2
    exit 2
  fi
fi
echo "==> Target device: $SERIAL_CHOSEN (ABI: $ABI)"

if [ "$SKIP_BUILD" != "1" ]; then
  echo "==> Building hello_core AAR for $ABI"
  (
    cd "$REPO_ROOT"
    PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" \
      "$PYTHON_BIN" -m pymobile bind -p examples/hello_core --abis "$ABI"
  )
  echo "==> Copying AAR into the consumer app"
  mkdir -p "$REPO_ROOT/tests/android-consumer/app/libs"
  shopt -s nullglob
  AAR_CANDIDATES=("$REPO_ROOT"/examples/hello_core/dist/hello_core-*-android.aar)
  shopt -u nullglob
  if [ "${#AAR_CANDIDATES[@]}" -eq 0 ]; then
    echo "error: no hello_core AAR found under examples/hello_core/dist." >&2
    exit 1
  fi
  AAR_SRC="$(ls -1t "${AAR_CANDIDATES[@]}" | head -n 1)"
  cp "$AAR_SRC" "$REPO_ROOT/tests/android-consumer/app/libs/"
  echo "==> Building consumer debug APK for $ABI"
  (
    cd "$REPO_ROOT/tests/android-consumer"
    ./gradlew :app:assembleDebug -Pabi="$ABI" --no-daemon --console=plain
  )
fi

APK="$REPO_ROOT/tests/android-consumer/app/build/outputs/apk/debug/app-debug.apk"
if [ ! -f "$APK" ]; then
  echo "error: consumer APK not found at $APK (run without --skip-build first)." >&2
  exit 1
fi
if command -v unzip >/dev/null 2>&1; then
  unzip -l "$APK" >"$LOG_DIR/apk-contents.txt"
  if ! grep -q "lib/$ABI/" "$LOG_DIR/apk-contents.txt"; then
    echo "error: $APK does not contain native libraries for $ABI; rebuild with -Pabi=$ABI." >&2
    exit 1
  fi
fi

echo "==> Installing $APK"
"$ADB" -s "$SERIAL_CHOSEN" install -r "$APK" >/dev/null
"$ADB" -s "$SERIAL_CHOSEN" logcat -c >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL_CHOSEN" shell am force-stop "$APP_ID" >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL_CHOSEN" shell am start -n "$ACTIVITY" >/dev/null

LOGCAT_FILE="$LOG_DIR/logcat.txt"
RESULT=""
DEADLINE=$((SECONDS + RESULT_TIMEOUT))
while [ "$SECONDS" -lt "$DEADLINE" ]; do
  "$ADB" -s "$SERIAL_CHOSEN" logcat -d \
    -s PymobileDemo:V python.stdout:V python.stderr:V >"$LOGCAT_FILE" 2>/dev/null || true
  if grep -q "PYMOBILE_TEST_RESULT: PASS" "$LOGCAT_FILE"; then
    RESULT="PASS"
    break
  fi
  if grep -q "PYMOBILE_TEST_RESULT: FAIL" "$LOGCAT_FILE"; then
    RESULT="FAIL"
    break
  fi
  sleep 2
done

if [ "$RESULT" = "PASS" ]; then
  echo "==> Smoke test PASSED on $SERIAL_CHOSEN"
  grep -E "PymobileDemo|python" "$LOGCAT_FILE" | tail -n 12 || true
  exit 0
fi

echo "error: smoke test did not report PASS on $SERIAL_CHOSEN (result=${RESULT:-timeout})." >&2
grep -E "PymobileDemo|python" "$LOGCAT_FILE" | tail -n 30 >&2 || true
"$ADB" -s "$SERIAL_CHOSEN" logcat -d >"$LOG_DIR/full-logcat.txt" 2>/dev/null || true
"$ADB" -s "$SERIAL_CHOSEN" exec-out screencap -p >"$LOG_DIR/failure.png" 2>/dev/null || true
echo "Diagnostics: $LOGCAT_FILE, $LOG_DIR/full-logcat.txt, $LOG_DIR/failure.png" >&2
exit 1
