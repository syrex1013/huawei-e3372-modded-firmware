#!/usr/bin/env python3
"""Trigger AT^GODLOAD via USB mass storage SCSI vendor command (no HTTP auth needed).

Run with sudo: sudo python3 godload_usb.py
Then immediately run: python3 flash_webui.py
"""
import ctypes, ctypes.util, time, sys
import usb.core, usb.util, usb.backend.libusb1

VID, PID_HILINK = 0x12D1, 0x14DC
PID_DLOAD = 0x1442
LIBUSB = "/opt/homebrew/lib/libusb-1.0.dylib"

def backend():
    return usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0") or LIBUSB
    )

def pids(be):
    return [d.idProduct for d in (usb.core.find(find_all=True, idVendor=VID, backend=be) or [])]

def wait_pid(want, timeout=60):
    be = backend()
    t0 = time.time()
    while time.time() - t0 < timeout:
        ps = pids(be)
        print(f"\r  USB: {[f'{p:04x}' for p in ps]}  ", end="", flush=True)
        if want in ps:
            print()
            return True
        time.sleep(1)
    print()
    return False

# Huawei vendor SCSI CBWs: 0x11 0x06 = switch mode; subcode selects target
SWITCH_CMDS = [
    bytes.fromhex("55534243123456780000000000001011062000000000010000000000000000"),
    bytes.fromhex("55534243123456780000000000000011062000000000000000000000000000"),
    bytes.fromhex("55534243123456780000000000000a11062000000000000100000000000000"),
    bytes.fromhex("55534243123456780000000000000011060000000000000000000000000000"),
]

def find_ms_iface(dev):
    """Return (iface_num, ep_out, ep_in) for the mass storage interface."""
    cfg = dev.get_active_configuration()
    for iface in cfg:
        if iface.bInterfaceClass == 0x08:  # Mass Storage
            eo = ei = None
            for ep in iface:
                if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_OUT:
                    eo = ep.bEndpointAddress
                else:
                    ei = ep.bEndpointAddress
            if eo and ei:
                return iface.bInterfaceNumber, eo, ei
    return None, None, None

def main():
    be = backend()
    dev = usb.core.find(idVendor=VID, idProduct=PID_HILINK, backend=be)
    if not dev:
        print(f"ERROR: 12d1:{PID_HILINK:04x} not found. USB:", [f'{p:04x}' for p in pids(be)])
        return 1

    print(f"[+] Found 12d1:{PID_HILINK:04x}")

    # Detach ALL kernel drivers (DriverKit holds mass storage exclusively on macOS)
    _lib = ctypes.CDLL(LIBUSB)
    cfg = dev.get_active_configuration()
    for iface in cfg:
        n = iface.bInterfaceNumber
        rc = _lib.libusb_detach_kernel_driver(dev._ctx.handle.handle, n)
        print(f"  detach if{n}: rc={rc}")

    ms_iface, eo, ei = find_ms_iface(dev)
    if ms_iface is None:
        print("ERROR: no mass storage interface found")
        return 1
    print(f"[+] Mass storage: if{ms_iface} out=0x{eo:02x} in=0x{ei:02x}")

    # Claim and send CBW via bulk write (proper USB MSC protocol)
    rc = _lib.libusb_claim_interface(dev._ctx.handle.handle, ms_iface)
    print(f"  claim if{ms_iface}: rc={rc}")

    for i, cmd in enumerate(SWITCH_CMDS):
        print(f"[{i+1}] bulk write CBW: {cmd.hex()[:20]}...")
        try:
            n = dev.write(eo, cmd, 3000)
            print(f"     wrote {n} bytes")
            time.sleep(0.1)
            try:
                csw = bytes(dev.read(ei, 13, 1000))
                print(f"     CSW: {csw.hex()}")
            except Exception as e:
                print(f"     CSW read: {e}")
        except Exception as e:
            print(f"     write: {e}")
        time.sleep(0.5)
        cur = pids(be)
        print(f"  USB now: {[f'{p:04x}' for p in cur]}")
        if PID_DLOAD in cur:
            break

    print("\nWaiting for 12d1:1442 (dload)...")
    if PID_DLOAD in pids(be) or wait_pid(PID_DLOAD, 30):
        print("[+] Dload mode! Now run: python3 flash_webui.py")
        return 0
    else:
        print("[-] 1442 not seen.")
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
