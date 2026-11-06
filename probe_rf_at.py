#!/usr/bin/env python3
"""Probe E3372 AT ports after normal boot for RF-related commands (M_AT firmware)."""
from __future__ import annotations
import time, ctypes.util
import usb.core, usb.util, usb.backend.libusb1

CMDS = [
    'E0', 'I', '^VERSION?', '^FHVER', '^HVER', '^SYSINFOEX',
    '^SYSCFG?', '^SYSCFGEX?', '^MODE?', '^RFSWITCH?', '^RFSWITCH=1',
    '^HFREQINFO?', '^HCSQ?', '^CSNR?', '^LTERSRP?', '^LTESCINFO?',
    '^FACTORY', '^GODLOAD', '^NDISSTATQRY?', '^GETPORTMODE',
]

def main():
    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library('usb-1.0')
        or '/opt/homebrew/lib/libusb-1.0.dylib'
    )
    devs = list(usb.core.find(find_all=True, idVendor=0x12d1, backend=be) or [])
    print('huawei:', [f'{d.idProduct:04x}' for d in devs] or 'NONE')
    if not devs:
        return 1
    d = devs[0]
    print('pid', f'{d.idProduct:04x}')
    cfg = d.get_active_configuration()
    pairs = []
    for intf in cfg:
        outs=[]; inns=[]
        for ep in intf:
            if usb.util.endpoint_type(ep.bmAttributes) != 2:
                continue
            if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_OUT:
                outs.append(ep.bEndpointAddress)
            else:
                inns.append(ep.bEndpointAddress)
        for eo in outs:
            for ei in inns:
                pairs.append((intf.bInterfaceNumber, eo, ei))
    for iface, eo, ei in pairs:
        try:
            if d.is_kernel_driver_active(iface):
                d.detach_kernel_driver(iface)
        except Exception:
            pass
        try:
            usb.util.claim_interface(d, iface)
        except Exception as e:
            print(f'if{iface} claim {e}')
            continue
        while True:
            try: d.read(ei, 512, 20)
            except Exception: break
        try:
            d.write(eo, b'AT\r', 1000)
        except Exception as e:
            print(f'if{iface} {eo:02x}/{ei:02x} write err: {e}')
            usb.util.release_interface(d, iface)
            continue
        time.sleep(0.25)
        out=b''; t0=time.time()
        while time.time()-t0<0.6:
            try: out+=bytes(d.read(ei,512,40))
            except Exception: pass
        if b'OK' not in out:
            print(f'if{iface} {eo:02x}/{ei:02x} not AT ({out[:40]!r})')
            usb.util.release_interface(d, iface)
            continue
        print(f'=== AT port if{iface} {eo:02x}/{ei:02x} ===')
        for cmd in CMDS:
            while True:
                try: d.read(ei,512,20)
                except Exception: break
            d.write(eo, ('AT'+cmd+'\r').encode(), 2000)
            t0=time.time(); r=b''
            while time.time()-t0<1.0:
                try: r+=bytes(d.read(ei,4096,40))
                except Exception: pass
            body=r.decode('latin1','replace').replace('\r','\\r').replace('\n','\\n')
            print(f'{cmd:16s} {body[:200]}')
        usb.util.release_interface(d, iface)
        return 0
    print('no AT interface found')
    return 2

if __name__ == '__main__':
    raise SystemExit(main())
