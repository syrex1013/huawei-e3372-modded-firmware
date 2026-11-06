#!/usr/bin/env python3
"""E3372 engineering client — HTTP API + AT serial access."""
from __future__ import annotations
import argparse, hashlib, base64, re, sys, time
import http.cookiejar, urllib.request, urllib.parse

BASE = "http://192.168.8.1"
TIMEOUT = 10

_jar = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))


def _xml_get(text: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>([^<]*)</{tag}>", text)
    return m.group(1) if m else None


def http_get(path: str, csrf: str = "") -> str:
    req = urllib.request.Request(BASE + path)
    if csrf:
        req.add_header("__RequestVerificationToken", csrf)
        req.add_header("_ResponseSource", "Broswer")
    with _opener.open(req, timeout=TIMEOUT) as r:
        return r.read().decode()


def http_post(path: str, body: str, csrf: str = "", content_type: str = "text/xml") -> str:
    data = body.encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", content_type)
    if csrf:
        req.add_header("__RequestVerificationToken", csrf)
        req.add_header("_ResponseSource", "Broswer")
    with _opener.open(req, timeout=TIMEOUT) as r:
        return r.read().decode()


def get_token() -> str:
    txt = http_get("/api/webserver/SesTokInfo")
    tok = _xml_get(txt, "TokInfo")
    ses = _xml_get(txt, "SesInfo")
    if not tok:
        raise RuntimeError(f"No token: {txt}")
    if ses and ses.startswith("SessionID="):
        # SesTokInfo returns session in XML body, not Set-Cookie header; inject manually
        ck = http.cookiejar.Cookie(
            0, "SessionID", ses[len("SessionID="):], None, False,
            "192.168.8.1", False, False, "/", False, False, None, False, None, None, {}
        )
        _jar.set_cookie(ck)
    print(f"[+] CSRF token: {tok}")
    return tok


def login(csrf: str, username: str = "admin", password: str = "admin") -> str:
    # Encoding from main.js line 5397:
    # psd = base64(SHA256(username + base64(SHA256(password)) + csrf_token))
    step1 = hashlib.sha256(password.encode()).hexdigest()
    step2 = base64.b64encode(step1.encode()).decode()
    step3 = hashlib.sha256((username + step2 + csrf).encode()).hexdigest()
    pw_b64 = base64.b64encode(step3.encode()).decode()
    xml = f'<?xml version="1.0" encoding="UTF-8"?><request><Username>{username}</Username><Password>{pw_b64}</Password><password_type>4</password_type></request>'
    r = http_post("/api/user/login", xml, csrf)
    print(f"[{'+'if 'OK' in r else '-'}] Login: {r.strip()}")
    return csrf


def get_mode(csrf: str) -> str:
    txt = http_get("/api/device/mode", csrf)
    m = _xml_get(txt, "mode")
    print(f"[+] Mode: {m} ({'DEBUG' if m=='1' else 'NORMAL' if m=='0' else '?'})")
    return m or ""


def set_mode(csrf: str, mode: int) -> None:
    xml = f'<?xml version="1.0" encoding="UTF-8"?><request><mode>{mode}</mode></request>'
    r = http_post("/api/device/mode", xml, csrf)
    print(f"[{'+'if 'OK' in r else '-'}] set_mode({mode}): {r.strip()}")


def get_info(csrf: str) -> dict:
    out = {}
    for path in ["/api/device/information", "/api/device/basic_information"]:
        txt = http_get(path, csrf)
        for tag in ["Imei", "HardwareVersion", "SoftwareVersion", "WebUIVersion",
                    "MacAddress1", "classify", "DeviceName", "workmode"]:
            v = _xml_get(txt, tag)
            if v:
                out[tag] = v
    for k, v in out.items():
        print(f"    {k}: {v}")
    return out


def nvram_read(nv_id: str) -> str:
    """Unauthenticated NVRAM read via /api/nvramul.cgi."""
    body = f"op=read&nvid={urllib.parse.quote(nv_id)}"
    r = http_post("/api/nvramul.cgi", body, content_type="application/x-www-form-urlencoded")
    print(f"[+] NVRAM read({nv_id}): {r.strip()}")
    return r


def nvram_write(nv_id: str, value: str) -> str:
    body = f"op=write&nvid={urllib.parse.quote(nv_id)}&val={urllib.parse.quote(value)}"
    r = http_post("/api/nvramul.cgi", body, content_type="application/x-www-form-urlencoded")
    print(f"[{'+'if 'OK' in r else '-'}] NVRAM write({nv_id}={value}): {r.strip()}")
    return r


def send_at_via_control(csrf: str, cmd: str) -> str:
    """Try to relay AT command through api/device/control."""
    xml = f'<?xml version="1.0" encoding="UTF-8"?><request><Control>{cmd}\r</Control></request>'
    r = http_post("/api/device/control", xml, csrf)
    tag = "+" if "OK" in r and "ERROR" not in r else "-"
    print(f"[{tag}] AT> {cmd}\n     < {r.strip()}")
    return r


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("token", help="Get CSRF token")
    p_login = sub.add_parser("login", help="Login and get token")
    p_login.add_argument("--user", default="admin")
    p_login.add_argument("--pass", default="admin", dest="password")

    sub.add_parser("info", help="Dump device identity")
    sub.add_parser("mode", help="Get current device mode")

    p_setm = sub.add_parser("setmode", help="Set device mode (0=normal 1=debug)")
    p_setm.add_argument("mode", type=int, choices=[0, 1])

    p_nv = sub.add_parser("nvram", help="NVRAM read/write (no auth)")
    p_nv.add_argument("op", choices=["read", "write"])
    p_nv.add_argument("id", help="NV ID e.g. 0x0001")
    p_nv.add_argument("value", nargs="?", default="", help="Value for write")

    p_at = sub.add_parser("at", help="Send AT via device/control relay")
    p_at.add_argument("command", help='e.g. "AT^U2DIAG?"')
    p_at.add_argument("--user", default="admin")
    p_at.add_argument("--pass", default="admin", dest="password")

    p_debug = sub.add_parser("debug", help="Full debug mode sequence: token+login+mode1")
    p_debug.add_argument("--user", default="admin")
    p_debug.add_argument("--pass", default="admin", dest="password")

    args = ap.parse_args()

    if args.cmd == "token":
        get_token()

    elif args.cmd == "login":
        csrf = get_token()
        login(csrf, args.user, args.password)

    elif args.cmd == "info":
        csrf = get_token()
        get_info(csrf)

    elif args.cmd == "mode":
        csrf = get_token()
        get_mode(csrf)

    elif args.cmd == "setmode":
        csrf = get_token()
        set_mode(csrf, args.mode)

    elif args.cmd == "nvram":
        if args.op == "read":
            nvram_read(args.id)
        else:
            if not args.value:
                ap.error("value required for write")
            nvram_write(args.id, args.value)

    elif args.cmd == "at":
        csrf = get_token()
        login(csrf, args.user, args.password)
        csrf = get_token()
        send_at_via_control(csrf, args.command)

    elif args.cmd == "debug":
        print("[*] Full debug mode sequence")
        csrf = get_token()
        login(csrf, args.user, args.password)
        time.sleep(0.5)
        csrf = get_token()  # re-fetch after login
        print("[*] Current state:")
        get_mode(csrf)
        print("[*] Enabling debug mode (mode=1)...")
        set_mode(csrf, 1)
        time.sleep(1.0)
        get_mode(csrf)

    else:
        ap.print_help()


if __name__ == "__main__":
    main()
