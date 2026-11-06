#!/usr/bin/env python3
"""Leave HDLC on 12d1:1c05, find AT bulk pair, set AT^U2DIAG=0."""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from balong_usb_flash import BalongUSB, encode  # noqa: E402


def leave_hdlc(dev: BalongUSB) -> bytes:
    raw = dev.send_cmd(b"\x0c", listen=0.5)
    print("hdlc check:", raw[:40].hex() if raw else "empty")
    if not raw:
        return b""
    leave = dev.send_cmd(b"\x01", listen=0.8)
    print("leave:", leave[:40].hex() if leave else "empty")
    time.sleep(0.3)
    # drain any leftover HDLC frames
    leftover = dev.drain(0.4)
    print("drain:", leftover[:40].hex() if leftover else "empty")
    return leave


def try_at(dev: BalongUSB, cmd: str, listen: float = 0.8) -> bytes:
    return dev.at(cmd, listen=listen)


def probe_pairs(dev: BalongUSB):
    """Claim every bulk out/in pair and test AT."""
    import usb.util

    cfg = dev.dev.get_active_configuration()
    pairs = []
    for intf in cfg:
        outs, inns = [], []
        for ep in intf:
            if usb.util.endpoint_type(ep.bmAttributes) != 2:
                continue
            addr = ep.bEndpointAddress
            if usb.util.endpoint_direction(addr) == usb.util.ENDPOINT_OUT:
                outs.append(addr)
            else:
                inns.append(addr)
        for eo in outs:
            for ei in inns:
                pairs.append((intf.bInterfaceNumber, eo, ei))
    print("pairs:", [(i, f"{o:02x}", f"{e:02x}") for i, o, e in pairs])
    return pairs


def at_on_pair(dev, iface, eo, ei, cmd: str, listen=0.8) -> bytes:
    import usb.util

    try:
        if dev.dev.is_kernel_driver_active(iface):
            dev.dev.detach_kernel_driver(iface)
    except Exception:
        pass
    try:
        usb.util.claim_interface(dev.dev, iface)
    except Exception as e:
        return f"claim:{e}".encode()
    # drain
    t0 = time.time()
    while time.time() - t0 < 0.15:
        try:
            dev.dev.read(ei, 4096, 20)
        except Exception:
            break
    try:
        dev.dev.write(eo, ("AT" + cmd + "\r").encode(), 2000)
    except Exception as e:
        try:
            usb.util.release_interface(dev.dev, iface)
        except Exception:
            pass
        return f"write:{e}".encode()
    t0 = time.time()
    out = b""
    while time.time() - t0 < listen:
        try:
            out += bytes(dev.dev.read(ei, 4096, 40))
        except Exception:
            pass
    try:
        usb.util.release_interface(dev.dev, iface)
    except Exception:
        pass
    return out


def main() -> int:
    # Start on known flash endpoints so leave_hdlc works
    flash = BalongUSB()
    try:
        leave_hdlc(flash)
        pairs = probe_pairs(flash)
    finally:
        flash.close()

    # Re-open fresh for AT probing (release flash claim)
    flash = BalongUSB()
    try:
        # also try default pair first after leave already done
        print("default AT I:", try_at(flash, "I", listen=1.0))
        print("default U2DIAG?:", try_at(flash, "^U2DIAG?", listen=1.0))
    finally:
        flash.close()

    # Probe every pair with a new connection
    flash = BalongUSB()
    try:
        pairs = probe_pairs(flash)
        at_pair = None
        for iface, eo, ei in pairs:
            r = at_on_pair(flash, iface, eo, ei, "I", listen=0.7)
            ok = b"OK" in r or b"Huawei" in r or b"E3372" in r
            print(f"if{iface} {eo:02x}/{ei:02x}: {r[:60]!r} {'OK' if ok else ''}")
            if ok:
                at_pair = (iface, eo, ei)
                break
        if not at_pair:
            print("NO AT PORT in 1c05 — download mode HDLC-only")
            return 2

        iface, eo, ei = at_pair
        print("using", iface, f"{eo:02x}/{ei:02x}")
        for cmd in ("^U2DIAG?", "^U2DIAG=0", "^U2DIAG?", "^RESET"):
            r = at_on_pair(flash, iface, eo, ei, cmd, listen=1.0)
            print(f"{cmd}: {r!r}")
            time.sleep(0.2)
        return 0
    finally:
        flash.close()


if __name__ == "__main__":
    raise SystemExit(main())
