#!/usr/bin/env python3
"""From 1442 (HiLink ptable): flash Nvdload.orig (U2DIAG=0x114) to nvdload slot.
Fixes modem stuck in 1442 boot loop.

sudo python3 fix_nv_1442.py
"""
import struct, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc  # noqa: E402
from flash_1442_recovery import flash_blob  # noqa: E402

# HiLink ptable: code 0x070000 = Nvdload
NVDLOAD_CODE = 0x070000
NVDLOAD_BIN = ROOT / "firmware" / "hilink_22298" / "parts" / "09-00070000-Nvdload.bin"


def wait_pid(pid, timeout=30):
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
    data = NVDLOAD_BIN.read_bytes()
    magic = data[:4]
    u2diag = struct.unpack_from("<I", data, 0x6C)[0]
    print(f"[*] {NVDLOAD_BIN.name}: {len(data):,} bytes  magic={magic!r}  U2DIAG={u2diag:#x}")
    if magic != b"nv\x00\x00":
        print(f"ERROR: bad NV magic {magic!r}")
        return 1
    if u2diag != 0x114:
        print(f"WARNING: U2DIAG={u2diag:#x} (expected 0x114)")

    print("[*] Waiting for 12d1:1442...")
    if not wait_pid(0x1442, 30):
        print("ERROR: 1442 not found")
        return 1

    time.sleep(0.5)
    dev = BalongUSB(pid=0x1442, iface=0, eo=0x01, ei=0x81)
    try:
        ensure_hdlc(dev)
        print(f"[*] Flashing Nvdload: code={NVDLOAD_CODE:#010x}  size={len(data):,}")
        ok = flash_blob(dev, "nvdload", NVDLOAD_CODE, data)
        if not ok:
            print("FAILED")
            return 2
        print("[+] Nvdload flashed OK (U2DIAG=0x114)")
        dev.send_cmd(b"\x0a", listen=0.5)
        print("[+] Reset sent. Unplug+replug → expect 12d1:1f01 → switch → 14dc")
        return 0
    finally:
        dev.close()


if __name__ == "__main__":
    raise SystemExit(main())
