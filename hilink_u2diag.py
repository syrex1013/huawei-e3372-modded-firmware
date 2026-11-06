#!/usr/bin/env python3
"""Normal-boot path: 1f01->14dc, HiLink project mode, AT^U2DIAG=0 -> stick on next boot."""
from __future__ import annotations

import glob
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

HILINK = "http://192.168.8.1"
# From WEBUI switchmode.js: PROJECT_MODE=0, DEBUG_MODE=1
MODE_PROJECT = 0
MODE_DEBUG = 1


def usb_pids():
    import ctypes.util
    import usb.backend.libusb1
    import usb.core

    be = usb.backend.libusb1.get_backend(
        find_library=lambda x: ctypes.util.find_library("usb-1.0")
        or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    return [
        d.idProduct
        for d in (usb.core.find(find_all=True, idVendor=0x12D1, backend=be) or [])
    ]


def wait_pid(want, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        pids = usb_pids()
        print("usb:", [f"{p:04x}" for p in pids] or "NONE", flush=True)
        if pids and set(pids) & set(want):
            return True
        time.sleep(1)
    return False


def mode_switch():
    from pathlib import Path

    print("mode_switch_1f01...")
    script = Path(__file__).resolve().parent / "mode_switch_1f01.py"
    r = subprocess.call([sys.executable, str(script)])
    print("mode_switch exit", r)
    return r


def get_token():
    with urllib.request.urlopen(HILINK + "/api/webserver/SesTokInfo", timeout=5) as r:
        body = r.read()
    try:
        root = ET.fromstring(body)
        tok = root.findtext("TokInfo") or root.findtext("token")
        ses = root.findtext("SesInfo") or ""
        if tok:
            return tok, ses
    except ET.ParseError:
        pass
    with urllib.request.urlopen(HILINK + "/api/webserver/token", timeout=5) as r:
        body = r.read()
    root = ET.fromstring(body)
    tok = root.findtext("token")
    if not tok:
        raise RuntimeError(f"no token: {body[:200]!r}")
    return tok, ""


def post_mode(mode: int):
    tok, ses = get_token()
    data = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<request><mode>{mode}</mode></request>"
    ).encode()
    req = urllib.request.Request(
        HILINK + "/api/device/mode",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "__RequestVerificationToken": tok,
            "Cookie": ses,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            print("mode", mode, r.read()[:200])
    except urllib.error.URLError as e:
        print("mode", mode, "conn reset (ok?):", e)


def net_snapshot():
    out = subprocess.check_output(["ifconfig"], text=True, errors="replace")
    lines = []
    for block in out.split("\n\n"):
        if "inet " in block and ("192.168.8." in block or "status: active" in block):
            head = block.split(":", 1)[0]
            if head.startswith("en"):
                lines.append(block.split("\n")[0] + " | " + ",".join(
                    ln.strip() for ln in block.split("\n") if "inet " in ln or "status:" in ln
                ))
    return lines


def wait_hilink(timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        snap = net_snapshot()
        if snap:
            print("net:", *snap, sep="\n  ", flush=True)
        try:
            with urllib.request.urlopen(HILINK + "/", timeout=2) as r:
                r.read(64)
            print("hilink up")
            return True
        except Exception as e:
            print(f"hilink wait: {e}", flush=True)
            time.sleep(2)
    return False


def serial_ports():
    return sorted(
        glob.glob("/dev/cu.usbmodem*")
        + glob.glob("/dev/cu.HUAWEI*")
        + glob.glob("/dev/tty.usbmodem*")
    )


def at_on(port: str, cmds):
    import serial

    ser = serial.Serial(port, 115200, timeout=1)
    try:
        ser.reset_input_buffer()
        out = {}
        for cmd in cmds:
            ser.write(("AT" + cmd + "\r").encode())
            time.sleep(0.4)
            resp = ser.read(4096)
            out[cmd] = resp
            print(port, cmd, resp[:120])
        return out
    finally:
        ser.close()


def main() -> int:
    pids = usb_pids()
    print("start", [f"{p:04x}" for p in pids] or "NONE")
    if not pids:
        print("plug modem WITHOUT BOOT short; waiting for 1f01/14dc/1442...")
        if not wait_pid({0x1F01, 0x14DC, 0x1442}, 120):
            return 1
        pids = usb_pids()

    if 0x1F01 in pids and 0x14DC not in pids and 0x1442 not in pids:
        mode_switch()
        wait_pid({0x14DC, 0x1442}, 30)

    if not wait_hilink(90):
        print("no hilink web; trying serials directly")
    else:
        print("enable PROJECT mode=0 (then DEBUG=1 fallback)")
        post_mode(MODE_PROJECT)
        time.sleep(3)
        if not serial_ports():
            post_mode(MODE_DEBUG)
            time.sleep(3)
        wait_pid({0x1442, 0x14DC, 0x1506}, 30)

    ports = []
    for _ in range(30):
        ports = serial_ports()
        print("serials", ports)
        if ports:
            break
        time.sleep(1)
    if not ports:
        print("no serial ports after project mode")
        return 2

    for port in ports:
        try:
            r = at_on(port, ["I", "^U2DIAG?", "^U2DIAG=0", "^U2DIAG?", "^RESET"])
            if any(b"OK" in v for v in r.values()):
                print("done via", port)
                return 0
        except Exception as e:
            print(port, "fail", e)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
