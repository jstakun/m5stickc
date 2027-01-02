# M5StickC Plus BLE Average Speedmeter (MicroPython / UIFlow2)

A live **section / trip average speed** meter for the **M5Stack M5StickC Plus** running **UIFlow2 (MicroPython)**. Designed for average-speed zones and dashboard use alongside **Wired or Wireless Android Auto**.

## Features

- **BLE Nordic UART Service (NUS):** Advertises as `M5-Speedo` over Bluetooth Low Energy (`6E400001-B5A3-F393-E0A9-E50E24DCCA9E`), so it runs concurrently with both **Wired** and **Wireless Android Auto** without needing a Wi-Fi hotspot.
- **Section Average Speed:** Calculates live average speed (`total_distance / elapsed_time`) from GPS coordinates using the Haversine formula with auto-start on movement, jitter/teleport-spike filtering, and **1–5 s adaptive display refresh**.
- **Threshold Background Colors:**
  - **Dark Grey:** Waiting for BLE / first GPS fix
  - **Green:** At or below speed limit
  - **Yellow:** Up to **5 km/h** over limit
  - **Orange:** Up to **10 km/h** over limit
  - **Red:** More than **10 km/h** over limit
- **Maximum Legibility:** Displays the average speed centered in **white** using dynamically scaled `DejaVu72` (`2.0x` = 100 px tall on the 240×135 screen).
- **Configurable Speed Limit & Units:** Defaults to `80 km/h`; switch between `km/h` and `mph` anytime. Settings persist in `/flash/config.json`.
- **Automatic Screen Flip:** Automatically rotates landscape orientation 180° using the built-in IMU (with hysteresis & debouncing so road vibrations don't flicker the screen).
- **Speed-Adaptive Entry-Only Audio Alerts:** Direct GPIO 2 square-wave PWM tones (`3.8–4.2 kHz` piezo resonance peak) cut through cabin noise with duty cycle and pulse duration scaled to driving speed (city / suburban / highway). Beeps only on entry into Yellow (1 chirp at 3.8 kHz), Orange (2 beeps at 4.0 kHz), or Red (3 alternating tones at 4.2 / 3.8 / 4.2 kHz) with `1.0 km/h` hysteresis, `1 min` per-band cooldown, and a max of 3 entry beeps per band per trip (all reset on trip reset or limit change).
- **Power Saving:** Runs the ESP32 at `80 MHz` with Wi-Fi disabled and relaxed idle polling/BLE advertising (`300 ms`). Keeps full brightness (`200`) while BLE updates arrive, auto-dims (`55`) after 60 s idle, and auto-powers off after 10 min disconnected idle.

## Android Phone Setup (Android Auto Compatible)

Install **[BLE GPS Bridge](https://github.com/jstakun/android-ble-gps-bridge)** (`dist/android-ble-gps-bridge.apk`) for reliable **screen-off background GPS streaming** over BLE Nordic UART Service alongside Wired or Wireless Android Auto:

1. Open **BLE GPS Bridge** on your Android phone and tap **START STREAMING**.
2. Grant **Location** (*Allow all the time*, Precise), **Nearby devices**, **Notifications**, and tap **Allow Unrestricted Battery**.
3. Turn streaming **OFF** anytime via **STOP STREAMING** in the app or **Stop** in the notification bar.

*(For quick indoor testing without driving, you can also connect via **Bluefruit Connect** or **nRF Connect** and send plain-text commands below over BLE UART.)*

### Supported BLE Input Protocols

`gps_parser.py` accepts three formats over the NUS RX characteristic (`6E400002-B5A3-F393-E0A9-E50E24DCCA9E`):

1. **Adafruit Bluefruit Connect `!L` packets** (15-byte binary lat/lon/alt + CRC)
2. **Standard NMEA 0183 sentences** (`$GPRMC`/`$GNRMC`, `$GPVTG`/`$GNVTG`, `$GPGGA`/`$GNGGA`)
3. **Plain-text test/control commands** (from Bluefruit UART or nRF Connect):
   - `SPD:85.5` — inject speed in km/h
   - `POS:52.2297,21.0122` — inject lat/lon fix
   - `LIMIT:90` — set speed limit (in active unit)
   - `UNIT:KMH` / `UNIT:MPH` — switch unit
   - `RESET` — reset section average speed
   - `FLIP` — flip screen 180°

## Device Controls

| Button | Action | Behavior |
|---|---|---|
| **BtnA** (front M5) | Short click | Reset section average speed & alert limits (or reset stuck BLE if no GPS fix yet) |
| **BtnA** (front M5) | Long hold | Toggle unit (`km/h` ↔ `mph`) |
| **BtnB** (side) | Short click | Cycle speed limit (`30..140 km/h` or `20..80 mph`) |
| **BtnB** (side) | Long hold | Toggle sound alerts ON / OFF (mute) |
| **BtnPWR** (power) | Short click | Restart device cleanly |
| **BtnPWR** (power) | Long hold | Power off device cleanly |

## Code Architecture

| File | Single Responsibility |
|---|---|
| `config.py` | Load/save/validate `config.json`, unit conversion, speed-limit presets |
| `gps_parser.py` | Incremental BLE stream parsing (Bluefruit `!L`, NMEA 0183, text commands) |
| `speed_tracker.py` | Haversine distance, jitter/spike filter, section average speed & color bands |
| `orientation.py` | Debounced IMU gravity auto-flip controller with hysteresis |
| `alerts.py` | Speed-adaptive entry-only alert policy (hysteresis, cooldown, trip cap) & non-blocking piezo sequencer |
| `power.py` | 80 MHz CPU / Wi-Fi-off hardware setup, idle brightness dimming, and auto power-off policy |
| `ble_uart.py` | MicroPython BLE Nordic UART Service (NUS) peripheral & auto re-advertising |
| `display.py` | M5StickC Plus UIFlow2 renderer, largest-font fitting, flip & toast banners |
| `main.py` | Hardware init, button & IMU handlers, main event loop |
| `deploy.sh` | UIFlow2 firmware flashing (`esptool`) and app deployment (`mpremote`) |

## Firmware Upgrade & Deployment

1. Download the latest **UIFlow2** firmware for M5StickC Plus from the official GitHub Releases page:
   - [m5stack/uiflow-micropython releases](https://github.com/m5stack/uiflow-micropython/releases) — download the `uiflow-*-esp32-4mb-stickcplus-v*.bin` asset (do not use `stickcplus2` unless you have a Plus2).
2. Plug in your M5StickC Plus via USB (directly into its bottom USB-C port, not the 18650C Hat).
3. Check current chip & firmware info:
   ```bash
   ./deploy.sh --info
   ```
4. Flash latest UIFlow2 firmware (optional backup with `--backup`) and deploy the app:
   ```bash
   ./deploy.sh --backup --flash /path/to/uiflow-*-esp32-4mb-stickcplus-v*.bin
   ```
5. Deploy code-only updates anytime:
   ```bash
   ./deploy.sh
   ```

## Running Unit Tests Locally

```bash
python3 -m unittest discover -s tests -v
```

## Tested System Version

- **Hardware:** M5Stack M5StickC Plus (`ESP32-PICO-D4`, 4 MB flash)
- **Firmware:** UIFlow2 `v2.5.6` (`uiflow-2f47686-esp32-4mb-stickcplus-v2.5.6-20261218.bin`, MicroPython `v1.27.0`)

