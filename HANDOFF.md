# E3372s-152 Engineering WebUI Flash — Handoff

## Current State (2026-11-02)

**Modem:** 12d1:**1f01** (CDROM mode) — stuck here due to Apple Silicon DriverKit entitlement blocking all userspace USB SCSI/claim operations.  
**Goal:** Flash `firmware/webui_mod/Update_WEBUI_patched.bin` to WEBUI partition (code=0x5B0000), then browse `http://192.168.8.1/html/engineering.html`.

---

## What Is Built and Ready

| File | Purpose |
|------|---------|
| `engineering.html` | Engineering panel WebUI (XSS-fixed, gzip injected) |
| `firmware/webui_mod/Update_WEBUI_patched.bin` | Modified HiLink WEBUI binary (14,361,924 bytes) with `engineering.html.gz` at `WebApp/common/html/engineering.html.gz` |
| `repack_webui.py` | Rebuilds `Update_WEBUI_patched.bin` from source if you change `engineering.html` |
| `flash_webui.py` | Flashes WEBUI partition once modem is at PID 1442 |
| `at_engineering.py` | HTTP AT relay — sends AT^GODLOAD to trigger 1442 |
| `mode_switch_1f01.py` | Switches 1f01 → 14dc (works on Linux; blocked on macOS Apple Silicon) |
| `flash_hilink_1443.py` | BOOT-short recovery flash (PID 1443) |

---

## Path A — Linux machine (easiest)

Plug modem into any Linux host:

```bash
cd /path/to/e3372_re
sudo python3 mode_switch_1f01.py          # 1f01 → 14dc
# wait ~10s for 192.168.8.1 to come up
python3 at_engineering.py at "AT^GODLOAD" # 14dc → 1442
python3 flash_webui.py                    # flash WEBUI
# after modem reboots → 14dc:
# http://192.168.8.1/html/engineering.html
```

Password after factory reset is `admin`. If login fails (125002), the password was changed — see Path B.

---

## Path B — BOOT-short (hardware, modem at any PID)

Opens the modem case, no software auth needed. Enters ROM bootloader (PID 1443) directly.

1. Unplug modem
2. Open case — pry at USB end seam
3. On PCB: short `BOOT` test pad to adjacent `GND` pad (near USB connector, labelled or near crystal)
4. Plug in while holding short → PID becomes **0x1443**
5. Release short
6. On Linux or macOS (libusb works in 1443 ROM mode, no DriverKit block):

```bash
# This flashes stock HiLink APP + Nvdload (U2DIAG=0x114) to get clean 14dc
sudo python3 flash_hilink_1443.py

# After reboot to 14dc:
python3 at_engineering.py at "AT^GODLOAD"   # → 1442
python3 flash_webui.py                      # → engineering panel
```

---

## Path C — macOS with SIP disabled (no hardware mod)

```
1. Shutdown Mac
2. Hold power button → "Loading startup options" → Options → Continue
3. Terminal → csrutil disable → reboot
4. sudo python3 mode_switch_1f01.py
5. python3 at_engineering.py at "AT^GODLOAD"
6. python3 flash_webui.py
7. Reboot to recovery again → csrutil enable
```

---

## Partition Map (from M3Boot-ptable.bin)

| Partition | Code | Phys addr | Size |
|-----------|------|-----------|------|
| APP | 0x5A0000 | 0x01900000 | 0x1900000 |
| **WEBUI** | **0x5B0000** | **0x03100000** | **0xF00000** |
| Nvdload | 0x100000 | 0x00000000 | 0x180000 |

---

## Login Encoding (from main.js line 5397)

```
psd = base64(sha256(username + base64(sha256(password)) + csrf_token))
```

Implemented in `at_engineering.py:login()`.

---

## Key Facts

- PID **14dc** = HiLink (HTTP at 192.168.8.1, AT via api/device/control)
- PID **1442** = true dload (AT^GODLOAD) — use `flash_webui.py` here
- PID **1443** = BOOT-short ROM — use `flash_hilink_1443.py` here
- PID **1c05** = usblsafe — has STICK partition table, **do not flash WEBUI here**
- PID **1f01** = CDROM (initial mode, needs mode switch → 14dc)
- WEBUI flash code 0x5B0000 derived: M3Boot-ptable partition id=0x111 → (0x111 >> 4) << 16 = 0x5B0000
- After WEBUI flash → reboot → browse http://192.168.8.1/html/engineering.html
