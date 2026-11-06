#!/usr/bin/env python3
"""Load Balong usblsafe/usbloader over 12d1:1443 via libusb (no macOS tty / PTY).

Protocol from balong-usbdload.c:
  magic 0x20000 at file[0:4]; block descriptors at file offset 36
  handshake: host b"A" -> device 0x55
  frames: csum (CRC-16/XMODEM nibble) over all but last 2 bytes; ACK=0xaa
  cmdhead 14: fe 00 ff <lmode> <size BE> <adr BE> + csum
  cmddata: da <n> <~n> <upto 1024 payload> + csum
  cmdeod:  ed <n> <~n> + csum

Default: no secuboot -x exploit (E3372s V7R2 has no matching exploit slot;
balong-usbdload -x 2 actually runs v7r11 and can wedge the boot ROM).
"""
from __future__ import annotations

import argparse
import struct
import sys
import time
from pathlib import Path

VID = 0x12D1
PIDS = (0x1443, 0x1442)  # 1443=BOOT-short, 1442=recovery/boot-failure
EO, EI = 0x01, 0x81
MAGIC = 0x20000
CCONST = [
    0, 0x1021, 0x2042, 0x3063, 0x4084, 0x50A5, 0x60C6, 0x70E7,
    0x8108, 0x9129, 0xA14A, 0xB16B, 0xC18C, 0xD1AD, 0xE1CE, 0xF1EF,
]


def csum(buf: bytearray) -> None:
    s = 0
    for i in range(len(buf) - 2):
        c = buf[i] & 0xFF
        s = ((s << 4) & 0xFFFF) ^ CCONST[(c >> 4) ^ (s >> 12)]
        s = ((s << 4) & 0xFFFF) ^ CCONST[(c & 0xF) ^ (s >> 12)]
    buf[-2] = (s >> 8) & 0xFF
    buf[-1] = s & 0xFF


def open_dev():
    import ctypes.util
    import usb.backend.libusb1
    import usb.core
    import usb.util

    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    dev = None
    for pid in PIDS:
        dev = usb.core.find(idVendor=VID, idProduct=pid, backend=be)
        if dev is not None:
            print(f"found 12d1:{pid:04x}", flush=True)
            break
    if dev is None:
        raise SystemExit("12d1:1443/1442 not found — short BOOT->GND and replug")
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except Exception:
        pass
    try:
        dev.set_configuration()
    except Exception:
        pass
    usb.util.claim_interface(dev, 0)
    return dev, usb


def drain(dev, seconds: float = 0.15) -> bytes:
    t0 = time.time()
    out = bytearray()
    while time.time() - t0 < seconds:
        try:
            out += bytes(dev.read(EI, 512, timeout=20))
        except Exception:
            pass
    return bytes(out)


def read_ack(dev, timeout: float = 2.0) -> bool:
    """Ignore idle 0x55; succeed on 0xaa; fail on other bytes / timeout."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = bytes(dev.read(EI, 64, timeout=100))
        except Exception:
            continue
        for b in r:
            if b == 0xAA:
                return True
            if b == 0x55:
                continue
            print(f"  unexpected reply byte 0x{b:02x} in {r!r}", flush=True)
            return False
    return False


def sendcmd(dev, payload: bytes, timeout: float = 2.0) -> bool:
    buf = bytearray(payload)
    csum(buf)
    drain(dev, 0.02)
    off = 0
    while off < len(buf):
        n = dev.write(EO, buf[off:], timeout=5000)
        if n <= 0:
            return False
        off += n
    return read_ack(dev, timeout=timeout)


def parse_loader(path: Path):
    data = path.read_bytes()
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic != MAGIC:
        raise SystemExit(f"{path} is not a usbloader (magic={magic:#x}, want {MAGIC:#x})")
    blks = []
    for i in range(2):
        off = 36 + i * 16
        lmode, size, adr, offset = struct.unpack_from("<4I", data, off)
        if size == 0 or offset + size > len(data):
            raise SystemExit(f"bad blk[{i}]: lmode={lmode} size={size} adr={adr:#x} off={offset:#x}")
        payload = data[offset : offset + size]
        blks.append({"lmode": lmode, "size": size, "adr": adr, "offset": offset, "payload": payload})
        print(
            f"blk[{i}] lmode={lmode} size={size} adr={adr:#010x} file_off={offset:#x}",
            flush=True,
        )
    return blks


def load_block(dev, bl: int, blk: dict) -> None:
    name = "usbboot" if bl else "raminit"
    size = blk["size"]
    adr = blk["adr"]
    payload = blk["payload"]
    cmdhead = bytearray(14)
    cmdhead[0] = 0xFE
    cmdhead[1] = 0x00
    cmdhead[2] = 0xFF
    cmdhead[3] = blk["lmode"] & 0xFF
    struct.pack_into(">I", cmdhead, 4, size)
    struct.pack_into(">I", cmdhead, 8, adr)
    # last 2 = csum
    if not sendcmd(dev, cmdhead):
        raise SystemExit(f"modem rejected {name} header")
    pkt = 1
    for off in range(0, size, 1024):
        chunk = payload[off : off + 1024]
        datasize = len(chunk)
        cmddata = bytearray(datasize + 5)
        cmddata[0] = 0xDA
        cmddata[1] = pkt & 0xFF
        cmddata[2] = (~pkt) & 0xFF
        cmddata[3 : 3 + datasize] = chunk
        pkt += 1
        pct = (off + datasize) * 100 // size
        print(f"\r {name:8s} {adr:08x} {size:8d}  {pct:3d}%", end="", flush=True)
        if not sendcmd(dev, cmddata):
            print(flush=True)
            raise SystemExit(f"modem rejected {name} data at off={off:#x} pkt={pkt-1}")
    print(flush=True)
    cmdeod = bytearray(5)
    cmdeod[0] = 0xED
    cmdeod[1] = pkt & 0xFF
    cmdeod[2] = (~pkt) & 0xFF
    if not sendcmd(dev, cmdeod, timeout=5.0):
        raise SystemExit(f"modem rejected {name} EOD")


def handshake(dev) -> None:
    drain(dev, 0.2)
    print("handshake A ...", flush=True)
    dev.write(EO, b"A", timeout=2000)
    t0 = time.time()
    while time.time() - t0 < 3.0:
        try:
            r = bytes(dev.read(EI, 64, timeout=200))
        except Exception:
            continue
        if 0x55 in r:
            print("handshake OK", flush=True)
            return
    raise SystemExit("handshake FAIL (no 0x55) — re-enter BOOT->GND")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("loader", type=Path, nargs="?", default=None)
    ap.add_argument("--handshake-only", action="store_true")
    ap.add_argument("--watch", type=float, default=0.0, help="seconds to wait for 12d1:1443")
    args = ap.parse_args()

    if args.watch > 0:
        import ctypes.util
        import usb.backend.libusb1
        import usb.core

        be = usb.backend.libusb1.get_backend(
            find_library=lambda x: ctypes.util.find_library("usb-1.0")
            or "/opt/homebrew/lib/libusb-1.0.dylib"
        )
        t0 = time.time()
        print(f"watching for 12d1:1443/1442 ({args.watch:.0f}s) ...", flush=True)
        while time.time() - t0 < args.watch:
            if any(usb.core.find(idVendor=VID, idProduct=p, backend=be) is not None for p in PIDS):
                break
            time.sleep(0.4)
        else:
            raise SystemExit("no 12d1:1443/1442")

    dev, usbmod = open_dev()
    try:
        handshake(dev)
        if args.handshake_only:
            return 0
        if args.loader is None:
            raise SystemExit("loader path required (or use --handshake-only)")
        blks = parse_loader(args.loader)
        print("\nComponent   Address     Size   %", flush=True)
        print("------------------------------------------", flush=True)
        for i, blk in enumerate(blks):
            load_block(dev, i, blk)
        print("DONE — usbloader should now be running on device", flush=True)
        print("Next: balong_flash -p <pty-or-tty> <firmware.bin>", flush=True)
        return 0
    finally:
        try:
            usbmod.util.release_interface(dev, 0)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
