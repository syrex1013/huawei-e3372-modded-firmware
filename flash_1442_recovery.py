#!/usr/bin/env python3
"""Flash nvimg+nvbacklte zeros to 1442 recovery device to escape boot loop.

1442 is already in HDLC flash mode (responds to 0x41 with 7e frame).
Restore Strategy B: zeros → nvimg/nvbacklte invalid → modem falls to nvdload
(which has U2DIAG=0) → should boot to PID 1506.
"""
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc, FBLOCK  # noqa: E402

BLOB_PATH = ROOT / "firmware" / "nvfix" / "parts" / "07-00070000-Nvdload.bin"

NV_ZEROS = [
    ("nvimg",     0x100000),  # r0=16, phys 0x340000
    ("nvbacklte", 0x120000),  # r0=18, phys 0x100000
]

NV_PATCH = [
    ("nvdload", 0x070000),    # r0=7,  phys 0x740000
]

_ZERO_4K = bytes(4096)


def flash_blob(dev: BalongUSB, name: str, code: int, blob: bytes) -> bool:
    size = len(blob)
    print(f"\nFLASHING {name}  code={code:#010x}  size={size}", flush=True)
    start = struct.pack(">BII", 0x41, code, size) + b"\x00\x00\x00"
    raw = dev.send_cmd(start)
    ok, _err, body = dev.ok_reply(raw)
    if not ok:
        print(f"  START REJECTED  raw={raw[:32].hex()}  body={body[:24].hex()}")
        return False
    print(f"  START ok  {raw[:16].hex()}")

    maxblock = (size + FBLOCK - 1) // FBLOCK
    for blk in range(maxblock):
        off = blk * FBLOCK
        chunk = blob[off:off + FBLOCK]
        hdr = struct.pack(">BIH", 0x42, blk + 1, len(chunk))
        raw = dev.send_cmd(hdr + chunk, listen=4.0)
        ok, _err, body = dev.ok_reply(raw)
        pct = (blk + 1) * 100 // maxblock
        print(f"\r  block {blk+1}/{maxblock} {pct:3d}%", end="", flush=True)
        if not ok:
            print(f"\n  BLOCK {blk+1} REJECTED  raw={raw[:16].hex()}")
            return False
    print()

    endcmd = bytearray(23)
    endcmd[0] = 0x43
    endcmd[1:5] = struct.pack(">I", size)
    endcmd[8:12] = struct.pack(">I", code)
    time.sleep(0.5)
    for attempt in range(6):
        raw = dev.send_cmd(bytes(endcmd), listen=10.0)
        ok, _err, body = dev.ok_reply(raw)
        if ok:
            print(f"  {name} FLASHED OK")
            return True
        print(f"  END attempt {attempt+1} raw={raw[:16].hex()}")
        time.sleep(0.5)
    print(f"  {name} END REJECTED")
    return False


def main() -> int:
    blob = BLOB_PATH.read_bytes()
    magic = blob[:4]
    u2d = struct.unpack_from("<I", blob, 0x6c)[0]
    print(f"nvdload blob: {len(blob)} bytes  magic={magic!r}  U2DIAG@0x6c={u2d:#x}")
    if magic != b"nv\x00\x00" or u2d != 0:
        print("ERROR: blob not patched")
        return 1

    print("\nConnecting to 12d1:1442 intf0 eps 0x01/0x81...")
    dev = BalongUSB(pid=0x1442, iface=0, eo=0x01, ei=0x81)
    try:
        print("ensure_hdlc...")
        ensure_hdlc(dev)

        print("\n--- Strategy B recovery: zeros -> nvimg, nvbacklte ---")
        for name, code in NV_ZEROS:
            ok = flash_blob(dev, name, code, _ZERO_4K)
            if not ok:
                print(f"WARNING: {name} failed — continuing")

        print("\n--- Patch nvdload (U2DIAG=0) ---")
        for name, code in NV_PATCH:
            ok = flash_blob(dev, name, code, blob)
            if not ok:
                print(f"FATAL: {name} failed")
                return 2

        print("\n--- Reset ---")
        dev.send_cmd(b"\x0a", listen=0.5)
        print("Done. Unplug, replug (no BOOT short), check PID.")
        return 0
    finally:
        try:
            dev.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
