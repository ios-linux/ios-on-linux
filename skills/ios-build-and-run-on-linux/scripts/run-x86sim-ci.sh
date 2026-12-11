#!/usr/bin/env bash
# Headless CI runner helper for x86sim on ubuntu-24.04.
# Usage: run-x86sim-ci.sh <path/to/App.app> <bundle_id> [fidelity=1x] [ios_build=24B8117] [out_dir=./sim-evidence]
set -euo pipefail

APP_BUNDLE="${1:?Usage: $0 <App.app> <bundle_id> [fidelity] [ios_build] [out_dir]}"
BUNDLE_ID="${2:?Usage: $0 <App.app> <bundle_id> [fidelity] [ios_build] [out_dir]}"
FIDELITY="${3:-1x}"
IOS_BUILD="${4:-24B8117}"
OUT_DIR="${5:-./sim-evidence}"

export X86SIM_DATA="${X86SIM_DATA:-/mnt/x86sim/data}"
export X86SIM_CACHE="${X86SIM_CACHE:-/mnt/x86sim/cache}"
export X86SIM_NO_AUTO_AOT="${X86SIM_NO_AUTO_AOT:-1}"
export X86SIM_APP_AOT="${X86SIM_APP_AOT:-0}"
export A64_BOOTWATCH="${A64_BOOTWATCH:-0}"
export A64_DROP="${A64_DROP:-com.apple.PosterBoard}"

mkdir -p "$OUT_DIR/crash-reports"
DEV_NAME="ci-dev-$$"

cleanup() {
  x86sim stop "$DEV_NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

START_ARGS=("$DEV_NAME")
if [[ "${X86SIM_ENABLE_PASSKIT:-0}" == "1" ]]; then
  # x86sim takes the device name only as the first argument after `start`.
  START_ARGS=("$DEV_NAME" --passkit)
fi

x86sim device create --model "iPhone 17 Pro" --ios "$IOS_BUILD" "$DEV_NAME"
x86sim --phone "$DEV_NAME" fidelity "$FIDELITY"   # per-device setting, applied at the next boot
x86sim start "${START_ARGS[@]}" > "$OUT_DIR/sim-boot.log" 2>&1
x86sim --phone "$DEV_NAME" wait home 600
x86sim --phone "$DEV_NAME" install "$APP_BUNDLE"
x86sim --phone "$DEV_NAME" launch "$BUNDLE_ID" > "$OUT_DIR/app-launch.log" 2>&1
sleep 5
x86sim --phone "$DEV_NAME" screenshot "$OUT_DIR/app-launch.png"
x86sim --phone "$DEV_NAME" logs "$BUNDLE_ID" --lines 2000 > "$OUT_DIR/os_log.txt" 2>&1 || true
find "$X86SIM_DATA" \( -name '*.ips' -o -name '*.crash' \) -exec cp -f {} "$OUT_DIR/crash-reports/" \; 2>/dev/null || true

echo "x86sim CI run complete. Evidence saved to $OUT_DIR"
