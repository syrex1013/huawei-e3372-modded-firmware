#!/usr/bin/env python3 -I
"""Repack E3372 WebUI: inject engineering.html → rebuild CPIO → splice into update binary.

Steps:
  1. Copy extracted CPIO tree from webui_extract/
  2. Compress engineering.html as engineering.html.gz
  3. Rebuild CPIO archive (newc format)
  4. Splice into WebUI update binary at CPIO offset 5754180
  5. Write Update_WEBUI_patched.bin

Usage:
    python3 -I repack_webui.py [--cpio-dir DIR] [--webui-bin PATH] [--out PATH]
"""
from __future__ import annotations
import argparse, gzip, io, subprocess, sys
from pathlib import Path

DEFAULT_WEBUI_BIN = Path("/Users/adrian/Hacking/smsspoof/e3372_re/firmware/webui_mod/Update_WEBUI_17.100.13.01.03_HILINK_Mod1.10_E3372s.bin")
APP_HTML = Path("/Users/adrian/Hacking/smsspoof/e3372_re/webui_mod/app.html")
ENGINEERING_HTML = Path("/Users/adrian/Hacking/smsspoof/e3372_re/engineering.html")
CPIO_OFFSET = 5754180  # confirmed: magic 070701 starts here
WEBUI_PARTITION_LIMIT = 0xF00000  # 15,728,640 bytes (WEBUI partition)

def make_cpio_header(name: str, size: int, mode: int, ino: int, nlink: int = 1) -> bytes:
    """Build a newc (070701) CPIO header."""
    name_b = (name + "\x00").encode()
    name_len = len(name_b)
    # Pad name to 4-byte alignment after header (110 bytes)
    name_pad = (4 - (110 + name_len) % 4) % 4
    hdr = (
        b"070701"
        + f"{ino:08X}".encode()
        + f"{mode:08X}".encode()
        + b"00000000"   # uid
        + b"00000000"   # gid
        + f"{nlink:08X}".encode()
        + b"00000000"   # mtime
        + f"{size:08X}".encode()
        + b"00000000"   # devmajor
        + b"00000000"   # devminor
        + b"00000000"   # rdevmajor
        + b"00000000"   # rdevminor
        + f"{name_len:08X}".encode()
        + b"00000000"   # check
    )
    assert len(hdr) == 110
    return hdr + name_b + b"\x00" * name_pad
def extract_cpio_entry(src: bytes, cpio_start: int, target_name: str) -> bytes | None:
    """Extract payload for target_name from CPIO stream."""
    off = cpio_start
    while off < len(src) - 110:
        if src[off:off+6] != b"070701":
            break
        namesize = int(src[off+94:off+102], 16)
        filesize = int(src[off+54:off+62], 16)
        name = src[off+110:off+110+namesize].rstrip(b"\x00").decode("ascii", "replace")
        name_pad = (4 - (110 + namesize) % 4) % 4
        data_pad = (4 - filesize % 4) % 4 if filesize else 0
        data_start = off + 110 + namesize + name_pad
        if name == target_name:
            return src[data_start:data_start+filesize]
        if name == "TRAILER!!!":
            break
        off = data_start + filesize + data_pad
    return None

def gzip_data(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        gz.write(data)
    return buf.getvalue()



def clone_cpio_with_extras(src: bytes, cpio_start: int, extra_files: dict[str, bytes]) -> bytes:
    """Clone all entries from src CPIO verbatim, inject extras before TRAILER."""
    buf = io.BytesIO()
    off = cpio_start
    ino_next = 2

    while off < len(src) - 110:
        if src[off:off+6] != b"070701":
            break
        namesize = int(src[off+94:off+102], 16)
        filesize = int(src[off+54:off+62], 16)
        name_raw = src[off+110:off+110+namesize]
        name = name_raw.rstrip(b"\x00").decode("ascii", "replace")
        name_pad = (4 - (110 + namesize) % 4) % 4
        data_pad = (4 - filesize % 4) % 4 if filesize else 0
        entry_end = off + 110 + namesize + name_pad + filesize + data_pad
        if name == "TRAILER!!!":
            break
        if name not in extra_files:
            buf.write(src[off:entry_end])
            ino_next += 1
        off = entry_end

    for name, content in extra_files.items():
        hdr = make_cpio_header(name, len(content), 0o100644, ino_next)
        buf.write(hdr)
        buf.write(content)
        pad = (4 - len(content) % 4) % 4
        buf.write(b"\x00" * pad)
        ino_next += 1

    hdr = make_cpio_header("TRAILER!!!", 0, 0, ino_next)
    buf.write(hdr)
    pos = buf.tell()
    pad = (512 - pos % 512) % 512
    buf.write(b"\x00" * pad)
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--webui-bin", default=str(DEFAULT_WEBUI_BIN))
    ap.add_argument("--app-html", default=str(APP_HTML))
    ap.add_argument("--engineering-html", default=str(ENGINEERING_HTML))
    ap.add_argument("--out", default=None)
    ap.add_argument("--cpio-only", action="store_true", help="Write CPIO only, don't splice into binary")
    args = ap.parse_args()

    webui_bin = Path(args.webui_bin)
    app_html = Path(args.app_html)
    eng_html = Path(args.engineering_html)
    out_path = Path(args.out) if args.out else webui_bin.parent / "Update_WEBUI_patched.bin"

    if not webui_bin.exists():
        sys.exit(f"WebUI binary not found: {webui_bin}")
    if not app_html.exists() and not eng_html.exists():
        sys.exit(f"Neither app.html nor engineering.html found: {app_html}")
    # Read original binary first (needed for CPIO extraction, clone and splice)
    print(f"[*] Reading WebUI binary ({webui_bin.stat().st_size:,} bytes) ...")
    orig = webui_bin.read_bytes()

    # Verify CPIO magic
    magic = orig[CPIO_OFFSET:CPIO_OFFSET + 6]
    if magic != b"070701":
        print(f"[!] WARNING: expected '070701' at offset {CPIO_OFFSET}, got {magic!r}")
        idx = orig.find(b"070701")
        if idx < 0:
            sys.exit("CPIO magic not found — check binary.")
        actual_offset = idx
        print(f"    Found at {idx}")
    else:
        actual_offset = CPIO_OFFSET
        print(f"[+] CPIO magic confirmed at offset {actual_offset}")

    # 1. Compress SPA and engineering fallback
    if app_html.exists():
        print(f"[*] Compressing {app_html.name} ...")
        gz_app = gzip_data(app_html.read_bytes())
    else:
        gz_app = None
    print(f"[*] Compressing {eng_html.name} ...")
    raw_html = eng_html.read_bytes()
    gz_eng = gzip_data(raw_html)
    # 2. Modify header.html (insert Engineering navbar tab)
    print("[*] Patching WebApp/common/html/header.html.gz ...")
    raw_hdr = gzip.decompress(extract_cpio_entry(orig, actual_offset, "WebApp/common/html/header.html.gz")).decode("utf-8")
    target_hdr = '<li id="menu_settings">'
    eng_menu_li = '''<li id="menu_engineering">\r\n                    <a id="engineering" href="engineering.html">\r\n                    <span>Engineering</span>\r\n                    </a>\r\n                </li>\r\n                '''
    if target_hdr in raw_hdr:
        raw_hdr = raw_hdr.replace(target_hdr, eng_menu_li + target_hdr, 1)
    gz_hdr = gzip_data(raw_hdr.encode("utf-8"))

    # 3. Modify leftmenu.html (unhide SNTP, add Engineering/Debug/Project/LocalUpdate shortcuts)
    print("[*] Patching WebApp/common/html/leftmenu.html.gz ...")
    raw_left = gzip.decompress(extract_cpio_entry(orig, actual_offset, "WebApp/common/html/leftmenu.html.gz")).decode("utf-8")
    sntp_old = '<!--li class="nosub" id="sntp">\r\n\t\t\t<a href="sntp.html">\r\n\t\t\t<span id="label_sntp"></span>\r\n\t\t\t</a>\r\n\t\t</li-->'
    sntp_new = '<li class="nosub" id="sntp">\r\n\t\t\t<a href="sntp.html">\r\n\t\t\t<span id="label_sntp">SNTP</span>\r\n\t\t\t</a>\r\n\t\t</li>'
    if sntp_old in raw_left:
        raw_left = raw_left.replace(sntp_old, sntp_new, 1)
    target_sys = '''                <li id="systemsettings">
                    <a href="systemsettings.html" style='width: 230px; overflow: hidden; white-space: nowrap;'>
                    <span id="label_systemsettings"></span>
                    </a>
                </li>'''.replace('\n', '\r\n')
    extra_sys = target_sys + '''\r\n                <li id="engineering_left">
                    <a href="engineering.html" style='width: 230px; overflow: hidden; white-space: nowrap;'>
                    <span>Engineering Panel</span>
                    </a>
                </li>
                <li id="debugmode_left">
                    <a href="switchDebugMode.html" style='width: 230px; overflow: hidden; white-space: nowrap;'>
                    <span>Switch Debug Mode (1566)</span>
                    </a>
                </li>
                <li id="projectmode_left">
                    <a href="switchProjectMode.html" style='width: 230px; overflow: hidden; white-space: nowrap;'>
                    <span>Switch Project Mode</span>
                    </a>
                </li>
                <li id="localupdate_left">
                    <a href="update_local.html" style='width: 230px; overflow: hidden; white-space: nowrap;'>
                    <span>Local Firmware Update</span>
                    </a>
                </li>'''.replace('\n', '\r\n')
    if target_sys in raw_left:
        raw_left = raw_left.replace(target_sys, extra_sys, 1)
    gz_left = gzip_data(raw_left.encode("utf-8"))

    # 4. Modify config.xml (menu_number=15, unhide diagnosis, sntp, ddns, urlfilter)
    print("[*] Patching WebApp/common/config/global/config.xml ...")
    raw_cfg = extract_cpio_entry(orig, actual_offset, "WebApp/common/config/global/config.xml").decode("utf-8")
    raw_cfg = raw_cfg.replace("<menu_number>9</menu_number>", "<menu_number>15</menu_number>")
    raw_cfg = raw_cfg.replace("<!--<sntp>sntp</sntp>-->", "<sntp>sntp</sntp>")
    raw_cfg = raw_cfg.replace("<!--<urlfilter>urlfilter</urlfilter>-->", "<urlfilter>urlfilter</urlfilter>")
    raw_cfg = raw_cfg.replace("<!--ddns>ddns</ddns-->", "<ddns>ddns</ddns>")
    raw_cfg = raw_cfg.replace("<!--<diagnosis>diagnosis</diagnosis>-->", "<diagnosis>diagnosis</diagnosis>")
    raw_cfg = raw_cfg.replace("<sharing>sdcardsharing</sharing>", "<sharing>sdcardsharing</sharing>\r\n        <engineering>engineering</engineering>")
    cfg_bytes = raw_cfg.encode("utf-8")

    # 4b. Modify webserver/config.xml (set hilink_login=1 to eliminate 307 loop)
    print("[*] Patching WebApp/common/config/webserver/config.xml ...")
    raw_web_cfg = extract_cpio_entry(orig, actual_offset, "WebApp/common/config/webserver/config.xml").decode("utf-8")
    raw_web_cfg = raw_web_cfg.replace("<hilink_login>0</hilink_login>", "<hilink_login>1</hilink_login>")
    web_cfg_bytes = raw_web_cfg.encode("utf-8")

    # 4c. Modify redirection/config.xml (disable forced redirection on nosim/noservice)
    print("[*] Patching WebApp/common/config/redirection/config.xml ...")
    raw_redir = extract_cpio_entry(orig, actual_offset, "WebApp/common/config/redirection/config.xml").decode("utf-8")
    raw_redir = raw_redir.replace("<enable>1</enable>", "<enable>0</enable>", 1)
    redir_bytes = raw_redir.encode("utf-8")
    # 5. Modify main.js (enable hidden feature flags in g_module)
    print("[*] Patching WebApp/common/js/main.js.gz ...")
    raw_js = gzip.decompress(extract_cpio_entry(orig, actual_offset, "WebApp/common/js/main.js.gz")).decode("utf-8")
    js_patches = [
        ("'diagnosis_enabled':g_moduleswitch.diagnosis_enabled == '1' ? true : false,", "'diagnosis_enabled': true,"),
        ("'sntp_enabled' :g_moduleswitch.sntp_enabled == '1' ? true : false,", "'sntp_enabled': true,"),
        ("'ddns_enabled' :g_moduleswitch.ddns_enabled == '1' ? true : false,", "'ddns_enabled': true,"),
        ("'local_update_enabled' : g_moduleswitch.localupdate_enabled == '1' ? true : false,", "'local_update_enabled': true,"),
    ]
    for old_s, new_s in js_patches:
        assert old_s in raw_js, f"Pattern not found in main.js: {old_s}"
        raw_js = raw_js.replace(old_s, new_s, 1)
    # Validate syntax via node -c
    p_chk = subprocess.run(["node", "-c"], input=raw_js.encode("utf-8"), capture_output=True)
    if p_chk.returncode != 0:
        sys.exit(f"Syntax error in patched main.js: {p_chk.stderr.decode()}")
    print("[+] main.js syntax validated clean via node -c")
    gz_js = gzip_data(raw_js.encode("utf-8"))

    extra = {
        "WebApp/common/html/header.html.gz": gz_hdr,
        "WebApp/common/html/leftmenu.html.gz": gz_left,
        "WebApp/common/config/global/config.xml": cfg_bytes,
        "WebApp/common/config/webserver/config.xml": web_cfg_bytes,
        "WebApp/common/config/redirection/config.xml": redir_bytes,
        "WebApp/common/js/main.js.gz": gz_js,
    }
    if gz_app:
        print("[*] Injecting modern SPA into all WebUI entry points...")
        extra["WebApp/common/html/index.html.gz"] = gz_app
        extra["WebApp/common/html/home.html.gz"] = gz_app
        extra["WebApp/common/html/nocard.html.gz"] = gz_app
        extra["WebApp/common/html/engineering.html.gz"] = gz_app
        extra["WebApp/common/html/statistic.html.gz"] = gz_app
        extra["WebApp/common/html/sms.html.gz"] = gz_app
        extra["WebApp/common/html/settings.html.gz"] = gz_app
        extra["WebApp/common/html/app.html.gz"] = gz_app
    else:
        extra["WebApp/common/html/engineering.html.gz"] = gz_eng

    print(f"[*] Cloning original CPIO + injecting entries ({len(extra)} files) ...")
    cpio_data = clone_cpio_with_extras(orig, actual_offset, extra)
    print(f"    Original area: {len(orig) - actual_offset:,} bytes")
    print(f"    New CPIO:      {len(cpio_data):,} bytes (limit: {WEBUI_PARTITION_LIMIT:,})")
    if len(cpio_data) > WEBUI_PARTITION_LIMIT:
        sys.exit(f"ERROR: Repacked CPIO ({len(cpio_data):,}) exceeds partition limit ({WEBUI_PARTITION_LIMIT:,})!")
    cpio_out = webui_bin.parent / "webui_repacked.cpio"
    cpio_out.write_bytes(cpio_data)
    print(f"[+] CPIO written: {cpio_out}")

    if args.cpio_only:
        print("--cpio-only: done.")
        return

    # Splice: prefix + new_cpio (replaces everything after CPIO_OFFSET)
    new_bin = orig[:actual_offset] + cpio_data
    print(f"[*] Writing {out_path} ({len(new_bin):,} bytes) ...")
    out_path.write_bytes(new_bin)
    print(f"[+] Done: {out_path}")
    print()
    print("Flash instructions:")
    print("  1. Enter true dload: AT^GODLOAD (on iface0 AT port PID 1442)")
    print("  2. Use balong_usb_flash.py or e3372_re flash tool")
    print("  3. Flash partition: WEBUI with Update_WEBUI_patched.bin")
    print("  4. After AT^RESET: browse http://192.168.8.1/html/engineering.html")


if __name__ == "__main__":
    main()
