# M5StickC Plus MicroPython Applications

A collection of standalone MicroPython applications for the **M5Stack M5StickC Plus**.

## Applications

### 1. Glucose Level Monitor ([diab/README.md](diab/README.md))
- **Firmware:** UIFlow 1 (MicroPython)
- **Description:** Visualizes live CGM glucose readings and trend charts from a Nightscout cloud database over Wi-Fi, with color-coded thresholds, directional arrows, IMU auto-flip, battery monitoring, and audio/LED alerts.

### 2. BLE Average Speedmeter ([speedmeter/README.md](speedmeter/README.md))
- **Firmware:** UIFlow2 (MicroPython)
- **Description:** Live section / trip average speed meter designed for average-speed zones. Receives GPS NMEA data over BLE Nordic UART Service (works alongside Wired and Wireless Android Auto via the [BLE GPS Bridge](https://github.com/jstakun/android-ble-gps-bridge) Android app), auto-starts on movement, updates adaptively every 1–5 s, supports `km/h` and `mph`, auto-flips with the built-in IMU, and changes background color based on configurable speed limits (green / yellow +5 / orange +10 / red >+10 km/h).
