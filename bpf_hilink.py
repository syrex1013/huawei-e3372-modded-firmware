#!/usr/bin/env python3
"""Use BPF (no root, user is in access_bpf group) to:
1. Probe modem ARP with spoofed src MAC (bypasses duplicate-MAC ARP failure)
2. If modem responds, implement raw TCP+HTTP to POST mode-switch to HiLink API
3. If successful: reboot modem → expect 1506 on next enumeration
"""
from __future__ import annotations

import fcntl
import os
import select
import struct
import sys
import time

# ── BPF ioctl constants (macOS) ────────────────────────────────────────────────
BIOCGBLEN     = 0x40044266
BIOCSBLEN     = 0xC0044266
BIOCSETIF     = 0x8020426c
BIOCSHDRCMPLT = 0x80044275
BIOCPROMISC   = 0x20004269
BIOCIMMEDIATE = 0x80044270

# ── Network constants ──────────────────────────────────────────────────────────
IFACE      = "en12"
OUR_FAKE   = bytes([0x02, 0x00, 0xDE, 0xAD, 0xBE, 0xEF])   # spoofed src MAC
OUR_IP     = bytes([192, 168, 8, 100])
MODEM_IP   = bytes([192, 168, 8, 1])
BCAST_MAC  = bytes([0xFF] * 6)

ETH_ARP  = 0x0806
ETH_IP   = 0x0800
IP_TCP   = 6

# ── BPF helpers ───────────────────────────────────────────────────────────────

def open_bpf() -> int:
    for i in range(256):
        path = f"/dev/bpf{i}"
        try:
            fd = os.open(path, os.O_RDWR)
            print(f"opened {path}")
            return fd
        except OSError as e:
            if e.errno == 13:   # EACCES - no permission
                raise PermissionError("Not in access_bpf group") from e
            # EBUSY = in use, ENOENT = doesn't exist → try next
    raise RuntimeError("No BPF device available")


def setup_bpf(iface: str) -> tuple[int, int]:
    fd = open_bpf()
    # Set buffer size
    fcntl.ioctl(fd, BIOCSBLEN, struct.pack("I", 65536))
    buflen = struct.unpack("I", fcntl.ioctl(fd, BIOCGBLEN, b"\x00" * 4))[0]
    # Bind interface (struct ifreq: 16-byte name + 16 bytes padding)
    ifreq = iface.encode()[:15] + b"\x00" * (32 - len(iface[:15]))
    fcntl.ioctl(fd, BIOCSETIF, ifreq)
    # Promiscuous (capture all frames)
    fcntl.ioctl(fd, BIOCPROMISC, 0)
    # Immediate mode
    fcntl.ioctl(fd, BIOCIMMEDIATE, struct.pack("I", 1))
    # Header complete: kernel does NOT overwrite our src MAC
    fcntl.ioctl(fd, BIOCSHDRCMPLT, struct.pack("I", 1))
    return fd, buflen


def bpf_send(fd: int, pkt: bytes) -> None:
    os.write(fd, pkt)


def bpf_read_packets(fd: int, buflen: int, timeout: float) -> list[bytes]:
    pkts = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        rem = deadline - time.time()
        r, _, _ = select.select([fd], [], [], min(rem, 0.2))
        if not r:
            continue
        raw = os.read(fd, buflen)
        off = 0
        while off < len(raw):
            if off + 18 > len(raw):
                break
            # bpf_hdr: tv_sec(4) tv_usec(4) caplen(4) datalen(4) hdrlen(2)
            bh = struct.unpack_from("<IIIIh", raw, off)
            _sec, _usec, caplen, _datalen, hdrlen = bh
            if hdrlen <= 0 or caplen <= 0:
                break
            pkt = raw[off + hdrlen: off + hdrlen + caplen]
            off = off + hdrlen + ((caplen + 3) & ~3)
            if pkt:
                pkts.append(pkt)
    return pkts


# ── Packet builders ───────────────────────────────────────────────────────────

def eth(dst: bytes, src: bytes, etype: int, payload: bytes) -> bytes:
    return dst + src + struct.pack(">H", etype) + payload


def arp_request(src_mac: bytes, src_ip: bytes, tgt_ip: bytes) -> bytes:
    hdr = struct.pack(">HHBBH", 1, 0x0800, 6, 4, 1)
    return hdr + src_mac + src_ip + bytes(6) + tgt_ip


def ip4(src: bytes, dst: bytes, proto: int, payload: bytes, id_: int = 1) -> bytes:
    tot = 20 + len(payload)
    hdr = struct.pack(">BBHHHBBH4s4s",
                      0x45, 0, tot, id_, 0x40 << 8, 64, proto, 0, src, dst)
    csum = ip_checksum(hdr)
    return hdr[:10] + struct.pack(">H", csum) + hdr[12:] + payload


def ip_checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    s = sum(struct.unpack_from(f">{len(data)//2}H", data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def tcp_seg(src_ip: bytes, dst_ip: bytes,
            sport: int, dport: int, seq: int, ack: int,
            flags: int, payload: bytes, window: int = 65535) -> bytes:
    """Build TCP segment with checksum."""
    data_off = (5 << 4)
    seg = struct.pack(">HHIIBBHH",
                      sport, dport, seq, ack, data_off, flags, window, 0) + b"\x00\x00" + payload
    # Pseudo header for checksum
    ph = src_ip + dst_ip + struct.pack(">BBH", 0, IP_TCP, len(seg))
    csum = ip_checksum(ph + seg)
    return seg[:16] + struct.pack(">H", csum) + seg[18:]


# ── Phase 1: ARP probe ────────────────────────────────────────────────────────

def arp_discover(fd: int, buflen: int) -> bytes | None:
    """Send ARP request with fake src MAC; return modem's MAC if it replies."""
    print(f"Sending ARP request: who has {'.'.join(map(str,MODEM_IP))}?"
          f" (src MAC {':'.join(f'{b:02x}' for b in OUR_FAKE)})")
    pkt = eth(BCAST_MAC, OUR_FAKE, ETH_ARP, arp_request(OUR_FAKE, OUR_IP, MODEM_IP))

    for attempt in range(5):
        bpf_send(fd, pkt)
        pkts = bpf_read_packets(fd, buflen, 1.0)
        for p in pkts:
            if len(p) < 42:
                continue
            etype = struct.unpack(">H", p[12:14])[0]
            if etype != ETH_ARP:
                continue
            opcode = struct.unpack(">H", p[20:22])[0]
            sender_mac = p[22:28]
            sender_ip  = p[28:32]
            if opcode == 2 and sender_ip == MODEM_IP:
                print(f"ARP reply from {':'.join(f'{b:02x}' for b in sender_mac)}"
                      f" ({'.'.join(map(str,sender_ip))})")
                return sender_mac
        print(f"  attempt {attempt+1}: no reply")
    return None


# ── Phase 2: Raw TCP HTTP to HiLink API ───────────────────────────────────────

SYN   = 0x02
ACK   = 0x10
PUSH  = 0x08
FIN   = 0x01
RST   = 0x04

class TCPState:
    def __init__(self) -> None:
        self.sport = 54321
        self.seq   = 0x12345678
        self.ack   = 0
        self.connected = False


def raw_http_get(fd: int, buflen: int, modem_mac: bytes, url_path: str,
                 method: str = "GET", body: bytes = b"",
                 extra_headers: str = "") -> bytes | None:
    """Perform a raw TCP HTTP request via BPF. Returns response body or None."""
    state = TCPState()
    dport = 80

    def send_ip(tcp_payload: bytes, flags: int, payload: bytes = b"") -> None:
        seg = tcp_seg(OUR_IP, MODEM_IP, state.sport, dport,
                      state.seq, state.ack, flags, payload)
        pkt = eth(modem_mac, OUR_FAKE, ETH_IP, ip4(OUR_IP, MODEM_IP, IP_TCP, seg))
        bpf_send(fd, pkt)

    def next_ip_pkt(timeout: float = 2.0) -> bytes | None:
        pkts = bpf_read_packets(fd, buflen, timeout)
        for p in pkts:
            if len(p) < 34:
                continue
            if struct.unpack(">H", p[12:14])[0] != ETH_IP:
                continue
            if p[23] != IP_TCP:
                continue
            dip = p[30:34]
            if dip != OUR_IP:
                continue
            ihl = (p[14] & 0x0F) * 4
            tcp = p[14 + ihl:]
            if len(tcp) < 20:
                continue
            sport_r, dport_r = struct.unpack(">HH", tcp[0:4])
            if sport_r != dport or dport_r != state.sport:
                continue
            return p
        return None

    # SYN
    print(f"TCP SYN → {'.'.join(map(str,MODEM_IP))}:{dport}")
    send_ip(b"", SYN)
    state.seq += 1

    # SYN-ACK
    pkt = next_ip_pkt(3.0)
    if pkt is None:
        print("no SYN-ACK"); return None
    ihl = (pkt[14] & 0x0F) * 4
    tcp = pkt[14 + ihl:]
    flags_r = tcp[13]
    if not (flags_r & SYN) or not (flags_r & ACK):
        print(f"unexpected flags {flags_r:#x}"); return None
    server_seq = struct.unpack(">I", tcp[4:8])[0]
    state.ack = server_seq + 1
    print(f"SYN-ACK received, server_seq={server_seq:#x}")

    # ACK
    send_ip(b"", ACK)

    # HTTP request
    req_line = f"{method} {url_path} HTTP/1.0\r\nHost: 192.168.8.1\r\n"
    if extra_headers:
        req_line += extra_headers
    if body:
        req_line += f"Content-Length: {len(body)}\r\nContent-Type: text/xml\r\n"
    req_line += "\r\n"
    http_payload = req_line.encode() + body
    send_ip(b"", PUSH | ACK, http_payload)
    state.seq += len(http_payload)
    print(f"HTTP {method} {url_path} sent ({len(http_payload)} bytes)")

    # Collect response
    response = b""
    deadline = time.time() + 5.0
    while time.time() < deadline:
        pkt = next_ip_pkt(1.0)
        if pkt is None:
            break
        ihl = (pkt[14] & 0x0F) * 4
        tcp = pkt[14 + ihl:]
        doff = (tcp[12] >> 4) * 4
        data = tcp[doff:]
        flags_r = tcp[13]
        srv_seq = struct.unpack(">I", tcp[4:8])[0]
        if data:
            response += data
            state.ack = srv_seq + len(data)
            send_ip(b"", ACK)
        if flags_r & FIN:
            state.ack += 1
            send_ip(b"", ACK | FIN)
            state.seq += 1
            break

    # RST/FIN to clean up
    send_ip(b"", RST)
    return response or None


# ── Phase 3: HiLink API calls ─────────────────────────────────────────────────

def hilink_request(fd: int, buflen: int, modem_mac: bytes,
                   path: str, body: bytes | None = None,
                   token: str | None = None) -> bytes | None:
    hdrs = ""
    if token:
        hdrs += f"__RequestVerificationToken: {token}\r\n"
    method = "POST" if body is not None else "GET"
    resp = raw_http_get(fd, buflen, modem_mac, path,
                        method=method, body=body or b"",
                        extra_headers=hdrs)
    if resp:
        # strip HTTP headers
        if b"\r\n\r\n" in resp:
            return resp.split(b"\r\n\r\n", 1)[1]
        return resp
    return None


def main() -> int:
    fd, buflen = setup_bpf(IFACE)
    print(f"BPF open, buflen={buflen}")

    # Phase 1: discover modem MAC
    modem_mac = arp_discover(fd, buflen)
    if modem_mac is None:
        print("FAILED: modem did not reply to ARP — IP stack genuinely dead")
        print("Must use BOOT-short flash path (requires sudo)")
        return 1

    print(f"\nModem MAC discovered: {':'.join(f'{b:02x}' for b in modem_mac)}")

    # Phase 2: get CSRF token
    import re
    print("\nFetching CSRF token…")
    resp = hilink_request(fd, buflen, modem_mac, "/api/webserver/SesTokInfo")
    token = None
    if resp:
        m = re.search(rb"<TokInfo>([^<]+)</TokInfo>", resp)
        if m:
            token = m.group(1).decode()
            print(f"CSRF token: {token[:20]}…")
    if not token:
        print(f"SesTokInfo response: {(resp or b'')[:120]!r}")
        print("Trying without token…")

    # Phase 3: set device mode to project mode 0 (stick/AT mode)
    mode_xml = b'<?xml version="1.0"?><request><workmode>0</workmode></request>'
    print("\nPosting workmode=0 (stick mode)…")
    resp = hilink_request(fd, buflen, modem_mac, "/api/device/mode",
                          body=mode_xml, token=token)
    print(f"mode response: {(resp or b'')[:120]!r}")

    # Phase 4: reboot
    reboot_xml = b'<?xml version="1.0"?><request><Control>1</Control></request>'
    print("\nPosting reboot…")
    resp = hilink_request(fd, buflen, modem_mac, "/api/device/control",
                          body=reboot_xml, token=token)
    print(f"reboot response: {(resp or b'')[:80]!r}")

    os.close(fd)

    # Phase 5: wait and check PID
    print("\nWaiting 20s for modem to reboot…")
    time.sleep(20)

    import ctypes.util
    import usb.backend.libusb1
    import usb.core
    be = usb.backend.libusb1.get_backend(
        find_library=lambda _: ctypes.util.find_library("usb-1.0") or "/opt/homebrew/lib/libusb-1.0.dylib"
    )
    pids = [f"{d.idProduct:04x}" for d in (usb.core.find(find_all=True, idVendor=0x12D1, backend=be) or [])]  # type: ignore[union-attr]
    print(f"USB PIDs after reboot: {pids}")

    if "1506" in pids:
        print("\nSUCCESS: 1506 enumerated!")
        import subprocess
        return subprocess.call([sys.executable, str(__file__).replace("bpf_hilink.py", "probe_rf_at.py")])
    elif "1f01" in pids:
        print("1f01 → need mode_switch_1f01.py (requires sudo)")
        return 2
    else:
        print(f"Unexpected PIDs: {pids}")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
