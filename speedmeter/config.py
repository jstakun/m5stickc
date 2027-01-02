"""Persistent configuration and unit-conversion helpers for M5StickC Plus Speedmeter.

Stores user preferences (speed limit, display unit, screen orientation, and
BLE advertising name) in ``config.json`` on the device flash filesystem.
All internal speed calculations use km/h so warning thresholds (+5 / +10 km/h)
remain exact regardless of the chosen display unit.
"""

try:
    import ujson as json
except ImportError:
    import json

CONFIG_PATH = "config.json"

UNIT_KMH = "kmh"
UNIT_MPH = "mph"

KMH_TO_MPH = 0.621371192237334
METERS_PER_KM = 1000.0
METERS_PER_MILE = 1609.344

# Common speed-limit presets cycled by short-pressing BtnB.
SPEED_LIMITS_KMH = (30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140)
SPEED_LIMITS_MPH = (20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80)

DEFAULT_CONFIG = {
    "speed_limit_kmh": 80,
    "unit": UNIT_KMH,
    "flipped": False,
    "auto_flip": True,
    "invert_auto_flip": False,
    "sound": True,
    "brightness": 200,
    "idle_brightness": 55,
    "idle_dim_s": 60,
    "auto_off_min": 10,
    "ble_name": "M5-Speedo",
    "min_move_m": 1.5,
}


def default_config():
    """Return a fresh mutable copy of the default configuration dictionary."""
    return dict(DEFAULT_CONFIG)


def validate_config(raw):
    """Sanitize and normalize a raw configuration dictionary.

    Missing keys are populated with defaults and out-of-range values are
    clamped so a partial or edited ``config.json`` never crashes startup.
    """
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg

    limit = raw.get("speed_limit_kmh", cfg["speed_limit_kmh"])
    if isinstance(limit, (int, float)) and 10 <= limit <= 300:
        cfg["speed_limit_kmh"] = int(round(limit))

    unit = raw.get("unit", cfg["unit"])
    if unit in (UNIT_KMH, UNIT_MPH):
        cfg["unit"] = unit

    cfg["flipped"] = bool(raw.get("flipped", cfg["flipped"]))
    cfg["auto_flip"] = bool(raw.get("auto_flip", cfg["auto_flip"]))
    cfg["invert_auto_flip"] = bool(
        raw.get("invert_auto_flip", cfg["invert_auto_flip"])
    )
    cfg["sound"] = bool(raw.get("sound", cfg["sound"]))

    brightness = raw.get("brightness", cfg["brightness"])
    if isinstance(brightness, (int, float)):
        cfg["brightness"] = max(20, min(255, int(brightness)))

    idle_brightness = raw.get("idle_brightness", cfg["idle_brightness"])
    if isinstance(idle_brightness, (int, float)):
        cfg["idle_brightness"] = max(10, min(cfg["brightness"], int(idle_brightness)))

    idle_dim_s = raw.get("idle_dim_s", cfg["idle_dim_s"])
    if isinstance(idle_dim_s, (int, float)) and 0 <= idle_dim_s <= 3600:
        cfg["idle_dim_s"] = int(idle_dim_s)

    auto_off_min = raw.get("auto_off_min", cfg["auto_off_min"])
    if isinstance(auto_off_min, (int, float)) and 0 <= auto_off_min <= 240:
        cfg["auto_off_min"] = int(auto_off_min)

    ble_name = raw.get("ble_name", cfg["ble_name"])
    if isinstance(ble_name, str) and 1 <= len(ble_name) <= 18:
        cfg["ble_name"] = ble_name

    min_move = raw.get("min_move_m", cfg["min_move_m"])
    if isinstance(min_move, (int, float)) and 0.0 <= min_move <= 20.0:
        cfg["min_move_m"] = float(min_move)

    return cfg


def load_config(path=CONFIG_PATH):
    """Load configuration from JSON file on flash, falling back to defaults."""
    try:
        with open(path, "r") as handle:
            raw = json.loads(handle.read())
        return validate_config(raw)
    except OSError:
        return default_config()
    except ValueError:
        return default_config()


def save_config(cfg, path=CONFIG_PATH):
    """Persist validated configuration to JSON on flash.

    Returns True on success, False if writing fails.
    """
    clean = validate_config(cfg)
    try:
        with open(path, "w") as handle:
            handle.write(json.dumps(clean))
        return True
    except OSError:
        return False


def kmh_to_display(speed_kmh, unit):
    """Convert a speed in km/h to the configured display unit (km/h or mph)."""
    if unit == UNIT_MPH:
        return speed_kmh * KMH_TO_MPH
    return speed_kmh


def display_to_kmh(speed_val, unit):
    """Convert a speed from the configured display unit back to km/h."""
    if unit == UNIT_MPH:
        return speed_val / KMH_TO_MPH
    return float(speed_val)


def unit_label(unit):
    """Return the short speed unit suffix for display."""
    return "mph" if unit == UNIT_MPH else "km/h"


def format_distance(distance_m, unit):
    """Format accumulated section distance in km or mi for the status footer."""
    if unit == UNIT_MPH:
        miles = distance_m / METERS_PER_MILE
        return "{:.2f}mi".format(miles) if miles < 10.0 else "{:.1f}mi".format(miles)
    km = distance_m / METERS_PER_KM
    return "{:.2f}km".format(km) if km < 10.0 else "{:.1f}km".format(km)


def format_limit_value(limit_kmh, unit):
    """Return the integer speed limit rounded in the active display unit."""
    return int(round(kmh_to_display(limit_kmh, unit)))


def next_speed_limit_kmh(current_kmh, unit):
    """Step to the next preset speed limit in the active display unit.

    Returns the new limit stored internally in km/h (rounded to nearest int).
    """
    if unit == UNIT_MPH:
        current_mph = int(round(kmh_to_display(current_kmh, UNIT_MPH)))
        for preset_mph in SPEED_LIMITS_MPH:
            if preset_mph > current_mph:
                return int(round(display_to_kmh(preset_mph, UNIT_MPH)))
        return int(round(display_to_kmh(SPEED_LIMITS_MPH[0], UNIT_MPH)))

    for preset_kmh in SPEED_LIMITS_KMH:
        if preset_kmh > current_kmh:
            return preset_kmh
    return SPEED_LIMITS_KMH[0]


def toggle_unit(unit):
    """Toggle between metric (kmh) and imperial (mph) units."""
    return UNIT_MPH if unit == UNIT_KMH else UNIT_KMH
