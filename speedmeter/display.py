"""M5StickC Plus UIFlow2 display renderer for the live average speedmeter.

Targets the 240x135 landscape TFT of the M5StickC Plus using UIFlow2's
``M5.Display`` (M5GFX) API:
  - Background color reflects the current section average speed vs. limit:
      * dark grey : waiting for BLE / first GPS fix
      * green     : at or below speed limit
      * yellow    : up to 5 km/h over limit
      * orange    : up to 10 km/h over limit
      * red       : above 10 km/h over limit
  - Average speed value is rendered centered in white using the largest font
    that fits the 240px width (``DejaVu72`` with automatic fallback to
    ``DejaVu56`` / ``DejaVu40`` if needed).
  - Supports 180-degree landscape flipping (rotation 1 <-> 3).
"""

import time

import config
import speed_tracker

SCREEN_W = 240
SCREEN_H = 135
BAR_H = 15
SPEED_BAND_Y = BAR_H
SPEED_BAND_H = SCREEN_H - (2 * BAR_H)
SPEED_SCALES = (2.0, 1.8, 1.6, 1.4, 1.2, 1.0)

ROTATION_NORMAL = 1
ROTATION_FLIPPED = 3

COLOR_WHITE = 0xFFFFFF
COLOR_DIM_WHITE = 0xE6E6E6

# Carefully chosen RGB888 hues so white digits stay sharp in daylight.
BAND_COLORS = {
    speed_tracker.BAND_IDLE: 0x222222,
    speed_tracker.BAND_GREEN: 0x007A22,
    speed_tracker.BAND_YELLOW: 0xC49A00,
    speed_tracker.BAND_ORANGE: 0xE05A00,
    speed_tracker.BAND_RED: 0xCC0000,
}


def resolve_fonts(lcd):
    """Select the largest available speed and UI fonts on the active firmware."""
    fonts_ns = getattr(lcd, "FONTS", None)

    def _first_available(names):
        if fonts_ns is None:
            return None
        for name in names:
            font = getattr(fonts_ns, name, None)
            if font is not None:
                return font
        return None

    return {
        "speed_xl": _first_available(("DejaVu72", "DejaVu56", "DejaVu40", "DejaVu24")),
        "speed_lg": _first_available(("DejaVu56", "DejaVu40", "DejaVu24", "DejaVu18")),
        "status": _first_available(("DejaVu12", "ASCII7", "DejaVu18")),
        "toast": _first_available(("DejaVu24", "DejaVu18", "DejaVu12")),
    }


def format_speed_value(avg_kmh, unit):
    """Format the main speed readout string for maximum legibility."""
    if avg_kmh is None:
        return "--.-"
    value = config.kmh_to_display(avg_kmh, unit)
    if value < 0.0:
        value = 0.0
    if value >= 100.0:
        return "{:.0f}".format(value)
    return "{:.1f}".format(value)


class SpeedDisplay:
    """Manages M5StickC Plus screen drawing, flipping, and flicker-free updates."""

    def __init__(self, lcd, flipped=False, brightness=200):
        self._lcd = lcd
        self._fonts = resolve_fonts(lcd)
        self._bg_color = None
        self._flipped = None
        self._last_speed_str = None
        self._last_header = None
        self._last_footer = None
        self._toast_text = None
        self._toast_until_ms = 0
        self._toast_active = False

        self.set_brightness(brightness)
        self.apply_rotation(flipped)

    def set_brightness(self, level):
        """Set LCD backlight brightness (20..255)."""
        try:
            self._lcd.setBrightness(int(level))
        except AttributeError:
            pass

    def apply_rotation(self, flipped):
        """Set landscape orientation (normal or 180-degree flipped) and force redraw."""
        target = bool(flipped)
        if self._flipped == target:
            return
        self._flipped = target
        rotation = ROTATION_FLIPPED if target else ROTATION_NORMAL
        self._lcd.setRotation(rotation)
        self.invalidate()

    def invalidate(self):
        """Force full background and text redraw on the next render cycle."""
        self._bg_color = None
        self._last_speed_str = None
        self._last_header = None
        self._last_footer = None

    def show_toast(self, message, now_ms, duration_ms=1100):
        """Display a temporary feedback message (e.g. limit/unit change or reset)."""
        ticks_add = getattr(time, "ticks_add", None)
        self._toast_text = message
        self._toast_until_ms = (
            ticks_add(now_ms, duration_ms)
            if ticks_add is not None
            else now_ms + duration_ms
        )
        self._toast_active = True
        self.invalidate()

    def render(self, snapshot, cfg, ble_connected, battery_pct, now_ms):
        """Redraw screen regions that changed since the previous frame."""
        bg_color = BAND_COLORS.get(snapshot["band"], BAND_COLORS[speed_tracker.BAND_IDLE])

        # Check whether a temporary toast overlay is currently active.
        if self._toast_active:
            ticks_diff = getattr(time, "ticks_diff", None)
            remaining = (
                ticks_diff(self._toast_until_ms, now_ms)
                if ticks_diff is not None
                else self._toast_until_ms - now_ms
            )
            if remaining > 0:
                if self._bg_color != bg_color:
                    self._render_toast_screen(self._toast_text, bg_color)
                    self._bg_color = bg_color
                return
            self._toast_active = False
            self._toast_text = None
            self.invalidate()

        full_redraw = self._bg_color != bg_color
        if full_redraw:
            self._lcd.fillScreen(bg_color)
            self._bg_color = bg_color
            self._last_speed_str = None
            self._last_header = None
            self._last_footer = None

        unit = cfg["unit"]
        header_text = self._build_header(cfg, ble_connected, battery_pct)
        speed_text = format_speed_value(snapshot["avg_kmh"], unit)
        footer_text = self._build_footer(snapshot, cfg, ble_connected)

        if header_text != self._last_header:
            self._draw_bar(y=0, height=BAR_H, text=header_text, bg_color=bg_color)
            self._last_header = header_text

        if speed_text != self._last_speed_str:
            self._draw_speed_value(speed_text, bg_color)
            self._last_speed_str = speed_text

        if footer_text != self._last_footer:
            self._draw_bar(
                y=SCREEN_H - BAR_H, height=BAR_H, text=footer_text, bg_color=bg_color
            )
            self._last_footer = footer_text

    def _render_toast_screen(self, message, bg_color):
        """Render a full-screen centered confirmation banner."""
        self._lcd.fillScreen(bg_color)
        self._set_text_size(1.0)
        font = self._fonts["toast"]
        if font is not None:
            self._lcd.setFont(font)
        self._lcd.setTextColor(COLOR_WHITE, bg_color)
        text_w = self._measure_text_width(message)
        text_h = self._measure_font_height(24)
        x = max(4, (SCREEN_W - text_w) // 2)
        y = max(4, (SCREEN_H - text_h) // 2)
        self._lcd.drawString(message, x, y)

    def _draw_speed_value(self, speed_text, bg_color):
        """Draw the average speed value centered in white using maximum fitting size."""
        self._lcd.fillRect(0, SPEED_BAND_Y, SCREEN_W, SPEED_BAND_H, bg_color)

        font, scale = self._select_fitting_speed_font(speed_text)
        if font is not None:
            self._lcd.setFont(font)
        self._set_text_size(scale)
        self._lcd.setTextColor(COLOR_WHITE, bg_color)

        text_w = self._measure_text_width(speed_text)
        text_h = self._measure_font_height(100)
        x = max(2, (SCREEN_W - text_w) // 2)
        y = SPEED_BAND_Y + max(0, (SPEED_BAND_H - text_h) // 2)
        self._lcd.drawString(speed_text, x, y)
        self._set_text_size(1.0)

    def _select_fitting_speed_font(self, speed_text):
        """Choose the largest font + scale that fits inside the center speed band."""
        max_w = SCREEN_W - 6
        max_h = SPEED_BAND_H
        for key in ("speed_xl", "speed_lg"):
            font = self._fonts[key]
            if font is None:
                continue
            self._lcd.setFont(font)
            for scale in SPEED_SCALES:
                self._set_text_size(scale)
                if (
                    self._measure_text_width(speed_text) <= max_w
                    and self._measure_font_height(50) <= max_h
                ):
                    return font, scale
        self._set_text_size(1.0)
        return self._fonts["speed_lg"] or self._fonts["speed_xl"], 1.0

    def _draw_bar(self, y, height, text, bg_color):
        """Draw a single-line compact status bar at top or bottom of the display."""
        self._lcd.fillRect(0, y, SCREEN_W, height, bg_color)
        self._set_text_size(1.0)
        font = self._fonts["status"]
        if font is not None:
            self._lcd.setFont(font)
        self._lcd.setTextColor(COLOR_DIM_WHITE, bg_color)
        text_w = self._measure_text_width(text)
        text_h = self._measure_font_height(12)
        x = max(4, (SCREEN_W - text_w) // 2)
        y_text = y + max(0, (height - text_h) // 2)
        self._lcd.drawString(text, x, y_text)

    def _set_text_size(self, scale):
        """Set M5GFX font scale factor with safe fallback if unavailable."""
        try:
            self._lcd.setTextSize(scale)
        except AttributeError:
            pass

    def _build_header(self, cfg, ble_connected, battery_pct):
        """Format the top status line: BLE state, active limit + unit, mute, and battery."""
        ble_tag = "BLE" if ble_connected else "---"
        lim_val = config.format_limit_value(cfg["speed_limit_kmh"], cfg["unit"])
        u_lbl = config.unit_label(cfg["unit"])
        bat_tag = "{:d}%".format(battery_pct) if battery_pct >= 0 else "--%"
        if not cfg.get("sound", True):
            return "{} LIM:{} {} M {}".format(ble_tag, lim_val, u_lbl, bat_tag)
        return "{}  LIM:{} {}  {}".format(ble_tag, lim_val, u_lbl, bat_tag)

    def _build_footer(self, snapshot, cfg, ble_connected):
        """Format the bottom status line: connection prompt or trip distance/time."""
        if not ble_connected:
            return "Connect {}".format(cfg["ble_name"])
        if not snapshot["has_fix"]:
            return "Waiting for GPS..."
        if snapshot["stale"]:
            return "GPS signal paused"
        if not snapshot.get("started", True):
            return "GPS OK - Ready"

        dist_str = config.format_distance(snapshot["distance_m"], cfg["unit"])
        time_str = speed_tracker.format_elapsed_time(snapshot["elapsed_s"])
        now_kmh = snapshot["current_kmh"]
        if now_kmh is not None:
            now_val = int(round(config.kmh_to_display(now_kmh, cfg["unit"])))
            return "{}  {}  NOW:{}".format(dist_str, time_str, now_val)
        return "{}  {}".format(dist_str, time_str)

    def _measure_text_width(self, text):
        """Return rendered pixel width of text with safe fallback if API differs."""
        try:
            return int(self._lcd.textWidth(text))
        except AttributeError:
            return len(text) * 10

    def _measure_font_height(self, fallback_px):
        """Return rendered pixel height of the active font with safe fallback."""
        try:
            return int(self._lcd.fontHeight())
        except AttributeError:
            return fallback_px
