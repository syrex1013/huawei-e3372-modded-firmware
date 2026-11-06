#!/usr/bin/env python3
"""Bridge Huawei Balong USB bulk <-> PTY (raw).

Defaults: post-usblsafe download mode 12d1:1c05 interface 2 (AT/^DLOAD*).
Emergency 1443: --pid 0x1443 --iface 0 --eo 0x01 --ei 0x81
"""
from __future__ import annotations

import argparse
import os
import select
import sys
import termios
from pathlib import Path


def open_usb(vid, pid, iface):
    import ctypes.util
    import usb.backend.libusb1
    import usb.core
    import usb.util

    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    dev = usb.core.find(idVendor=vid, idProduct=pid, backend=be)
    if dev is None:
        raise SystemExit(f"{vid:04x}:{pid:04x} not found")
    # Detach kernel drivers if any; avoid set_configuration() on macOS —
    # it can disconnect 12d1:1c05 mid-session.
    for i in range(iface + 1):
        try:
            if dev.is_kernel_driver_active(i):
                dev.detach_kernel_driver(i)
        except Exception:
            pass
    try:
        usb.util.claim_interface(dev, iface)
    except Exception:
        try:
            dev.set_configuration()
        except Exception:
            pass
        usb.util.claim_interface(dev, iface)
    return dev, usb


def set_raw(fd: int) -> None:
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CLOCAL | termios.CREAD
    attrs[3] = 0
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--vid", type=lambda x: int(x, 0), default=0x12D1)
    ap.add_argument("--pid", type=lambda x: int(x, 0), default=0x1C05)
    ap.add_argument("--iface", type=int, default=2)
    ap.add_argument("--eo", type=lambda x: int(x, 0), default=0x03)
    ap.add_argument("--ei", type=lambda x: int(x, 0), default=0x83)
    ap.add_argument("--pty-file", default="/tmp/e3372_pty")
    ap.add_argument("--pid-file", default="")
    args = ap.parse_args()

    import pty as ptylib
    import usb.core

    dev, usb = open_usb(args.vid, args.pid, args.iface)
    master, slave = ptylib.openpty()
    set_raw(slave)
    set_raw(master)
    slave_name = os.ttyname(slave)
    print(
        f"PTY={slave_name} usb={args.vid:04x}:{args.pid:04x} "
        f"if{args.iface} {args.eo:02x}/{args.ei:02x}",
        flush=True,
    )
    Path(args.pty_file).write_text(slave_name + "\n")
    if args.pid_file:
        Path(args.pid_file).write_text(str(os.getpid()) + "\n")
    os.set_blocking(master, False)

    try:
        while True:
            r, _, _ = select.select([master], [], [], 0.01)
            if master in r:
                try:
                    data = os.read(master, 8192)
                except OSError:
                    data = b""
                if data:
                    off = 0
                    while off < len(data):
                        try:
                            n = dev.write(args.eo, data[off:], timeout=5000)
                            off += n
                        except Exception as e:
                            print(f"usb write err: {e}", file=sys.stderr, flush=True)
                            return 1
            try:
                got = bytes(dev.read(args.ei, 512, timeout=10))
                if got:
                    os.write(master, got)
            except usb.core.USBTimeoutError:
                pass
            except Exception as e:
                print(f"usb read err: {e}", file=sys.stderr, flush=True)
                return 1
    finally:
        try:
            usb.util.release_interface(dev, args.iface)
        except Exception:
            pass
        for fd in (master, slave):
            try:
                os.close(fd)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
