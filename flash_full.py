#!/usr/bin/env python3
"""Wait for BOOT-short 1443, load usblsafe, flash full firmware (no Nvdload), reset.

Parts dir: firmware/full/parts/ — all partitions except Nvdload (U2DIAG=0 already set).
After flash: unplug, replug without BOOT short -> stick mode (PID 1506) with AT ports.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc, flash_parts, load_parts  # noqa: E402

PY = sys.executable


def wait_pid(pid: int, timeout: float = 180) -> bool:
    import ctypes.util
    import usb.backend.libusb1
    import usb.core

    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    t0 = time.time()
    while time.time() - t0 < timeout:
        pids = [d.idProduct for d in (usb.core.find(find_all=True, idVendor=0x12D1, backend=be) or [])]
        print("usb:", [f"{p:04x}" for p in pids] or "NONE", flush=True)
        if pid in pids:
            return True
        time.sleep(1)
    return False


def main() -> int:
    parts_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "firmware" / "full" / "parts"
    usblsafe = ROOT / "balong-usbdload" / "usblsafe-3372s.bin"
    parts = load_parts(parts_dir)
    print("will flash:", [(p["idx"], hex(p["code"]), p["name"], len(p["data"])) for p in parts])

    print("=== SHORT BOOT->GND and plug USB; waiting for 12d1:1443 ===", flush=True)
    if not wait_pid(0x1443, 180):
        print("timeout waiting 1443")
        return 1

    print("loading usblsafe...", flush=True)
    rc = subprocess.call([PY, str(ROOT / "balong_usb_load.py"), str(usblsafe)])
    if rc != 0:
        return rc

    print("waiting for 1c05...", flush=True)
    if not wait_pid(0x1C05, 180):
        print("timeout waiting 1c05")
        return 2
    time.sleep(1.0)

    dev = BalongUSB()
    try:
        ensure_hdlc(dev)
        ok = flash_parts(dev, parts, start_at=0, reboot=True)
    finally:
        try:
            dev.close()
        except Exception:
            pass
    if not ok:
        return 3
    print("DONE")
    print("1) Unplug")
    print("2) Plug WITHOUT BOOT short")
    print("3) Modem should come up as 12d1:1506 (stick/AT mode) — U2DIAG=0 in Nvdload")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
