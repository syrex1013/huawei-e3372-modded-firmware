#!/usr/bin/env python3
"""Recover 12d1:1442 -> HiLink (PID 14dc + web UI).

Zeros nvimg/nvbacklte (clears Strategy C junk), flashes ORIGINAL nvdload
(U2DIAG=0x114) and ORIGINAL APP (config.xml hilink).
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc  # noqa: E402
from flash_1442_recovery import flash_blob  # noqa: E402

PARTS = ROOT / "firmware" / "basic" / "parts"
NVD = PARTS / "07-00070000-Nvdload.bin.orig"
APP = PARTS / "09-005a0000-APP.bin.orig"


def main() -> int:
    nvd, app = NVD.read_bytes(), APP.read_bytes()
    u2d = struct.unpack_from("<I", nvd, 0x6C)[0]
    if nvd[:4] != b"nv\x00\x00" or u2d != 0x114:
        print(f"ERROR: nvdload.orig bad: magic={nvd[:4]!r} U2DIAG={u2d:#x}")
        return 1

    dev = BalongUSB(pid=0x1442, iface=0, eo=0x01, ei=0x81)
    try:
        ensure_hdlc(dev)
        steps = [
            ("nvimg", 0x100000, bytes(4096)),
            ("nvbacklte", 0x120000, bytes(4096)),
            ("nvdload", 0x070000, nvd),
            ("APP", 0x5A0000, app),
        ]
        for name, code, blob in steps:
            if not flash_blob(dev, name, code, blob):
                print(f"FATAL: {name} failed")
                return 2
        dev.send_cmd(b"\x0a", listen=0.5)
        print("Done. Unplug, replug (no BOOT short). Expect 12d1:14dc, UI at 192.168.8.1")
        return 0
    finally:
        dev.close()


if __name__ == "__main__":
    raise SystemExit(main())
