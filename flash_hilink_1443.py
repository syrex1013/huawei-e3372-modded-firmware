#!/usr/bin/env python3
"""BOOT-short 1443 -> usblsafe -> 1c05: flash stock HiLink set (orig Nvdload U2DIAG=0x114, orig APP)
and zero nvimg/nvbacklte. Same loader path as flash_full.py, which earlier reached 1f01."""
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc, flash_parts, load_parts  # noqa: E402
from flash_full import wait_pid  # noqa: E402

ORIG_NAMES = {"Nvdload", "APP"}


def main() -> int:
    parts = load_parts(ROOT / "firmware" / "basic" / "parts")
    for p in parts:
        if p["name"] in ORIG_NAMES:
            p["data"] = p["path"].with_name(p["path"].name + ".orig").read_bytes()
        if p["name"] == "Nvdload":
            u2d = struct.unpack_from("<I", p["data"], 0x6C)[0]
            if p["data"][:4] != b"nv\x00\x00" or u2d != 0x114:
                print(f"ERROR: Nvdload.orig bad U2DIAG={u2d:#x}")
                return 1
    nvd = next(p["data"] for p in parts if p["name"] == "Nvdload")
    parts = [
        {"idx": 90, "code": 0x100000, "name": "nvimg-blob", "data": nvd},
        {"idx": 91, "code": 0x120000, "name": "nvbacklte-blob", "data": nvd},
    ]
    print("will flash:", [(p["idx"], hex(p["code"]), p["name"], len(p["data"])) for p in parts])

    print("=== SHORT BOOT->GND and plug USB; waiting for 12d1:1443 ===", flush=True)
    if not wait_pid(0x1443, 180):
        print("timeout waiting 1443")
        return 1
    rc = subprocess.call([sys.executable, str(ROOT / "balong_usb_load.py"),
                          str(ROOT / "balong-usbdload" / "usblsafe-3372s.bin")])
    if rc != 0:
        return rc
    if not wait_pid(0x1C05, 180):
        print("timeout waiting 1c05")
        return 2
    time.sleep(1.0)

    dev = BalongUSB()
    try:
        ensure_hdlc(dev)
        if not flash_parts(dev, parts, reboot=True):
            return 3
    finally:
        dev.close()
    print("DONE. Unplug, replug WITHOUT BOOT short. Expect 12d1:14dc, UI 192.168.8.1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
