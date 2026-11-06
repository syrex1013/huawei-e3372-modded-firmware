#!/usr/bin/env python3 -I
"""Patch AT command permission table in E3372 APP.bin.

Locates the AT handler/permission table by scanning for known command
name strings, then patches the access-level byte from restricted to
unrestricted (0x00) for the listed commands.

Usage:
    python3 -I patch_app_bin.py [--dry-run] [--out APP_patched.bin]
"""
from __future__ import annotations
import argparse, shutil, struct, sys
from pathlib import Path

APP_BIN = Path("/Users/adrian/Hacking/smsspoof/e3372_re/firmware/hilink_22298/parts/06-005a0000-APP.bin")

# AT commands to unrestrict. Found in APP.bin strings + dispatch table at 0x216eca.
TARGETS = [
    b"^SMUT",
    b"^FACTORY",
    b"^GODLOAD",
    b"^U2DIAG",
    b"^DATALOCK",
    b"^CARDLOCK",
    b"^NVBACKUP",
    b"^INFORBU",
    b"^NORSTFACT",
    b"^EARST",
    b"^PHYNUM",
    b"^HVRDH",
    b"^APWEBADMIN",
    b"^APWEBUSERD",
]

# Known access-level byte patterns to patch (restricted → unrestricted).
# In Balong/VxWorks AT tables, the entry usually looks like:
#   [cmd_ptr:4][handler_ptr:4][access_level:1 or 2][flags:1+]
# We look for the null-terminated cmd string then scan forward for the
# access byte in a small window and zero it.
SCAN_WINDOW = 64  # bytes forward from end of cmd string


def find_occurrences(data: bytes, needle: bytes) -> list[int]:
    offs, out = 0, []
    while True:
        i = data.find(needle, offs)
        if i < 0:
            break
        out.append(i)
        offs = i + 1
    return out


def patch_access_byte(data: bytearray, cmd_off: int, cmd: bytes, dry: bool) -> int:
    """Find and zero the most likely access-level byte after the command string."""
    # End of the null-terminated string
    end = cmd_off + len(cmd)
    # Skip to null terminator
    while end < len(data) and data[end] != 0:
        end += 1
    end += 1  # past the null

    window = data[end: end + SCAN_WINDOW]
    patched = 0

    # Heuristic: look for a non-zero byte in range 0x01..0x0f at an offset
    # that aligns after a 4-byte pointer (i.e. offset 8 or 12 into the table entry).
    # The table entry starting at cmd_str typically has the access byte at offset +8 or +9.
    for candidate_off in [8, 9, 4, 5, 12, 13]:
        if candidate_off >= len(window):
            continue
        val = window[candidate_off]
        if 0x01 <= val <= 0x0f:
            abs_off = end + candidate_off
            if dry:
                print(f"  [DRY] would patch {cmd.decode()} access byte @ 0x{abs_off:x}: 0x{val:02x} → 0x00")
            else:
                data[abs_off] = 0x00
                print(f"  [PATCH] {cmd.decode()} access byte @ 0x{abs_off:x}: 0x{val:02x} → 0x00")
            patched += 1
            break
    else:
        print(f"  [SKIP] {cmd.decode()} @ 0x{cmd_off:x}: no candidate access byte in window")

    return patched


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="Show what would be patched, don't write")
    ap.add_argument("--out", default=None, help="Output path (default: APP_patched.bin beside input)")
    ap.add_argument("--input", default=str(APP_BIN), help="Input APP.bin path")
    args = ap.parse_args()

    src = Path(args.input)
    if not src.exists():
        sys.exit(f"Not found: {src}")

    out = Path(args.out) if args.out else src.parent / "APP_patched.bin"

    print(f"Input:  {src} ({src.stat().st_size:,} bytes)")
    print(f"Output: {out}")
    if args.dry_run:
        print("[DRY RUN — no file written]\n")

    data = bytearray(src.read_bytes())
    total = 0

    for cmd in TARGETS:
        hits = find_occurrences(data, cmd)
        if not hits:
            print(f"  [MISS] {cmd.decode()} — not found")
            continue
        print(f"  Found {cmd.decode()} at {[hex(h) for h in hits]}")
        for h in hits:
            total += patch_access_byte(data, h, cmd, args.dry_run)

    print(f"\nTotal patches: {total}")

    if not args.dry_run:
        if out.exists():
            backup = out.with_suffix(".bak")
            shutil.copy2(out, backup)
            print(f"Backup: {backup}")
        out.write_bytes(data)
        print(f"Written: {out}")
        print("\nNext step: flash APP_patched.bin as APP partition via AT^GODLOAD dload sequence.")
        print("Use balong_usb_flash.py with partition name 'APP' and this patched binary.")
    else:
        print("\nRe-run without --dry-run to apply patches.")


if __name__ == "__main__":
    main()
