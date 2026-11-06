#!/usr/bin/env python3
"""Flash APP partition via PID 1442 (true dload mode).

Usage:
  python3 flash_app.py [path/to/APP.bin]

Default: firmware/hilink_22298/parts/06-005a0000-APP.bin
Partition: app  flash_code=0x5A0000
"""
from __future__ import annotations
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from flash_1442_recovery import flash_blob  # noqa: E402
from balong_usb_flash import BalongUSB, ensure_hdlc  # noqa: E402

APP_CODE = 0x5A0000
DEFAULT_BIN = ROOT / "firmware" / "hilink_22298" / "parts" / "06-005a0000-APP.bin"


def wait_1442(timeout: float = 120) -> bool:
    import ctypes.util, usb.core, usb.backend.libusb1
    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    t0 = time.time()
    while time.time() - t0 < timeout:
        pids = [d.idProduct for d in (usb.core.find(find_all=True, idVendor=0x12D1, backend=be) or [])]
        print(f"\r  usb: {[f'{p:04x}' for p in pids] or 'NONE'}  ", end="", flush=True)
        if 0x1442 in pids:
            print()
            return True
        time.sleep(1)
    print()
    return False


def main() -> int:
    bin_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_BIN
    if not bin_path.exists():
        print(f"ERROR: {bin_path} not found")
        return 1

    data = bin_path.read_bytes()
    print(f"[+] Loaded {bin_path.name}: {len(data):,} bytes")
    print(f"[*] Waiting for 12d1:1442...")

    if not wait_1442(120):
        print("TIMEOUT: device did not enumerate as 1442")
        return 1

    time.sleep(0.5)
    print("[*] Connecting to 1442 dload interface...")
    dev = BalongUSB(pid=0x1442, iface=0, eo=0x01, ei=0x81)
    try:
        ensure_hdlc(dev)
        print(f"[*] Flashing app: code={APP_CODE:#010x}  size={len(data):,}")
        ok = flash_blob(dev, "app", APP_CODE, data)
        if not ok:
            print("FAILED")
            return 2
        # no reset here — caller chains with flash_webui.py or sends reset after
        print("[+] APP flashed OK. Now run flash_webui.py (or reboot).")
        return 0
    finally:
        dev.close()


if __name__ == "__main__":
    raise SystemExit(main())
