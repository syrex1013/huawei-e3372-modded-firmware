<!-- GitAds-Verify: A524048D1E8B027BA17E25213EE22EB6 -->

<div align="center">

# Huawei E3372 Modded Firmware & Modern WebUI

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg?logo=python&logoColor=white)](https://python.org)
[![Hardware: Huawei E3372](https://img.shields.io/badge/Hardware-E3372s%20%7C%20E3372h-orange.svg)](https://consumer.huawei.com)
[![Architecture: Balong V7R2](https://img.shields.io/badge/SoC-Balong%20V7R2-purple.svg)]()
[![WebUI: Vanilla SPA](https://img.shields.io/badge/WebUI-Vanilla%20SPA-cyan.svg)]()

**A modern, responsive dark-tech WebUI and flashing toolkit for Huawei E3372 HiLink LTE modems.**
Real-time RF telemetry, SMS/USSD suite, direct AT command console, NVRAM editor, and carrier band controls—served with zero external CDN dependencies.

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-light.png">
  <img alt="Huawei E3372 Modern WebUI Dashboard" src="docs/screenshots/dashboard-dark.png" width="100%">
</picture>

<sub>The interface automatically adapts to your system theme (dark/light) · 100% offline, zero external requests</sub>

<br><br>

**Why it exists:** Stock 2014 Huawei HiLink WebUI relies on ancient jQuery 1.7.2 frames, suffers from destructive no-SIM redirect loops, and locks away essential hardware features. This project completely replaces the `0x5B0000` WEBUI partition with a high-performance Single-Page Application (SPA) while unlocking AT commands, NVRAM editing, and custom routing.

**Who it is for:** IoT engineers, SMS gateway builders, network administrators, and hardware security researchers operating E3372s/h modems.

</div>

---

## Tour

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/dashboard-dark.png">
        <img alt="RF Telemetry and Dashboard" src="docs/screenshots/dashboard-dark.png" width="100%">
      </a>
      <br>
      <sub><b>Cockpit & Telemetry</b> · Real-time RSRP, RSRQ, RSSI, SINR signal indicators, Cell ID, PCI, and live traffic volume meters.</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/messaging-dark.png">
        <img alt="SMS and USSD Messaging Suite" src="docs/screenshots/messaging-dark.png" width="100%">
      </a>
      <br>
      <sub><b>Messaging Suite</b> · Full SMS inbox/outbox, GSM 7-bit / Unicode part counter, interactive USSD session terminal, and SMSC manager.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/cellular-dark.png">
        <img alt="Cellular and APN Controls" src="docs/screenshots/cellular-dark.png" width="100%">
      </a>
      <br>
      <sub><b>Cellular & SIM Control</b> · Manual LTE band mask selector, PLMN carrier scan & register, multi-profile APN editor, and PIN lock management.</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/engineering-dark.png">
        <img alt="Engineering Suite and AT Terminal" src="docs/screenshots/engineering-dark.png" width="100%">
      </a>
      <br>
      <sub><b>Engineering Suite</b> · Direct AT command console with history, raw NVRAM read/write tool, USB mode switcher (14dc / 1566 / 1442), and diagnostics.</sub>
    </td>
  </tr>
</table>

---

## Key Features

- **Zero No-SIM Lockout:** In stock firmware, booting without a SIM or with an unregistered card triggers a 307 redirect loop. The modded WebUI eliminates this, keeping the AT console, router settings, and status pages accessible at all times.
- **100% Offline & Self-Contained:** Built entirely with vanilla HTML, responsive CSS custom properties, and native JavaScript. No CDNs, no external font requests, and no tracking scripts. The entire gzipped SPA weighs only 10.5 KB.
- **Live RF Signal Telemetry:** Continuous polling of `/api/net/signal-para` gives instant RSRP (dBm), RSRQ (dB), RSSI (dBm), and SINR (dB) readouts with zero page reloads.
- **Interactive USSD Terminal:** Send USSD codes (e.g. balance check `*100#`), receive formatted multi-part responses, and release active sessions.
- **Live AT Command Console:** Execute raw AT commands directly through `/api/device/control` with command presets (`ATI`, `AT^VERSION`, `AT^GODLOAD`, `AT^HCSQ?`) and a scrollable terminal output buffer.
- **Direct NVRAM Editor:** Read and write modem NVRAM parameters by numerical ID via `/api/nvramul.cgi`.
- **USB Mode Switcher:** Toggle between HiLink normal mode (`12d1:14dc`), PCUI debug serial mode (`12d1:1566`), and Balong true DLOAD recovery mode (`12d1:1442`).
- **Complete Router Control:** Configure DHCP pool ranges, virtual server port forwarding rules, DMZ host, SIP ALG, and domain/MAC filters.

---

## Tech Stack

| Layer | Technology | Details |
|---|---|---|
| **Frontend** | Vanilla JS / ES2022 | Single-Page Application, zero frameworks, 10.5 KB gzipped |
| **Styling** | Native CSS Variables | Responsive dark-tech theme with automatic `@media (prefers-color-scheme)` adaptivity |
| **Modem Host** | Balong V7R2 (Cortex-A5) | Linux kernel 3.4 + BusyBox `mini_httpd` 1.19 |
| **Partition** | CPIO Archive | Target partition `0x005B0000` (15,728,640 bytes capacity) |
| **Tooling** | Python 3 + pyusb | Custom Balong HDLC framing, SCSI mode switching, and USB flashing |

---

## Quick Start & Flashing Guide

### 1. Prerequisites

Ensure Python 3 and `libusb` are installed:

```bash
# macOS
brew install libusb
pip install pyusb

# Linux (Debian / Ubuntu)
sudo apt install libusb-1.0-0-dev
pip install pyusb
```

### 2. Repack the WebUI

Inject `webui_mod/app.html` and compile the repacked CPIO archive:

```bash
python3 repack_webui.py
```

This compiles `firmware/webui_mod/webui_repacked.cpio` (~8.6 MB, well within the 15.7 MB partition ceiling) and patches `config.xml` to eliminate the first-run setup redirect.

### 3. Enter True Download Mode (12d1:1442)

Trigger `AT^GODLOAD` via the HTTP control relay:

```bash
python3 at_engineering.py at "AT^GODLOAD"
```

The modem will reboot and re-enumerate on USB as PID `12d1:1442`.

### 4. Flash the WEBUI Partition

Stream the CPIO directly to partition code `0x005b0000`:

```bash
python3 flash_webui.py firmware/webui_mod/webui_repacked.cpio
```

The tool sends 2,119 4KB blocks over HDLC and automatically issues a modem soft-reset upon completion.

### 5. Access the WebUI

The modem boots into `12d1:14dc`. Navigate to:

```
http://192.168.8.1
```

---

## Repository Structure

```
├── webui_mod/
│   └── app.html              # Modern dark-tech Single-Page Application source
├── repack_webui.py           # CPIO unpacking, patching, and repacking pipeline
├── flash_webui.py            # Balong USB protocol flasher for WEBUI (0x5b0000)
├── at_engineering.py         # HTTP API client and AT command relay
├── balong_usb_flash.py       # Low-level Balong HDLC USB communication library
├── mode_switch_1f01.py       # SCSI mass-storage mode switcher (1f01 -> 14dc)
├── test_sms_gateway.py       # SMS API test suite
├── docs/
│   └── screenshots/          # Theme-aware screenshots (Dark & Light)
├── .gitignore
├── LICENSE                   # MIT License
└── README.md
```

---

## Compatibility

Tested and verified on:
- **Huawei E3372s-152** (Firmware 22.298.03.02.965 / 22.300.09.00.00)
- **Huawei E3372s-153**
- **Huawei E3372h-153** (using appropriate partition table offset)

---

## License

This project is licensed under the [MIT License](LICENSE).


[![Sponsored by GitAds](https://gitads.dev/v1/ad-serve?source=syrex1013%2Fhuawei-e3372-modded-firmware%40github&report=1)](https://gitads.dev/v1/ad-track?source=syrex1013%2Fhuawei-e3372-modded-firmware%40github)

[![Report](https://gitads.dev/report-ad-flag.svg)](https://gitads.dev/report-ad?source=syrex1013%2Fhuawei-e3372-modded-firmware%40github "Report this sponsored post")

