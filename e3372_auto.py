#!/usr/bin/env python3
"""One-command E3372 14dc→1506 automation. Tries paths in order:
  A) MAC fix → HiLink web U2DIAG=0 (no BOOT-short)
  B) SCSI CBW mode-switch (no BOOT-short)
  C) BOOT-short HDLC flash (Strategy B: zero nvimg/nvbacklte, patch nvdload)
Run: sudo python3 e3372_re/e3372_auto.py
"""
from __future__ import annotations

import ctypes
import ctypes.util
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import usb.backend.libusb1
import usb.core
import usb.util

ROOT = Path(__file__).resolve().parent
PY = sys.executable
LIBUSB = "/opt/homebrew/lib/libusb-1.0.dylib"
VID = 0x12D1
LOG = []


def log(msg: str) -> None:
    print(msg, flush=True)
    LOG.append(msg)


def be():
    return usb.backend.libusb1.get_backend(
        find_library=lambda _x: ctypes.util.find_library("usb-1.0") or LIBUSB
    )


def _devs():
    return list(usb.core.find(find_all=True, idVendor=VID, backend=be()) or [])  # type: ignore[arg-type]


def pids():
    return [f"{d.idProduct:04x}" for d in _devs()]  # type: ignore[union-attr]


def wait_pid(pid: int, timeout: float) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pid in [d.idProduct for d in _devs()]:  # type: ignore[union-attr]
            return True
        time.sleep(1)
    return False


# ── Path A: MAC fix + HiLink web ──────────────────────────────────────────────

def path_a() -> bool:
    log("\n══ PATH A: MAC fix + HiLink web ══")
    # Change en12 MAC so ARP frames no longer appear self-originated
    try:
        rc = subprocess.call(["ifconfig", "en12", "ether", "02:00:de:ad:be:ef"])
        log(f"ifconfig en12 ether: rc={rc}")
    except Exception as e:
        log(f"ifconfig: {e}"); return False

    time.sleep(1)

    # Flush stale ARP entry
    subprocess.call(["arp", "-d", "192.168.8.1"], stderr=subprocess.DEVNULL)

    # Wait for ARP to resolve (up to 5s)
    for _ in range(10):
        result = subprocess.run(["ping", "-c1", "-W", "500", "192.168.8.1"],
                                capture_output=True)
        if result.returncode == 0:
            break
        time.sleep(0.5)
    else:
        log("PATH A: 192.168.8.1 still unreachable after MAC fix")
        return False

    log("192.168.8.1 reachable!")

    # First get CSRF token
    token = None
    try:
        req = urllib.request.Request("http://192.168.8.1/api/webserver/SesTokInfo")
        with urllib.request.urlopen(req, timeout=3) as r:
            body = r.read().decode()
            import re
            m = re.search(r"<TokInfo>([^<]+)</TokInfo>", body)
            if m:
                token = m.group(1)
                log(f"CSRF token: {token[:16]}…")
    except Exception as e:
        log(f"SesTokInfo: {e}")

    hdrs = {"__RequestVerificationToken": token or "", "Content-Type": "application/x-www-form-urlencoded"}

    # Set project mode 0 (stick mode)
    try:
        data = b'<?xml version="1.0"?><request><workmode>0</workmode></request>'
        req = urllib.request.Request("http://192.168.8.1/api/device/mode",
                                     data=data, headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=3) as r:
            log(f"mode POST: {r.read().decode()[:80]}")
    except Exception as e:
        log(f"mode POST: {e}")

    # Trigger reboot
    try:
        data = b'<?xml version="1.0"?><request><Control>1</Control></request>'
        req = urllib.request.Request("http://192.168.8.1/api/device/control",
                                     data=data, headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=3) as r:
            log(f"reboot POST: {r.read().decode()[:80]}")
    except Exception as e:
        log(f"reboot POST: {e}")

    log("Waiting 15s for reboot…")
    time.sleep(15)
    cur = pids()
    log(f"PIDs after reboot: {cur}")
    return "1506" in cur


# ── Path B: SCSI CBW mode-switch ──────────────────────────────────────────────

SCSI_MSGS = [
    bytes.fromhex("55534243123456780000000000000011062000000100000000000000000000"),
    bytes.fromhex("55534243123456780000000000000011060000000000000000000000000000"),
    bytes.fromhex("55534243123456780000000000000011062000000101000000000000000000"),
]


def path_b() -> bool:
    log("\n══ PATH B: SCSI CBW mode-switch ══")
    dev = usb.core.find(idVendor=VID, idProduct=0x14DC, backend=be())
    if dev is None:
        log("no 14dc"); return False

    _lib = ctypes.CDLL(LIBUSB)
    try:
        dev.set_configuration()  # type: ignore[union-attr]
    except Exception:
        pass

    try:
        hnd = dev._ctx.handle.handle  # type: ignore[union-attr]
        rc = _lib.libusb_detach_kernel_driver(hnd, 2)
        log(f"detach intf2: rc={rc}")
        if rc not in (0, -6):
            log("detach failed"); return False
    except Exception as e:
        log(f"detach: {e}"); return False

    try:
        usb.util.claim_interface(dev, 2)
        log("claimed intf2")
    except Exception as e:
        log(f"claim: {e}"); return False

    switched = False
    for i, msg in enumerate(SCSI_MSGS):
        try:
            n = dev.write(0x03, msg, 2000)  # type: ignore[union-attr]
            log(f"msg{i}: wrote {n}")
            time.sleep(0.2)
            try:
                log(f"  resp: {bytes(dev.read(0x84, 64, 800)).hex()}")  # type: ignore[union-attr]
            except Exception:
                pass
        except Exception as e:
            log(f"msg{i}: {e}")
        time.sleep(1)
        cur = pids()
        log(f"  PIDs: {cur}")
        if "14dc" not in cur:
            switched = True
            break

    try:
        usb.util.release_interface(dev, 2)
    except Exception:
        pass
    return switched


# ── Path C: BOOT-short HDLC flash (Strategy B) ───────────────────────────────

def path_c() -> bool:
    log("\n══ PATH C: HDLC flash (Strategy B) ══")
    log(">>> PHYSICAL ACTION REQUIRED: short BOOT→GND while plugging USB <<<")
    log("flash_nvfix.py will wait up to 3 min for 12d1:1443…")
    # flash_nvfix.py handles: 1443 wait → usblsafe load → 1c05 wait → HDLC flash
    rc = subprocess.call([PY, str(ROOT / "flash_nvfix.py")])
    return rc == 0


# ── Path D: if 1f01 after B/C, mode-switch ───────────────────────────────────

def maybe_1f01() -> bool:
    if "1f01" in pids():
        log("1f01 detected → running mode_switch_1f01.py")
        rc = subprocess.call([PY, str(ROOT / "mode_switch_1f01.py")])
        time.sleep(5)
        return "1506" in pids()
    return False


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> int:
    log(f"e3372_auto.py  PIDs at start: {pids()}")

    if "1506" in pids():
        log("Already 1506!"); return probe()

    # Try A then B then C
    for fn, name in [(path_a, "A"), (path_b, "B"), (path_c, "C")]:
        ok = fn()
        time.sleep(3)
        cur = pids()
        log(f"Path {name} done. PIDs: {cur}")
        if "1506" in cur:
            log("SUCCESS: 1506 enumerated!")
            return probe()
        if "1f01" in cur and maybe_1f01():
            log("SUCCESS: 1f01→1506!")
            return probe()
        if ok:
            log(f"Path {name} reported success but 1506 not seen — continuing")
        else:
            log(f"Path {name} failed")

    log("\nFAILED: all paths exhausted. Modem still: " + str(pids()))
    return 1


def probe() -> int:
    log("\n── Running probe_rf_at.py ──")
    rc = subprocess.call([PY, str(ROOT / "probe_rf_at.py")])
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
