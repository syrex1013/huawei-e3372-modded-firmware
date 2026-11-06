#!/usr/bin/env python3
"""Flash WEBUI partition via PID 1442 (AT^GODLOAD true dload mode).

Usage:
  1. Authenticate via HTTP and trigger AT^GODLOAD:
       python3 at_engineering.py at "AT^GODLOAD"
     OR via serial, send: AT^GODLOAD<CR>
  2. Wait for device to re-enumerate as 12d1:1442
  3. Run this script:
       python3 flash_webui.py [path/to/Update_WEBUI_patched.bin]

Partition: webui  id=0x111  flash_code=0x5B0000  phys=0x03100000  size=0xF00000
"""
from __future__ import annotations
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from flash_1442_recovery import flash_blob  # noqa: E402
from balong_usb_flash import BalongUSB, ensure_hdlc  # noqa: E402

WEBUI_CODE = 0x5B0000
DEFAULT_BIN = ROOT / "firmware" / "webui_mod" / "Update_WEBUI_patched.bin"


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
    print(f"[*] Waiting for 12d1:1442 (send AT^GODLOAD first)...")

    if not wait_1442(120):
        print("TIMEOUT: device did not enumerate as 1442")
        return 1

    time.sleep(0.5)
    print("[*] Connecting to 1442 dload interface...")
    dev = BalongUSB(pid=0x1442, iface=0, eo=0x01, ei=0x81)
    try:
        ensure_hdlc(dev)
        print(f"[*] Flashing webui: code={WEBUI_CODE:#010x}  size={len(data):,}")
        ok = flash_blob(dev, "webui", WEBUI_CODE, data)
        if not ok:
            print("FAILED")
            return 2
        # Send reset
        dev.send_cmd(b"\x0a", listen=0.5)
        print("[+] Done. Unplug, replug. Expect 12d1:14dc, UI at http://192.168.8.1")
        print("[+] Engineering panel: http://192.168.8.1/html/engineering.html")
        return 0
    finally:
        dev.close()


if __name__ == "__main__":
    raise SystemExit(main())
