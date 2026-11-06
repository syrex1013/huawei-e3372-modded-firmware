#!/usr/bin/env python3
"""Flash Balong V7 partitions over 12d1:1c05 via libusb (no PTY).

Protocol from balongflash flasher.c / hdlcio_linux.c:
  AT^DATAMODE -> HDLC
  0x0c protocol version, 0x45 product id
  0x41 start(code,size) / 0x42 block / 0x43 end
  0x01 leave / 0x0a reset

Partition files: NN-<code8hex>-Name.bin from `balong_flash -e`.
"""
from __future__ import annotations

import argparse
import re
import struct
import sys
import time
from pathlib import Path

FBLOCK = 4096

CRCTAB = [
    0x0000, 0x1189, 0x2312, 0x329B, 0x4624, 0x57AD, 0x6536, 0x74BF,
    0x8C48, 0x9DC1, 0xAF5A, 0xBED3, 0xCA6C, 0xDBE5, 0xE97E, 0xF8F7,
    0x1081, 0x0108, 0x3393, 0x221A, 0x56A5, 0x472C, 0x75B7, 0x643E,
    0x9CC9, 0x8D40, 0xBFDB, 0xAE52, 0xDAED, 0xCB64, 0xF9FF, 0xE876,
    0x2102, 0x308B, 0x0210, 0x1399, 0x6726, 0x76AF, 0x4434, 0x55BD,
    0xAD4A, 0xBCC3, 0x8E58, 0x9FD1, 0xEB6E, 0xFAE7, 0xC87C, 0xD9F5,
    0x3183, 0x200A, 0x1291, 0x0318, 0x77A7, 0x662E, 0x54B5, 0x453C,
    0xBDCB, 0xAC42, 0x9ED9, 0x8F50, 0xFBEF, 0xEA66, 0xD8FD, 0xC974,
    0x4204, 0x538D, 0x6116, 0x709F, 0x0420, 0x15A9, 0x2732, 0x36BB,
    0xCE4C, 0xDFC5, 0xED5E, 0xFCD7, 0x8868, 0x99E1, 0xAB7A, 0xBAF3,
    0x5285, 0x430C, 0x7197, 0x601E, 0x14A1, 0x0528, 0x37B3, 0x263A,
    0xDECD, 0xCF44, 0xFDDF, 0xEC56, 0x98E9, 0x8960, 0xBBFB, 0xAA72,
    0x6306, 0x728F, 0x4014, 0x519D, 0x2522, 0x34AB, 0x0630, 0x17B9,
    0xEF4E, 0xFEC7, 0xCC5C, 0xDDD5, 0xA96A, 0xB8E3, 0x8A78, 0x9BF1,
    0x7387, 0x620E, 0x5095, 0x411C, 0x35A3, 0x242A, 0x16B1, 0x0738,
    0xFFCF, 0xEE46, 0xDCDD, 0xCD54, 0xB9EB, 0xA862, 0x9AF9, 0x8B70,
    0x8408, 0x9581, 0xA71A, 0xB693, 0xC22C, 0xD3A5, 0xE13E, 0xF0B7,
    0x0840, 0x19C9, 0x2B52, 0x3ADB, 0x4E64, 0x5FED, 0x6D76, 0x7CFF,
    0x9489, 0x8500, 0xB79B, 0xA612, 0xD2AD, 0xC324, 0xF1BF, 0xE036,
    0x18C1, 0x0948, 0x3BD3, 0x2A5A, 0x5EE5, 0x4F6C, 0x7DF7, 0x6C7E,
    0xA50A, 0xB483, 0x8618, 0x9791, 0xE32E, 0xF2A7, 0xC03C, 0xD1B5,
    0x2942, 0x38CB, 0x0A50, 0x1BD9, 0x6F66, 0x7EEF, 0x4C74, 0x5DFD,
    0xB58B, 0xA402, 0x9699, 0x8710, 0xF3AF, 0xE226, 0xD0BD, 0xC134,
    0x39C3, 0x284A, 0x1AD1, 0x0B58, 0x7FE7, 0x6E6E, 0x5CF5, 0x4D7C,
    0xC60C, 0xD785, 0xE51E, 0xF497, 0x8028, 0x91A1, 0xA33A, 0xB2B3,
    0x4A44, 0x5BCD, 0x6956, 0x78DF, 0x0C60, 0x1DE9, 0x2F72, 0x3EFB,
    0xD68D, 0xC704, 0xF59F, 0xE416, 0x90A9, 0x8120, 0xB3BB, 0xA232,
    0x5AC5, 0x4B4C, 0x79D7, 0x685E, 0x1CE1, 0x0D68, 0x3FF3, 0x2E7A,
    0xE70E, 0xF687, 0xC41C, 0xD595, 0xA12A, 0xB0A3, 0x8238, 0x93B1,
    0x6B46, 0x7ACF, 0x4854, 0x59DD, 0x2D62, 0x3CEB, 0x0E70, 0x1FF9,
    0xF78F, 0xE606, 0xD49D, 0xC514, 0xB1AB, 0xA022, 0x92B9, 0x8330,
    0x7BC7, 0x6A4E, 0x58D5, 0x495C, 0x3DE3, 0x2C6A, 0x1EF1, 0x0F78,
]


def crc16(buf: bytes) -> int:
    crc = 0xFFFF
    for b in buf:
        crc = (crc >> 8) ^ CRCTAB[(crc ^ b) & 0xFF]
    return crc ^ 0xFFFF


def encode(payload: bytes) -> bytes:
    body = bytearray(payload) + struct.pack("<H", crc16(payload))
    out = bytearray([body[0]])
    for b in body[1:]:
        if b == 0x7E:
            out += b"\x7d\x5e"
        elif b == 0x7D:
            out += b"\x7d\x5d"
        else:
            out.append(b)
    out.append(0x7E)
    # no leading 0x7e (matches balongflash convert_cmdbuf); a leading flag is parsed as an empty frame and NAKed
    return bytes(out)


def unescape(frame: bytes) -> bytes:
    if not frame:
        return b""
    data = frame
    if data[:1] == b"\x7e":
        data = data[1:]
    if data[-1:] == b"\x7e":
        data = data[:-1]
    out = bytearray()
    esc = False
    for b in data:
        if esc:
            out.append(b | 0x20)
            esc = False
        elif b == 0x7D:
            esc = True
        else:
            out.append(b)
    return bytes(out)


def load_parts(parts_dir: Path):
    parts = []
    for p in sorted(parts_dir.glob("*.bin")):
        m = re.match(r"(\d+)-([0-9a-fA-F]{8})-(.+)\.bin$", p.name)
        if not m:
            continue
        parts.append({
            "idx": int(m.group(1)),
            "code": int(m.group(2), 16),
            "name": m.group(3),
            "data": p.read_bytes(),
            "path": p,
        })
    if not parts:
        raise SystemExit(f"no partition bins in {parts_dir}")
    return parts


class BalongUSB:
    def __init__(self, vid=0x12D1, pid=0x1C05, iface=2, eo=0x03, ei=0x83):
        import ctypes.util
        import usb.backend.libusb1
        import usb.core
        import usb.util

        self.usb = usb
        be = usb.backend.libusb1.get_backend(
            find_library=lambda x: ctypes.util.find_library("usb-1.0")
            or "/opt/homebrew/lib/libusb-1.0.dylib"
        )
        self.dev = usb.core.find(idVendor=vid, idProduct=pid, backend=be)
        if self.dev is None:
            raise SystemExit(f"{vid:04x}:{pid:04x} not found")
        self.iface = iface
        self.eo = eo
        self.ei = ei
        for i in range(iface + 1):
            try:
                if self.dev.is_kernel_driver_active(i):
                    self.dev.detach_kernel_driver(i)
            except Exception:
                pass
        try:
            usb.util.claim_interface(self.dev, iface)
        except Exception:
            try:
                self.dev.set_configuration()
            except Exception:
                pass
            usb.util.claim_interface(self.dev, iface)

    def close(self):
        try:
            self.usb.util.release_interface(self.dev, self.iface)
        except Exception:
            pass
        try:
            self.usb.util.dispose_resources(self.dev)
        except Exception:
            pass

    def drain(self, t=0.15):
        t0 = time.time()
        out = b""
        while time.time() - t0 < t:
            try:
                out += bytes(self.dev.read(self.ei, 4096, 20))
            except Exception:
                pass
        return out

    def write_raw(self, data: bytes):
        off = 0
        while off < len(data):
            n = self.dev.write(self.eo, data[off:off + 4096], 8000)
            off += n

    def at(self, cmd: str, listen=0.8) -> bytes:
        self.drain(0.05)
        self.write_raw(("AT" + cmd + "\r").encode())
        t0 = time.time()
        out = b""
        while time.time() - t0 < listen:
            try:
                out += bytes(self.dev.read(self.ei, 4096, 40))
            except Exception:
                pass
        return out

    def send_cmd(self, payload: bytes, listen=2.0) -> bytes:
        self.drain(0.02)
        self.write_raw(encode(payload))
        t0 = time.time()
        out = b""
        while time.time() - t0 < listen:
            try:
                chunk = bytes(self.dev.read(self.ei, 8192, 120))
                out += chunk
                if len(out) > 1 and out.count(b"\x7e") >= 2:
                    time.sleep(0.01)
                    try:
                        out += bytes(self.dev.read(self.ei, 8192, 30))
                    except Exception:
                        pass
                    break
            except Exception:
                pass
        return out

    def ok_reply(self, raw: bytes):
        if not raw:
            return False, -1, b""
        # first frame
        if raw.count(b"\x7e") >= 2:
            a = raw.find(b"\x7e")
            b = raw.find(b"\x7e", a + 1)
            frame = raw[a:b + 1]
        else:
            frame = raw
        body = unescape(frame)
        # balongflash: replybuf[1]==2 is ACK; 03 00 <err> is NAK
        err = body[2] if len(body) > 2 else -1
        return (len(body) >= 1 and body[0] == 0x02), err, body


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
            print("  END ok")
            return True
        print(f"  END retry {attempt+1}/6  raw={raw[:16].hex()}  body={body[:16].hex()}")
        time.sleep(0.5)
    print(f"  END REJECTED  raw={raw[:16].hex()}  body={body[:16].hex()}")
    return False

def flash_parts(dev: BalongUSB, parts, start_at=0, reboot=True):
    for part in parts:
        if part["idx"] < start_at:
            continue
        code = part["code"]
        data = part["data"]
        name = part["name"]
        size = len(data)
        start = struct.pack(">BII", 0x41, code, size) + b"\x00\x00\x00"
        raw = dev.send_cmd(start)
        ok, err, body = dev.ok_reply(raw)
        if not ok:
            print("! start rejected %s %s body=%s raw=%s" % (
                part["idx"], name, body[:24].hex(), raw[:40].hex()))
            return False
        maxblock = (size + FBLOCK - 1) // FBLOCK
        for blk in range(maxblock):
            off = blk * FBLOCK
            chunk = data[off:off + FBLOCK]
            hdr = struct.pack(">BIH", 0x42, blk + 1, len(chunk))
            raw = dev.send_cmd(hdr + chunk, listen=4.0)
            ok, err, body = dev.ok_reply(raw)
            pct = (blk + 1) * 100 // maxblock
            print("\r%02d  %-20s  %3d%%" % (part["idx"], name, pct), end="", flush=True)
            if not ok:
                print("\n! block %s rejected %s err=%s body=%s raw=%s" % (
                    blk, name, err, body[:24].hex(), raw[:40].hex()))
                return False
        endcmd = bytearray(23)
        endcmd[0] = 0x43
        endcmd[1:5] = struct.pack(">I", size)
        endcmd[8:12] = struct.pack(">I", code)
        time.sleep(0.5)
        ok = False
        body = b""
        raw = b""
        for attempt in range(6):
            raw = dev.send_cmd(bytes(endcmd), listen=10.0)
            ok, err, body = dev.ok_reply(raw)
            if ok:
                break
            print("\n  end retry %d raw=%s" % (attempt + 1, raw[:20].hex() if raw else "empty"), flush=True)
            time.sleep(0.5)
        print()
        if not ok:
            print("! end rejected %s body=%s raw=%s" % (
                name, body[:24].hex() if body else "", raw[:40].hex() if raw else ""))
            return False
    if reboot:
        print("reset...")
        dev.send_cmd(b"\x0a", listen=0.5)
        try:
            dev.at("^RESET", listen=0.5)
        except Exception:
            pass
    else:
        print("leave HDLC")
        dev.send_cmd(b"\x01", listen=0.5)
    return True


def ensure_hdlc(dev: BalongUSB):
    raw = dev.send_cmd(b"\x0c", listen=1.0)
    if raw and unescape(raw[:raw.find(b"\x7e", 1) + 1])[:1] not in (b"", b"\x03"):
        print("already HDLC:", raw[:50].hex())
        print("product:", dev.send_cmd(b"\x45", listen=1.0)[1:40])
        return
    print("DATAMODE", dev.at("^DATAMODE", listen=1.0))
    raw = dev.send_cmd(b"\x0c", listen=1.0)
    if not raw:
        print("DLOADVER", dev.at("^DLOADVER?", listen=1.0))
        print("DATAMODE2", dev.at("^DATAMODE", listen=1.0))
        raw = dev.send_cmd(b"\x0c", listen=1.0)
    if not raw:
        raise SystemExit("cannot enter HDLC")
    print("protocol:", raw[:50].hex())
    print("product:", dev.send_cmd(b"\x45", listen=1.0)[1:40])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("parts_dir", type=Path)
    ap.add_argument("--start-at", type=int, default=0)
    ap.add_argument("--no-reboot", action="store_true")
    ap.add_argument("--pid", type=lambda x: int(x, 0), default=0x1C05)
    args = ap.parse_args()
    parts = load_parts(args.parts_dir)
    for p in parts:
        print(f"  {p['idx']:02d} code=0x{p['code']:08x} {p['name']:<16s} {len(p['data'])}")
    dev = BalongUSB(pid=args.pid)
    try:
        ensure_hdlc(dev)
        ok = flash_parts(dev, parts, start_at=args.start_at, reboot=not args.no_reboot)
        return 0 if ok else 2
    finally:
        dev.close()


if __name__ == "__main__":
    raise SystemExit(main())
