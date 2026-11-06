#!/usr/bin/env python3
"""Switch Huawei E3372 12d1:1f01 (HiLink CDROM) -> modem/NDIS composition.

Needs permission to detach the macOS USBMSC kernel driver (usually root).
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
import ctypes
import ctypes.util
import usb.core
import usb.util
import usb.backend.libusb1

VID = 0x12D1
PID = 0x1F01

MSGS = [
    # HiLink router composition (14dc); the HuaweiNewMode message below lands on stick-style 1506 here
    bytes.fromhex("55534243123456780000000000000a11062000000000000100000000000000"),
    bytes.fromhex("55534243123456780000000000000011062000000100000000000000000000"),
    bytes.fromhex("55534243123456780000000000000011060000000000000000000000000000"),
    bytes.fromhex("55534243123456780000000000000011062000000101000000000000000000"),
]


def backend():
    return usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )


def pids(be):
    return [f"{d.idProduct:04x}" for d in usb.core.find(find_all=True, idVendor=VID, backend=be) or []]


def _eject_huawei_cdrom() -> None:
    """Eject the Huawei virtual CDROM so IOUSBMassStorage releases the interface."""
    try:
        out = subprocess.check_output(
            ["system_profiler", "SPUSBDataType"], text=True, timeout=10
        )
    except Exception as e:
        print(f"system_profiler: {e}")
        return
    in_huawei = False
    for line in out.splitlines():
        if re.search(r"12d1|huawei", line, re.IGNORECASE):
            in_huawei = True
        if in_huawei:
            m = re.search(r"BSD Name:\s*(disk\S+)", line)
            if m:
                disk = m.group(1)
                r = subprocess.run(
                    ["diskutil", "eject", f"/dev/{disk}"],
                    capture_output=True, text=True,
                )
                print(f"diskutil eject /dev/{disk}: {(r.stdout + r.stderr).strip()}")
                in_huawei = False


def main() -> int:
    be = backend()
    print("before", pids(be))
    d = usb.core.find(idVendor=VID, idProduct=PID, backend=be)
    if d is None:
        print("no 12d1:1f01")
        return 1

    # macOS mounts 1f01 as a virtual CDROM; eject it so IOUSBMassStorage
    # releases the interface before we try to claim it via libusb.
    _eject_huawei_cdrom()
    time.sleep(0.5)
    _lib = ctypes.CDLL("/opt/homebrew/lib/libusb-1.0.dylib")
    ncfg = d.get_active_configuration().bNumInterfaces
    for iface in range(ncfg):
        rc = _lib.libusb_detach_kernel_driver(d._ctx.handle.handle, iface)
        print(f"if{iface} libusb_detach_kernel_driver rc={rc}")

    hnd = d._ctx.handle.handle
    claimed = False
    for attempt in range(10):
        rc_claim = _lib.libusb_claim_interface(hnd, 0)
        if rc_claim == 0:
            claimed = True
            break
        rc_det = _lib.libusb_detach_kernel_driver(hnd, 0)
        print(f"  claim attempt {attempt}: rc={rc_claim}, re-detach rc={rc_det}")
        time.sleep(0.1)
    if not claimed:
        print(f"claim if0 failed after 10 attempts")
        print("re-run as root: sudo python3", sys.argv[0])
        return 2
    print(f"claimed if0")
    eo = ei = None
    for ep in d.get_active_configuration()[(0, 0)]:
        if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_OUT:
            eo = ep.bEndpointAddress
        else:
            ei = ep.bEndpointAddress
    print(f"eps out={eo:02x} in={ei:02x}")

    for i, msg in enumerate(MSGS):
        try:
            n = d.write(eo, msg, 2000)
            print(f"msg{i} wrote {n}")
            time.sleep(0.2)
            try:
                print(" read", bytes(d.read(ei, 64, 800)).hex())
            except Exception as e:
                print(" read", type(e).__name__, e)
        except Exception as e:
            print(f"msg{i}", type(e).__name__, e)
        time.sleep(1.0)
        cur = pids(be)
        print(" now", cur)
        if cur and "1f01" not in cur:
            print("switched")
            break

    last = None
    for i in range(15):
        cur = pids(be)
        if cur != last:
            print(f"t+{i}s", cur or "NONE")
            last = cur
        if cur and "1f01" not in cur:
            break
        time.sleep(1)
    print("final", last)
    return 0 if last and "1f01" not in last else 3


if __name__ == "__main__":
    raise SystemExit(main())
