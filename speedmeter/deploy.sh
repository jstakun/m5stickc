#!/usr/bin/env bash
# Firmware update & MicroPython deployment script for M5StickC Plus Speedmeter.
#
# Usage:
#   ./deploy.sh                          # Deploy app files to connected device
#   ./deploy.sh --port /dev/ttyUSB0      # Specify serial port explicitly
#   ./deploy.sh --flash <uiflow2.bin>    # Flash UIFlow2 firmware, then deploy
#   ./deploy.sh --backup                 # Backup existing /flash files first
#   ./deploy.sh --info                   # Show chip & current firmware info

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT=""
FIRMWARE_BIN=""
DO_BACKUP=0
INFO_ONLY=0
BAUD_FLASH=1500000

APP_FILES=(
  "config.py"
  "gps_parser.py"
  "speed_tracker.py"
  "orientation.py"
  "alerts.py"
  "power.py"
  "ble_uart.py"
  "display.py"
  "main.py"
)

usage() {
  sed -n '2,10p' "$0"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port)
      PORT="$2"
      shift 2
      ;;
    --flash)
      FIRMWARE_BIN="$2"
      shift 2
      ;;
    --backup)
      DO_BACKUP=1
      shift
      ;;
    --info)
      INFO_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage
      exit 1
      ;;
  esac
done

detect_port() {
  if [[ -n "$PORT" ]]; then
    echo "$PORT"
    return
  fi
  for candidate in /dev/ttyUSB0 /dev/ttyACM0 /dev/ttyUSB1 /dev/ttyACM1; do
    if [[ -e "$candidate" ]]; then
      echo "$candidate"
      return
    fi
  done
  echo ""
}

PORT="$(detect_port)"
if [[ -z "$PORT" ]]; then
  echo "ERROR: No M5StickC Plus serial device found (/dev/ttyUSB* or /dev/ttyACM*)." >&2
  echo "Plug in the M5StickC Plus via USB and re-run." >&2
  exit 1
fi

echo "Using serial port: $PORT"

if [[ "$INFO_ONLY" -eq 1 ]]; then
  echo "--- Chip info (esptool) ---"
  esptool --port "$PORT" chip-id || true
  echo "--- MicroPython / UIFlow version ---"
  mpremote connect "$PORT" resume exec "import sys, os; print(sys.implementation); print(os.uname())" || true
  echo "--- /flash contents ---"
  mpremote connect "$PORT" resume fs ls :/flash || true
  exit 0
fi

if [[ "$DO_BACKUP" -eq 1 ]]; then
  BACKUP_DIR="${SCRIPT_DIR}/backup_$(date +%Y%m%d_%H%M%S)"
  mkdir -p "$BACKUP_DIR"
  echo "Backing up /flash/config.json (if present) to $BACKUP_DIR..."
  mpremote connect "$PORT" resume fs cp :/flash/config.json "${BACKUP_DIR}/config.json" || true
fi

if [[ -n "$FIRMWARE_BIN" ]]; then
  if [[ ! -f "$FIRMWARE_BIN" ]]; then
    echo "ERROR: Firmware file not found: $FIRMWARE_BIN" >&2
    exit 1
  fi
  echo "Flashing UIFlow2 firmware ($FIRMWARE_BIN) at 0x0..."
  esptool --chip esp32 --port "$PORT" --baud "$BAUD_FLASH" \
    --before default-reset --after hard-reset \
    write-flash -z --flash_mode dio --flash_freq 40m --flash_size detect \
    0x0 "$FIRMWARE_BIN"
  echo "Waiting 4 seconds for UIFlow2 first boot..."
  sleep 4
fi

echo "Uploading speedmeter MicroPython modules to :/flash/..."
for file in "${APP_FILES[@]}"; do
  echo "  -> $file"
  mpremote connect "$PORT" resume fs cp "${SCRIPT_DIR}/${file}" ":/flash/${file}"
done

# Seed config.json only if it does not already exist on the device.
if ! mpremote connect "$PORT" resume fs ls :/flash/config.json >/dev/null 2>&1; then
  echo "  -> config.json (from config.json.sample)"
  mpremote connect "$PORT" resume fs cp "${SCRIPT_DIR}/config.json.sample" ":/flash/config.json"
else
  echo "  -> keeping existing :/flash/config.json"
fi

echo "Configuring UIFlow2 NVS boot_option=0 (boot directly into main.py)..."
mpremote connect "$PORT" resume exec \
  "import esp32; n=esp32.NVS('uiflow'); n.set_u8('boot_option', 0); n.commit(); print('boot_option set to 0')"

echo "Resetting M5StickC Plus..."
mpremote connect "$PORT" resume reset
echo "Deployment complete!"
