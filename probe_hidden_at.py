#!/usr/bin/env python3
"""Probe E3372 for hidden/undocumented AT commands found in APP.bin strings analysis.

Commands discovered via firmware RE of 06-005a0000-APP.bin (22.298.03.02.965).
Run after normal HiLink boot (PID 14dc) when AT port is up.

Usage:
    python3 probe_hidden_at.py [--port /dev/tty.usbmodem*] [--smut-max 10] [--write-coredebug]
"""
from __future__ import annotations
import argparse, glob, time, sys
import serial

TIMEOUT = 2.0
BANNER = "=" * 60

# ---------------------------------------------------------------------------
# Read-only probes — safe to run unconditionally
# ---------------------------------------------------------------------------
QUERY_CMDS: list[tuple[str, str]] = [
    # (AT command, description)
    ("AT^PHYNUM?",          "Physical number (IMEI source)"),
    ("AT^SCID",             "Security card ID"),
    ("AT^HVRDH?",           "HW version read/hide flag"),
    ("AT^SMUT?",            "Speaker/mode mute state"),
    ("AT^U2DIAG?",          "Current USB diagnostic mode value"),
    ("AT^NVRSTSTTS",        "NV restore status"),
    ("AT^DATALOCK?",        "Data lock state"),
    ("AT^CARDLOCK?",        "Card lock state (+ unlock attempts remaining)"),
    ("AT^TRUSTNUM=?",       "Trusted number list"),
    ("AT^LTEMEASMODE?",     "LTE measurement mode"),
    ("AT^WAKEUPCFG?",       "M2M wake-up config"),
    ("AT^WAKEUPIN?",        "Wake-up input state"),
    ("AT^INFORBU",          "Info backup query"),
    ("AT^NORSTFACT",        "No-restore-factory status"),
    ("AT^EARST",            "Engineering/emergency reset status"),
    ("AT^NVBACKUP",         "NV backup trigger (may write)"),
    ("AT^APWEBADMIN?",      "Web admin config"),
    ("AT^APWEBUSERD?",      "Web user data"),
    ("AT^RFSWITCH?",        "RF switch state"),
    ("AT^HFREQINFO?",       "Frequency info (band/channel)"),
    ("AT^HOPARASET?",       "Handover RSRP/SINR thresholds"),
    ("AT^WGNSS?",           "GNSS/GPS type"),
    ("AT^GPSTYPE?",         "GPS type (alias)"),
    ("AT^WPCAP?",           "GPS capability"),
    ("AT^WPDOM?",           "GPS operation mode"),
    ("AT^WPQOS?",           "GPS QoS"),
    ("AT^WPURL?",           "GPS server URL"),
    ("AT^CSDFLT",           "CS default (voice codec?)"),
    ("AT^ECLSTAT?",         "eCall state"),
    ("AT^TEMPPRT?",         "Temperature protect"),
    ("AT^DSFLOWQRY",        "Data flow stats"),
    ("AT^HCSQ?",            "Signal quality (HiLink ext)"),
    ("AT^LTERSRP?",         "LTE RSRP/RSRQ"),
    ("AT^LTESCINFO?",       "LTE serving cell info"),
    ("AT^CECELLID?",        "Cell ID (PLMN/CI/PCI/TAC)"),
    ("AT^ANLEVEL?",         "Antenna level detail"),
    ("AT^ANQUERY?",         "Antenna query"),
    ("AT^MEID",             "MEID (CDMA hardware ID)"),
    ("AT^ICCID",            "ICCID raw"),
    ("AT^SKU?",             "SKU / SIM lock variant"),
    ("AT^PRLVER",           "PRL version"),
    ("AT^HWVER",            "Hardware version string"),
    ("AT^FHVER",            "Factory hardware version"),
    ("AT^HVER",             "Hardware version (alt)"),
    ("AT^VERSION?",         "Firmware version detail"),
    ("AT^SYSINFOEX",        "Extended system info"),
    ("AT^GETPORTMODE",      "Current port mode"),
    ("AT^NDISSTATQRY?",     "NDIS status"),
    ("AT^MODE?",            "System mode"),
    ("AT^PLMN?",            "PLMN"),
    ("AT^PLMNSELEINFO?",    "PLMN selection info"),
    ("AT^CURC=?",           "Unsolicited result codes list"),
    ("AT^USSDMODE?",        "USSD mode"),
    ("AT^APDIALM?",         "AP dial mode"),
    ("AT^APDIALMODE?",      "AP dial mode (alt)"),
    ("AT^APLANADDR?",       "AP LAN address"),
    ("AT^APMTU?",           "AP MTU"),
    ("AT^APCHG?",           "AP charger state"),
    ("AT^APBATLVL?",        "AP battery level"),
    ("AT^APTIMEZONE?",      "AP timezone"),
    ("AT^APVER?",           "AP version"),
    ("AT^APPWRONTIME?",     "AP power-on time counters"),
    ("AT^APTHROUGHPUT?",    "AP throughput stats"),
    ("AT^FASTDORM?",        "Fast dormancy"),
    ("AT^SMUF?",            "SMS UDH format?"),
    ("AT^HSMF?",            "HCSQ message format?"),
    ("AT^HCMGF?",           "HCSQ message format (alt)"),
    ("AT^HCPMS?",           "HCSQ preferred message storage"),
    ("AT^CMSR?",            "SMS read tag"),
    ("AT^FWF",              "Flash write force?"),
    ("AT^RSIM?",            "Remote SIM state"),
    ("AT^SOCKETCONT?",      "Socket context"),
    ("AT^PPPD?",            "PPP state"),
    ("AT^DNSP?",            "Primary DNS"),
    ("AT^DNSS?",            "Secondary DNS"),
    ("AT^DHCP?",            "DHCP address info"),
    ("AT^DHCPV6?",          "DHCPv6 info"),
    ("AT^IPV6CAP?",         "IPv6 capability"),
    ("AT^APIPRDALL?",       "IP routing table (all)"),
    ("AT^APPFRALL?",        "Port forwarding rules (all)"),
    ("AT^APPTRALL?",        "Port trigger rules (all)"),
    ("AT^APPROFALL?",       "APN profiles (all)"),
    ("AT^APDMZ?",           "DMZ config"),
    ("AT^EONS?",            "Enhanced Operator Name String"),
    ("AT^STSF?",            "SIM toolkit status"),
    ("AT^WPCAP?",           "GPS/WLAN capability"),
    ("AT^WPDFR?",           "GPS drift info"),
]


def find_port() -> str | None:
    patterns = [
        "/dev/tty.usbmodem*",
        "/dev/ttyUSB*",
        "/dev/cu.usbmodem*",
    ]
    for p in patterns:
        hits = sorted(glob.glob(p))
        if hits:
            return hits[-1]  # prefer last (AT port is usually highest)
    return None


def at_cmd(ser: serial.Serial, cmd: str, delay: float = TIMEOUT) -> str:
    ser.reset_input_buffer()
    ser.write((cmd + "\r\n").encode())
    time.sleep(0.05)
    resp = b""
    deadline = time.monotonic() + delay
    while time.monotonic() < deadline:
        chunk = ser.read(ser.in_waiting or 1)
        resp += chunk
        if b"OK\r\n" in resp or b"ERROR\r\n" in resp or b"NO CARRIER\r\n" in resp:
            break
        if chunk:
            deadline = time.monotonic() + 0.3  # extend on data
    return resp.decode(errors="replace").strip()


def probe_smut(ser: serial.Serial, max_n: int) -> None:
    print(f"\n{BANNER}")
    print("SMUT mode probe (AT^SMUT=n, n=0..{})".format(max_n))
    print(BANNER)
    # first read current
    r = at_cmd(ser, "AT^SMUT?")
    print(f"  current: {r!r}")
    for n in range(max_n + 1):
        r = at_cmd(ser, f"AT^SMUT={n}")
        status = "OK" if "OK" in r and "ERROR" not in r else "ERR"
        print(f"  SMUT={n}: [{status}] {r!r}")
        if "OK" in r and "ERROR" not in r:
            # read back to see what changed
            rb = at_cmd(ser, "AT^SMUT?")
            print(f"         readback: {rb!r}")


def probe_u2diag(ser: serial.Serial) -> None:
    """
    Known U2DIAG values for Huawei Balong:
      0   = modem only (COM ports, no NDIS)
      1   = modem + NDIS (normal HiLink)
      255 = all interfaces exposed (diag+NDIS+AT+modem)
      256 = diagnostic/test mode
    """
    print(f"\n{BANNER}")
    print("U2DIAG current value")
    print(BANNER)
    r = at_cmd(ser, "AT^U2DIAG?")
    print(f"  current: {r!r}")
    print("  (to change: AT^U2DIAG=<val> — device reboots; do NOT run blind)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", default=None, help="Serial port (auto-detect if omitted)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--smut-max", type=int, default=0,
                    help="Probe AT^SMUT=0..N (default: 0 = query only, no write)")
    ap.add_argument("--write-coredebug", action="store_true",
                    help="Print curl command to create /data/coredebug via WebUI (manual step)")
    ap.add_argument("--out", default=None, help="Write results to file")
    args = ap.parse_args()

    port = args.port or find_port()
    if not port:
        sys.exit("No serial port found. Connect modem and pass --port.")
    print(f"Port: {port}  Baud: {args.baud}")

    out = open(args.out, "w") if args.out else sys.stdout
    _orig_stdout = sys.stdout
    if args.out:
        sys.stdout = out

    try:
        with serial.Serial(port, args.baud, timeout=1.0) as ser:
            # handshake
            r = at_cmd(ser, "ATE0")
            print(f"Handshake: {r!r}")

            print(f"\n{BANNER}")
            print("HIDDEN AT COMMAND PROBE — E3372s-152 — 22.298.03.02.965")
            print(BANNER)

            for cmd, desc in QUERY_CMDS:
                r = at_cmd(ser, cmd)
                ok = "OK" in r and "ERROR" not in r
                tag = "+" if ok else "-"
                print(f"[{tag}] {cmd:<30} {desc}")
                if ok or any(x in r for x in ["^", "+", "ERROR"]):
                    for line in r.splitlines():
                        if line.strip():
                            print(f"     {line}")
                print()

            if args.smut_max > 0:
                probe_smut(ser, args.smut_max)
            else:
                print(f"\n{BANNER}")
                print("SMUT query only (pass --smut-max N to probe writes)")
                print(BANNER)
                r = at_cmd(ser, "AT^SMUT?")
                print(f"  AT^SMUT? → {r!r}")

            probe_u2diag(ser)

    finally:
        if args.out:
            sys.stdout = _orig_stdout
            out.close()
            print(f"Results: {args.out}")

    if args.write_coredebug:
        print(f"\n{BANNER}")
        print("CORE DUMP ENABLE via WebUI")
        print(BANNER)
        print("""
The startup script checks: if busybox [ -e /data/coredebug ]
  then ulimit -c unlimited && core pattern → /online/log/core-%e-%p-%t

To enable (requires active WebUI session — grab session token first):
  1. GET http://192.168.8.1/api/device/information  → note <SesInfo> token
  2. POST http://192.168.8.1/api/sdcard/backup with crafted XML
     (no direct file-write API exposed in standard WebUI; needs shell access)

Alternative: flash a modified System.bin with /data/coredebug baked in,
or use AT^APCONNST to expose a management shell if open.

SMUT mode 1 or 2 may expose a debug shell — probe with --smut-max 5 first.
""")


if __name__ == "__main__":
    main()
