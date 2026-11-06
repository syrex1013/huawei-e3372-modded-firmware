#!/usr/bin/env python3
"""Attempt 14dc -> stick via SCSI CBW on intf 2 (mass storage).
No kernel driver visible (no BSD disk node) -> may claim without sudo."""
from __future__ import annotations
import ctypes, ctypes.util, time
import usb.core, usb.util, usb.backend.libusb1

VID, PID = 0x12D1, 0x14DC
EP_OUT, EP_IN = 0x03, 0x84

MSGS = [
    bytes.fromhex("55534243123456780000000000000011062000000100000000000000000000"),
    bytes.fromhex("55534243123456780000000000000011060000000000000000000000000000"),
    bytes.fromhex("55534243123456780000000000000011062000000101000000000000000000"),
]

def pids(be):
    return [f"{d.idProduct:04x}" for d in (usb.core.find(find_all=True, idVendor=VID, backend=be) or [])]

def main() -> int:
    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0") or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    print("current:", pids(be))

    d = usb.core.find(idVendor=VID, idProduct=PID, backend=be)
    if d is None:
        print("no 12d1:14dc"); return 1

    # Try libusb detach (rc=-6 means no driver attached = fine, rc=0 = detached, other = need sudo)
    _lib = ctypes.CDLL("/opt/homebrew/lib/libusb-1.0.dylib")
    try:
        # open device first
        d.set_configuration()
    except Exception as e:
        print(f"set_configuration: {e}")

    try:
        hnd = d._ctx.handle.handle  # type: ignore
        rc = _lib.libusb_detach_kernel_driver(hnd, 2)
        print(f"detach intf2: rc={rc}  (0=detached,-6=no driver → both OK)")
        if rc not in (0, -6):
            print("kernel driver held — need sudo. Try: sudo -v; sudo python3 switch_14dc.py")
    except Exception as e:
        print(f"detach: {e}")

    hnd = d._ctx.handle.handle
    claimed = False
    for attempt in range(10):
        rc_claim = _lib.libusb_claim_interface(hnd, 2)
        if rc_claim == 0:
            claimed = True
            break
        rc_det = _lib.libusb_detach_kernel_driver(hnd, 2)
        print(f"  claim attempt {attempt}: rc={rc_claim}, re-detach rc={rc_det}")
        time.sleep(0.1)
    if not claimed:
        print("claim intf2 failed after 10 attempts")
        print("Need sudo to claim — try: sudo python3 switch_14dc.py")
        return 2
    print("claimed intf2")

    switched = False
    for i, msg in enumerate(MSGS):
        try:
            n = d.write(EP_OUT, msg, 2000)
            print(f"msg{i}: wrote {n}")
            time.sleep(0.2)
            try:
                print(f"  resp: {bytes(d.read(EP_IN, 64, 800)).hex()}")
            except Exception as e:
                print(f"  read: {e}")
        except Exception as e:
            print(f"msg{i}: {e}")
        time.sleep(1)
        cur = pids(be)
        print(f"  PIDs: {cur}")
        if "14dc" not in cur:
            print("SWITCHED!")
            switched = True
            break

    usb.util.release_interface(d, 2)
    print("final:", pids(be))
    return 0 if switched else 3

if __name__ == "__main__":
    raise SystemExit(main())
