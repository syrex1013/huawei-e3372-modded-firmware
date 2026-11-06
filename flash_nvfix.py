#!/usr/bin/env python3
"""Wait for BOOT-short 1443, load usblsafe, flash patched NV to all three slots, reset.

Analysis of usblsafe-3372s.bin ARM dispatch at 0x13e10 (confirmed little-endian ARM32):
  CMP r0, #0x10 -> handler 0x13ed4  (Nvimg,     code 0x100000, phys 0x340000)
  CMP r0, #0x12 -> handler 0x13f14  (Nvbacklte, code 0x120000, phys 0x100000)
  CMP r0, #0x7  -> handler 0x13e64  (Nvdload,   code 0x070000, phys 0x740000)
  r0 = HDLC_code_field >> 16  (code field sent big-endian in START frame)
  code 0x080000 (r0=8) has NO handler -> rejected. Never use 0x80000.

Strategy:
  Flash patched nvdload blob to all three slots.
  At normal boot the modem reads nvimg->nvbacklte->nvdload.
  If any slot has our patched blob (U2DIAG=0 at offset 0x6c), PID 1506 results.

All output is tee'd to LOG_PATH for post-mortem.
"""
from __future__ import annotations

import struct
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from balong_usb_flash import BalongUSB, ensure_hdlc, FBLOCK  # noqa: E402

PY = sys.executable
LOG_PATH = Path(f"/tmp/nvfix_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

_logf = None


def log(msg: str = "") -> None:
    print(msg, flush=True)
    if _logf:
        _logf.write(msg + "\n")
        _logf.flush()

# Slots: (name, HDLC code, required)
# code >> 16 = r0 used in usblsafe ARM CMP dispatch
# STRATEGY: basic firmware has NO nvimg/nvbacklte blobs - factory runtime NV stores,
# different on-NAND format from nvdload.bin.  Writing nvdload.bin to them → invalid →
# modem uses factory defaults (U2DIAG=0x114), NOT nvdload fallback.
#
# Strategy B (current): INVALIDATE nvimg/nvbacklte by writing zeros (breaks nv\0\0 magic).
# Modem: nvimg invalid → nvbacklte invalid → FALLS TO NVDLOAD.
# nvdload has U2DIAG=0 → PID 1506.
#
# Set STRATEGY_B=False to revert to writing nvdload.bin blob to all three (old approach).
STRATEGY_B = True   # Strategy B: zeros to nvimg/nvbacklte (invalidate), patched blob to nvdload

NV_SLOTS = [
    ("nvdload",    0x070000, True),   # r0=7,  phys 0x740000 - confirmed working
    ("nvimg",      0x100000, False),  # r0=16, phys 0x340000 - INVALIDATE (zeros)
    ("nvbacklte",  0x120000, False),  # r0=18, phys 0x100000 - INVALIDATE (zeros)
]

# 4KB of zeros breaks "nv\0\0" magic at NAND offset 0 → modem sees invalid partition
_ZERO_BLOB = bytes(4096)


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
        devs = usb.core.find(find_all=True, idVendor=0x12D1, backend=be) or []
        pids = [d.idProduct for d in devs]  # type: ignore[union-attr]
        log(f"usb: {[f'{p:04x}' for p in pids] or 'NONE'}")
        if pid in pids:
            return True
        time.sleep(1)
    return False


def flash_blob(dev: BalongUSB, name: str, code: int, blob: bytes) -> bool:
    size = len(blob)
    log(f"\n{'='*60}")
    log(f"FLASHING {name}  code={code:#010x}  r0={code>>16:#x}  size={size}")
    log(f"{'='*60}")

    start = struct.pack(">BII", 0x41, code, size) + b"\x00\x00\x00"
    raw = dev.send_cmd(start)
    ok, _err, body = dev.ok_reply(raw)
    if not ok:
        log(f"  *** START REJECTED ***  raw_response={raw[:32].hex()}")
        log(f"  body={body[:24].hex()}")
        return False
    log(f"  START accepted  response={raw[:16].hex()}")

    maxblock = (size + FBLOCK - 1) // FBLOCK
    for blk in range(maxblock):
        off = blk * FBLOCK
        chunk = blob[off:off + FBLOCK]
        hdr = struct.pack(">BIH", 0x42, blk + 1, len(chunk))
        raw = dev.send_cmd(hdr + chunk, listen=4.0)
        ok, _err, body = dev.ok_reply(raw)
        pct = (blk + 1) * 100 // maxblock
        log(f"\r  block {blk+1}/{maxblock} {pct:3d}%")
        if not ok:
            log(f"  *** BLOCK {blk+1} REJECTED ***  raw={raw[:16].hex()}")
            return False

    endcmd = bytearray(23)
    endcmd[0] = 0x43
    endcmd[1:5] = struct.pack(">I", size)
    endcmd[8:12] = struct.pack(">I", code)
    time.sleep(0.5)
    end_ok = False
    for attempt in range(6):
        raw = dev.send_cmd(bytes(endcmd), listen=10.0)
        ok, _err, body = dev.ok_reply(raw)
        if ok:
            end_ok = True
            break
        log(f"  END attempt {attempt+1} not-ok, response={raw[:16].hex()}")
        time.sleep(0.5)
    if end_ok:
        log(f"  *** {name} FLASHED OK ***")
        return True
    log(f"  *** {name} END REJECTED ***")
    return False


def validate_blob(blob: bytes) -> bool:
    """Check U2DIAG at 0x6c == 0 and magic at 0x0 == 'nv\\x00\\x00'."""
    magic = blob[:4]
    u2diag = struct.unpack_from("<I", blob, 0x6c)[0]
    log(f"  blob magic: {magic!r}  U2DIAG@0x6c: {u2diag:#x}")
    log(f"  bytes 0x68-0x78: {blob[0x68:0x78].hex()}")
    if magic != b"nv\x00\x00":
        log("  ERROR: bad magic!")
        return False
    if u2diag != 0:
        log(f"  ERROR: U2DIAG={u2diag:#x} not patched to 0!")
        return False
    log("  blob OK: magic nv, U2DIAG=0")
    return True


def main() -> int:
    global _logf
    blob_path = ROOT / "firmware" / "nvfix" / "parts" / "07-00070000-Nvdload.bin"
    usblsafe = ROOT / "balong-usbdload" / "usblsafe-3372s.bin"

    _logf = LOG_PATH.open("w")
    log(f"flash_nvfix.py  started {datetime.now().isoformat()}")
    log(f"LOG: {LOG_PATH}")

    blob = blob_path.read_bytes()
    log(f"\nBlob: {blob_path.name}  {len(blob)} bytes")
    if not validate_blob(blob):
        return 1

    log(f"\nSlots: {[(n, hex(c), req) for n,c,req in NV_SLOTS]}")
    log("\n=== SHORT BOOT->GND and plug USB; waiting for 12d1:1443 ===")
    if not wait_pid(0x1443, 180):
        log("timeout waiting 1443")
        return 1

    log("loading usblsafe...")
    rc = subprocess.call([PY, str(ROOT / "balong_usb_load.py"), str(usblsafe)])
    if rc != 0:
        return rc

    log("waiting for 1c05...")
    if not wait_pid(0x1C05, 180):
        log("timeout waiting 1c05")
        return 2
    time.sleep(1.0)

    dev = BalongUSB()
    results: dict[str, bool] = {}
    try:
        ensure_hdlc(dev)

        for name, code, required in NV_SLOTS:
            if name == "nvdload":
                flash_data = blob
            elif STRATEGY_B:
                log(f"\n[Strategy B] Writing zeros to {name} to invalidate (force nvdload fallback)")
                flash_data = _ZERO_BLOB
            else:
                flash_data = blob
            ok = flash_blob(dev, name, code, flash_data)
            results[name] = ok
            if not ok and required:
                log(f"FATAL: required slot {name} failed")
                break

        log("\n--- Reset ---")
        dev.send_cmd(b"\x0a", listen=0.5)
        try:
            dev.at("^RESET", listen=0.5)  # type: ignore[attr-defined]
        except Exception:
            pass
    finally:
        try:
            dev.close()
        except Exception:
            pass

    log("\n" + "="*60)
    log("FINAL RESULTS:")
    for name, ok in results.items():
        status = "OK" if ok else "FAILED"
        log(f"  {name}: {status}")
    log("="*60)

    flashed = [n for n, ok in results.items() if ok]
    if STRATEGY_B:
        if "nvdload" in flashed and "nvimg" in flashed and "nvbacklte" in flashed:
            log("\n>>> Strategy B: nvdload patched + nvimg/nvbacklte INVALIDATED <<<")
            log(">>> Modem should fall to nvdload (U2DIAG=0) -> PID 1506 <<<")
        elif "nvdload" in flashed:
            log("\n>>> nvdload patched; nvimg/nvbacklte invalidation partial - may work <<<")
        else:
            log("\n>>> WARNING: nvdload failed - modem will NOT see U2DIAG=0 <<<")
    else:
        if "nvimg" in flashed:
            log("\n>>> nvimg blob-patched! Expect PID 12d1:1506 after cold boot <<<")
        elif "nvdload" in flashed:
            log("\n>>> WARNING: only nvdload patched - likely still 14dc <<<")

    log("\nSteps: 1) Unplug  2) Replug (no BOOT short)  3) Check PID")
    log(f"\nFull log: {LOG_PATH}")
    _logf.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
