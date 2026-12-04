<div align="center">
    <img alt="beny-wifi" width="400" src="https://github.com/Jarauvi/beny-wifi/blob/main/images/logo@2x.png?raw=true">

# ⚡ Beny Wifi ⚡

[![Home Assistant](https://img.shields.io/badge/home%20assistant-%2341BDF5.svg)](#)
[![Tests](https://github.com/Jarauvi/beny_wifi/actions/workflows/test.yml/badge.svg)](https://github.com/Jarauvi/beny_wifi/actions/workflows/test.yml)
![Coverage](https://raw.githubusercontent.com/Jarauvi/beny_wifi/coverage-badge/coverage.svg)
![Local polling](https://img.shields.io/badge/IOT_class-Local_polling-blue)
![License](https://img.shields.io/badge/License-GPL_3.0-green)
![Version](https://img.shields.io/github/manifest-json/v/Jarauvi/beny_wifi?filename=custom_components%2Fbeny_wifi%2Fmanifest.json&label=Version)

**Home Assistant custom component for ZJ Beny EV chargers over Wifi.**
</div>

---

## 📖 Overview
This integration mimics the **ZBox** mobile app's communication protocol. Any charger compatible with the ZBox app is expected to work with this integration.

> [!IMPORTANT]
> **Version 1.0.0** introduces Home Assistant's native entity naming instead of fixed *[serial]_[key]* format. Existing entity names should remain intact, but if you update from very old version, new entities use new naming logic. If you want to update all entity names to new standard, you can do this by opening created device -> under 3 dots at the top right corner, select "**Recreate entity IDs**"
> 
> **Note that in version 1.0.0 DLB Overload Protection value (main fuse) has been moved** from number entity to config option. This is done to make sure that overload protection has been set to correct value before DLB functions are used. By default it is very small just in case - make sure to change it to proper one!


> [!CAUTION]
> This integration is a community project and is **not** affiliated with, endorsed by, or supported by ZJBeny or any other supported brands. **Use at your own risk**.

---

## 📍 Quick Links
- [📖 Overview](#-overview)
- [🔌 Compatibility](#-compatibility)
- [🛠 Installation & Setup](#-installation--setup)
- [📊 Entities & Controls](#-entities--controls)
- [🖼 Lovelace Card](#-lovelace-card)
- [⚡ Service Actions](#-service-actions)
- [🔧 Under the Hood](#-under-the-hood)
- [🔍 Troubleshooting](#-troubleshooting)

---

## 🔌 Compatibility

### Supported Chargers
Supports both **1-phase** and **3-phase** "smart" chargers (with or without DLB). 

> [!IMPORTANT]
> **OCPP-equipped** devices seem to be using only cloud API - these **do not** work with the integration.
> Suffix -P in the model name tells, that this integration does not work with your device.
> Models with the `BCPP` prefix (e.g. `BCPP-AT2N-32`) are also counted as OCPP-only variants - their communication does not support local UDP or at least the packet differ somehow.
> The config flow detects these models and aborts setup with an `unsupported_ocpp_model` error instead of creating a broken entry.
>
> **OCPP support is not planned for now.** If you have an OCPP-only charger, please use for example
> [OCPP integration](https://github.com/lbbrhzn/ocpp).


**Supported Firmware:**
|  **Firmware** | **Status** |
| :--- | :--- |
| 1.26 | ✅ |
| 1.27 | ✅ |
| 1.28 | ✅ |

**Confirmed Models:**
| **Brand** | **Model** | **Status** |
| :--- | :--- | :--- |
| CHINT | WCP-2SM/S1 | ✅ |
| PlusRite | BCP-A2N-L | ✅ |
| ZJBeny | BCP-AT1N-L | ✅ |
| ZJBeny | BCP-A2-L | ✅ |
| ZJBeny | BCP-A2N-L | ✅ |

*If you have a different model and it works, please [open an issue](https://github.com/Jarauvi/beny-wifi/issues) to let us know!*

---

## 🛠 Installation & Setup

### Option 1: HACS (Recommended)
1. Search for **Beny Wifi** in the HACS Store.
2. *Alternatively:* Go to HACS > Custom Repositories > Paste this repo URL > Select **Integration**.
3. Install and **Restart Home Assistant**.

### Option 2: Manual
1. Copy the `custom_components/beny_wifi` folder to your HA `config/custom_components/` directory.
2. **Restart Home Assistant**.

---

## 🛠 Configuration

### Initial Setup
The integration is configured entirely through the Home Assistant UI.
1. Navigate to **Settings > Devices & Services**.
2. Click **Add Integration** and search for **Beny Wifi**.
3. Follow the guided setup:
   * **Connection:** Enter the IP Address (if not auto-discovered), Port, and your preferred Update Interval (Default: 10s).
   * **Device:** Provide the **Serial Number** (9 digits) and **PIN** (6 digits). Optionally enable **RFID support available** if your charger has an RFID reader — this adds the *RFID Control* option to the Charging Mode select.
   * **Safe Limits:** Define the min/max current bounds for your UI sliders (Default: 6A–32A).
   * **DLB:** Specify if you have the physical Dynamic Load Balancing module installed. If enabled, you can also configure the **Anti Overload** toggle and its **threshold value** (1–99, Default: 63) here.

### Reconfiguration
If you change your charger's IP or PIN, you don't need to delete the integration. Simply go to the **Beny Wifi** card in Devices & Services and select **Reconfigure**.

> [!NOTE]
> Versions **1.2.1–1.3.0** had a bug where reconfiguring wiped the charger's serial number, model and charger type from the entry (missing sensors, a duplicate device named "Beny", and start/stop charging doing nothing). This is fixed in **1.3.1** — but an entry that was already affected cannot repair itself. If you were hit by this, delete the entry and add the charger again.

---

## 🔍 Troubleshooting

### Common Setup Errors
If the configuration fails, check for these common issues:

| Error Message | Likely Cause |
| :--- | :--- |
| `wrong_pin` | The 6-digit PIN code was denied by the charger. |
| `no_response_timeout` | The charger is not responding. Check your Serial Number and network connection. |
| `cannot_resolve_ip` | The integration could not find the charger by Serial. Try setting the **IP Address manually** in the connection step. |
| `pin_length_invalid` | Ensure your PIN is exactly 6 numeric characters. |
| `serial_length_invalid` | Ensure your Serial Number is exactly 9 numeric characters. |

### Debug Logging
If you encounter persistent issues, please enable debug logging and provide the logs in your [issue report](https://github.com/Jarauvi/beny-wifi/issues):
1. Go to **Settings > Devices & Services**.
2. Find **Beny Wifi** and click the three-dot menu `⋮`.
3. Select **Enable debug logging**.
4. Reproduce the issue, then select **Disable debug logging** to download the log file.

> [!TIP]
> **Privacy Note:** When sharing logs, ensure you obfuscate your PIN code (typically found at characters 13-18 in the UDP payload).

## 📊 Entities & Controls

### Sensors
| Sensor | Unit | Description |
| :--- | :---: | :--- |
| **Charger State** | - | *abnormal, unplugged, standby, starting, unknown, waiting, charging* |
| **Power** | `kW` | Current power consumption |
| **Voltage L1-L3*** | `V` | Voltage per phase (* 3-phase only) |
| **Current L1-L3*** | `A` | Current per phase (* 3-phase only) |
| **Total Energy** | `kWh` | Session based charged capacity |
| **Temperature** | `°C / °F` | Internal charger temperature |
| **DLB Grid Power**** | `kW` | Import/export power from grid (** DLB only) |
| **DLB Solar Power**** | `kW` | Solar production power (** DLB only) |
| **DLB EV Power**** | `kW` | Power currently going to the EV (** DLB only) |
| **DLB House Power**** | `kW` | Power consumed by the house (** DLB only) |
| **Max Current** | `A` | Current limit currently set on the charger |
| **Maximum Session Consumption** | `kWh` | Session based maximum consumption limit |
| **Timer Start / End** | `timestamp` | Currently set charging window (Displays "Not set" if empty) |
| **Fault Type** | `-` | Active fault type |
| **Emergency stop** | `safe/unsafe` | If emergency stop has been pressed |
| **Leakage fault** | `safe/unsafe` | If leakage fault is on |
| **High temperature warning** | `ok/problem` | If high temperature warning is on |
| **Overload warning** | `ok/problem` | If overload warning is on |
| **Connection latency** | `ms` | Connection latency of last request - answer |

### Controls & Configuration
| Entity | Type | Description |
| :--- | :---: | :--- |
| **Max Current Control** | `Number` | Slider to adjust the maximum charging current (6–32A) |
| **Hybrid Current Limit** | `Number` | Current limit in amps when DLB mode is set to Hybrid |
| **Night Mode Start/End** | `Number` | Define the hour window for Night Mode charging (0–23) |
| **Anti Overload Threshold** | `Number` | Threshold value (1–99) used when Anti Overload is enabled |
| **DLB Mode** | `Select` | *Pure PV, Hybrid, Full Speed, or DLB Box* (** DLB only) |
| **Charging Mode** | `Select` | How charging access is controlled: *Plug and Play, App Control, or RFID Control*. The modes are mutually exclusive; the **RFID Control** option only appears if **RFID support available** was enabled during setup |
| **PV Dynamic Load Balance** | `Switch` | Master toggle for the entire DLB feature |
| **Extreme Mode** | `Switch` | Reduce or stop charging when home load is high |
| **Night Mode** | `Switch` | Enable full-speed charging during the nightly window |
| **Anti Overload** | `Switch` | Toggle Anti Overload protection (initial state and threshold configured during setup) |
| **Start / Stop Charging** | `Button` | Manually trigger charging start or stop |
| **Send Max Current** | `Button` | Push the current slider value to the charger |

*\* 3-phase charger only*
*\** dlb equipped charger only*
---

## 🖼 Lovelace Card

The integration ships with a custom dashboard card that is loaded automatically when the integration is set up — no manual JavaScript resource or extra installation needed. Just add the card in the dashboard editor and pick your charger.

<div align="center">
    <img alt="Beny WiFi Charger card" width="400" src="images/beny_wifi_charger_card.png">
</div>

To use it, add a card of type `custom:beny-wifi-card` (or pick **Beny WiFi Charger** in the card picker) and select your charger device:

```yaml
type: custom:beny-wifi-card
device: <device_id>
```

The card draws the charger as interactive SVG artwork with live values — charger state, charging power, current limit, charged energy, charging mode and timer — and supports:

- Start/stop charging by clicking the power button. The button is disabled in unplugged, abnormal and unknown states, and blinks until the charger acknowledges the command (or times out after 15 s)
- Timer dialog: set a start time (and optional end time) or reset the timer, with input validation
- Charging mode dialog: change the charging mode, plus DLB mode on DLB-equipped chargers (shown only when the charger supports it)
- Current limit dialog: set the maximum current with min/max limits taken from your integration configuration
- Animated status artwork: idle animation, charging animation, blinking unplugged state, and the EV plug drawn only while the cable is detached
- Emergency stop and ground leakage warning overlays when the corresponding fault sensor is active
- Dark/light mode friendly — all texts follow the Home Assistant theme variables
- English and Finnish labels, following the Home Assistant language setting; state and mode values use the integration's own translations

> [!NOTE]
> RFID Control appears in the card's charging-mode dropdown only if **RFID support available** was enabled during integration setup. Timer values are shown in UTC, matching how the charger itself stores them.

## Fault types

Charger informs about these faults

| Fault type |
| --- |
| Healthy | Default state. |
| Over Voltage | 
| Under Voltage | 
| Overload | 
| Over Temperature |
| Poor Grounding |
| Leakage |
| Emergency Stop |
| Contactor Fault |

## ⚡ Service Actions

These services can be used in automations, scripts, or the Developer Tools.

| Service | Description |
| :--- | :--- |
| **Start Charging** | Starts the charging process (EV must be plugged in). |
| **Stop Charging** | Stops the charging process. |
| **Set Timer** | Sets a specific start and end time window for charging. |
| **Reset Timer** | Clears the currently set charging timer. |
| **Set Schedule** | Configures a weekly charging schedule with day-specific toggles. |
| **Set Max Current** | Sets the maximum charging current limit (6–32A). |
| **Set DLB Config** | Configures DLB Mode, Extreme Mode, Night Mode, and Anti-Overload settings. |
| **Set Monthly Limit** | Sets a limit for maximum monthly energy consumption (kWh). |
| **Set Session Limit** | Sets a limit for maximum energy consumption for the current session. |
| **Request Schedule** | Manually requests the current weekly schedule from the charger. |

### Service Details & Fields

<details>
<summary><b>beny_wifi.set_dlb_config</b></summary>

Configures advanced charger behavior. All fields are optional—only supplied fields are changed.

| Field | Description |
| :--- | :--- |
| `dlb_enabled` | Master toggle for the entire DLB feature. |
| `dlb_mode` | Operating mode: `pure_pv`, `hybrid`, `full_speed`, or `dlb_box`. |
| `hybrid_current` | Current limit (1–98A) used specifically in **Hybrid** mode. Note: 99A is not available — that value is reserved as the charger's Full Speed sentinel and would switch the mode instead. |
| `extreme_mode` | Reduce/stop charging when total house load is high. |
| `night_mode` | Enable full-speed charging during a specific nightly window. |
| `night_start/end` | Defines the start/end hour (0–23) for Night Mode. |
| `anti_overload` | Toggle Anti Overload protection. |
| `anti_overload_value` | Threshold (1–99) for Anti Overload (Default: 63). |

> [!NOTE]
> The initial Anti Overload state and threshold are configured during integration setup in the **DLB** section. The `set_dlb_config` service can override these at runtime without changing your setup configuration.

</details>

<details>
<summary><b>beny_wifi.set_timer</b></summary>

| Field | Description |
| :--- | :--- |
| `start_time` | Time to begin charging (HH:MM). |
| `end_time` | Time to stop charging (HH:MM). |

</details>

<details>
<summary><b>beny_wifi.set_weekly_schedule</b></summary>

| Field | Description |
| :--- | :--- |
| `monday` - `sunday` | Boolean toggles for each day of the week. |
| `start_time` | Time to begin charging (HH:MM). |
| `end_time` | Time to stop charging (HH:MM). |

</details>

---

## 🔧 Under the Hood

This section documents the protocols the integration speaks, for anyone debugging with a packet capture, building their own tooling, or reporting protocol-level issues.

### Wi-Fi / UDP protocol (Z-Box compatible)

The integration mimics the Z-Box app's UDP protocol. All communication happens as ASCII hex strings over UDP (default port **3333**):

```
┌────────┬───────────────┬──────────────┬─────────────────┬──────────┐
│ Header │ Message type  │ Message ID   │ Payload         │ Checksum │
│ 2 B    │ 1 B           │ 2 B          │ variable        │ 1 B      │
└────────┴───────────────┴──────────────┴─────────────────┴──────────┘
```

- **Header:** `55 aa` for client → charger requests, `55 cc` for charger → client responses.
- **Message ID:** doubles as a payload length / dispatch key — the charger and the integration both use it to identify the packet type (values, status, DLB, model, settings, access denied, ...).
- **Checksum:** simple byte sum of everything before the last byte, modulo 256.
- **PIN:** every request carries the PIN as hex characters 13–18 of the payload. **Always obfuscate these before sharing captures.**

Notable payload encodings:

| Field | Encoding |
| :--- | :--- |
| Power | 100 W units, ÷ 10 → kW |
| Energy | raw ÷ 10 → kWh |
| Temperature | raw − 100 → °C |
| DLB power (grid/solar/EV/house) | 16-bit ÷ 100 → kW; grid is signed two's complement (negative = exporting to grid) |
| DLB 3-phase power | per-phase 16-bit values, sensor totals are the sum of all three phases |
| DLB config `byte12` (mode) | `0x00` pure PV, `0x63` full speed, `0xff` DLB box, `6–32` hybrid (the actual current limit) |
| Charging access flags (message `0x6a`) | Two bytes after the command byte: RFID-enabled flag, then app-control flag (`01` = on). Plug and Play is not sent separately — it is active whenever both flags are `00`. The charger reports these flags back on polling, so the integration's Charging Mode select follows the charger's state |

**Polling behavior:** chargers ignore a request that arrives within a few milliseconds of their previous reply (observed on BCP-AT2N-L, fw 1.31). The integration therefore enforces a 300 ms quiet period after every received reply before the next request is sent, and the two coordinators (main poll + 5 s live poll) never talk to the charger simultaneously. If you write your own tooling, pace your requests accordingly.

### Internal DLB (RS485)

The charger's internal Dynamic Load Balancing listens on **RS485 at 4800 baud** (charger only receives, never sends). This makes it possible to replace the Beny DLB box with any device that sends the frame below — e.g. an ESP8266 with an RS485 transceiver fed by a P1 meter. Full hardware wiring, RJ45 pinout and a working simulator are documented in [issue #41](https://github.com/Jarauvi/beny_wifi/issues/41) (credits to @CurlyMoo):

```
┌────────┬───────────┬──────────────────────────────┬──────────────────────────────┬──────────┐
│ 55 AA  │ 10        │ Phase 1-3 current limits     │ Phase 1-3 actual currents    │ Checksum │
│        │           │ 3 × 16-bit big-endian        │ 3 × 16-bit big-endian        │ 1 B      │
└────────┴───────────┴──────────────────────────────┴──────────────────────────────┴──────────┘
```

- No trailing stop byte; the checksum (sum of bytes 0–14, lowest byte) ends the 15-byte frame.
- For single-phase chargers, communicate everything on phase 1.
- The charger's own draw must be included in the communicated actual current values.

> [!NOTE]
> This RS485 DLB protocol is separate from the integration's Wi-Fi DLB entities. The integration reads DLB power values over UDP; it does not speak RS485 itself.

---


## 🔍 Troubleshooting & Debugging

If you encounter issues, you can help by providing a network trace:
1. Use **PCAPdroid** to capture traffic from the **Z-Box** app.
2. Navigate to the main page of the Z-Box app to trigger data updates.
3. Stop capture and inspect **UDP port 3333**.
4. **Note:** Characters 13-18 in the payload represent your PIN. **Obfuscate this** before sharing logs.

Check the `tools/` folder for scripts to simulate charger responses or translate messages.
