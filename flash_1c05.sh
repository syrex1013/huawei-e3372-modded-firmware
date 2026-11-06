#!/usr/bin/env bash
# Flash Balong firmware while stick is in 12d1:1c05 download mode.
#
# Usage (preferred, macOS-compatible):
#   ./e3372_re/flash_1c05.sh <parts_dir>   [-- extra balong_usb_flash args]
#
# Usage (Linux only, PTY bridge):
#   ./e3372_re/flash_1c05.sh <firmware.bin|exe|zip> [-- extra balong_flash args]
#
# Parts dirs for this device:
#   e3372_re/firmware/basic/parts      -- base M_AT firmware (flash first)
#   e3372_re/firmware/webui_mod/parts  -- patched WebUI (flash second, optional)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
ARG="${1:-}"
shift || true
[[ -n "$ARG" ]] || {
  echo "usage: $0 <parts_dir | firmware.bin|exe|zip> [args...]"
  echo "  parts_dir  -- libusb direct (macOS + Linux)"
  echo "  firmware   -- PTY bridge via balong_flash (Linux only)"
  exit 2
}

if [[ -d "$ARG" ]]; then
  # pre-extracted parts directory: use balong_usb_flash.py (no PTY, macOS-safe)
  exec python3 "$ROOT/balong_usb_flash.py" "$ARG" "$@"
fi

# firmware package file: fall back to PTY bridge + balong_flash (Linux only)
[[ -f "$ARG" ]] || { echo "not found: $ARG"; exit 2; }
FLASH="$ROOT/balongflash/balong_flash"
BRIDGE="$ROOT/usb_pty_bridge.py"
[[ -x "$FLASH" ]] || {
  echo "missing $FLASH -- on macOS extract parts first and pass a parts_dir" >&2
  exit 2
}

echo "target firmware: $ARG"
pkill -f usb_pty_bridge.py 2>/dev/null || true
sleep 0.3
rm -f /tmp/e3372_pty /tmp/e3372_bridge.pid
python3 "$BRIDGE" --pty-file /tmp/e3372_pty --pid-file /tmp/e3372_bridge.pid >/tmp/e3372_bridge.log 2>&1 &
BPID=$!
sleep 0.8
if [[ ! -s /tmp/e3372_pty ]]; then
  echo "bridge failed to create PTY; log:" >&2
  cat /tmp/e3372_bridge.log >&2 || true
  kill "$BPID" 2>/dev/null || true
  exit 1
fi
PTY="$(tr -d '\n' </tmp/e3372_pty)"
echo "PTY=$PTY bridge_pid=$BPID"
# -gd: disable autodetection of digital signature (common for these packs)
set -x
"$FLASH" -p "$PTY" -gd "$@" "$ARG"
rc=$?
set +x
pkill -f usb_pty_bridge.py 2>/dev/null || true
exit "$rc"
