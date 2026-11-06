#!/usr/bin/env python3
"""From 1c05 AT mode: send AT^GODLOAD -> 1442 -> flash APP + WEBUI.

Run with sudo: sudo python3 godload_1c05.py
"""
from __future__ import annotations
import sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc  # noqa: E402
from flash_1442_recovery import flash_blob  # noqa: E402

APP_BIN  = ROOT / "firmware" / "hilink_22298" / "parts" / "06-005a0000-APP.bin"
WEBUI_BIN = ROOT / "firmware" / "webui_mod" / "Update_WEBUI_patched.bin"
APP_CODE  = 0x5A0000
WEBUI_CODE = 0x5B0000


def wait_pid(pid, timeout=60):
    import ctypes.util, usb.core, usb.backend.libusb1
    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    t0 = time.time()
    while time.time() - t0 < timeout:
        pids = [d.idProduct for d in (usb.core.find(find_all=True, idVendor=0x12D1, backend=be) or [])]
        print(f"\r  usb: {[f'{p:04x}' for p in pids]}  ", end="", flush=True)
        if pid in pids:
            print()
            return True
        time.sleep(1)
    print()
    return False


def main() -> int:
    print("[*] Waiting for 12d1:1c05...")
    if not wait_pid(0x1C05, 30):
        print("ERROR: 1c05 not found")
        return 1

    time.sleep(0.5)
    print("[*] Connecting to 1c05 (iface=2, out=0x03, in=0x83)...")
    dev = BalongUSB(pid=0x1C05, iface=2, eo=0x03, ei=0x83)

    # Try leave HDLC first (in case modem is already in HDLC from previous run)
    print("[*] Leave HDLC (cmd 0x01)...")
    dev.send_cmd(b"\x01", listen=0.5)
    time.sleep(0.3)
    dev.drain(0.2)

    # Send AT^GODLOAD in AT mode
    print("[*] Sending AT^GODLOAD...")
    resp = dev.at("^GODLOAD", listen=1.5)
    print(f"    resp: {resp!r}")
    dev.close()

    print("[*] Waiting for 12d1:1442...")
    if not wait_pid(0x1442, 30):
        print("ERROR: 1442 not seen — try unplugging and replugging modem first")
        return 1

    time.sleep(0.5)
    print("[*] Flashing APP...")
    app_data = APP_BIN.read_bytes()
    print(f"    {APP_BIN.name}: {len(app_data):,} bytes  code={APP_CODE:#010x}")
    dev2 = BalongUSB(pid=0x1442, iface=0, eo=0x01, ei=0x81)
    try:
        ensure_hdlc(dev2)
        ok = flash_blob(dev2, "app", APP_CODE, app_data)
        if not ok:
            print("APP FLASH FAILED")
            return 2
        print("[+] APP flashed OK")

        print("[*] Flashing WEBUI...")
        webui_data = WEBUI_BIN.read_bytes()
        print(f"    {WEBUI_BIN.name}: {len(webui_data):,} bytes  code={WEBUI_CODE:#010x}")
        ok = flash_blob(dev2, "webui", WEBUI_CODE, webui_data)
        if not ok:
            print("WEBUI FLASH FAILED")
            return 3
        print("[+] WEBUI flashed OK")

        # Reset
        dev2.send_cmd(b"\x0a", listen=0.5)
        print("[+] Reset sent.")
        print("[+] Unplug, replug (no BOOT short). Expect 12d1:14dc, http://192.168.8.1")
        print("[+] Engineering panel: http://192.168.8.1/html/engineering.html")
        return 0
    finally:
        dev2.close()


if __name__ == "__main__":
    raise SystemExit(main())
