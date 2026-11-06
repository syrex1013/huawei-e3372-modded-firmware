#!/usr/bin/env bash
# E3372s-153 emergency bring-up on macOS (direct libusb, no PTY).
#   1) Unplug stick
#   2) Short BOOT -> GND, plug USB while held  -> host shows 12d1:1443
#   3) ./e3372_re/bringup_1443.sh
#
# Previous failure mode: PTY bridge + balong-usbdload -x 2 rejected first
# raminit data packet at 33% and wedged the boot ROM. This path uses
# e3372_re/balong_usb_load.py (libusb, no secuboot exploit).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
LOADER="${LOADER:-$ROOT/balong-usbdload/usblsafe-3372s.bin}"
WATCH_SECS="${WATCH_SECS:-180}"

echo "loader=$LOADER"
echo "waiting for 12d1:1443 (BOOT->GND) up to ${WATCH_SECS}s ..."
exec python3 "$ROOT/balong_usb_load.py" --watch "$WATCH_SECS" "$LOADER"
