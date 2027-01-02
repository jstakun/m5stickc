"""Power-saving hardware setup and adaptive brightness / auto-off policy.

Reduces M5StickC Plus battery draw without affecting driving legibility:
  - Runs the ESP32 CPU at 80 MHz (the minimum frequency supporting BLE).
  - Explicitly disables Wi-Fi STA/AP radios.
  - Keeps LCD backlight at full configured brightness while BLE updates are
    arriving (or after button interaction), dimming only after sustained idle.
  - Automatically powers off if left disconnected and idle (e.g. forgotten in
    the car), while never powering off during an active BLE connection.
"""

import time

CPU_FREQ_HZ = 80000000  # 80 MHz: lowest ESP32 frequency with full BLE support

LOOP_SLEEP_IDLE_MS = 50
LOOP_SLEEP_ACTIVE_AUDIO_MS = 15

DEFAULT_IDLE_BRIGHTNESS = 55
DEFAULT_IDLE_DIM_S = 60
DEFAULT_AUTO_OFF_MIN = 10


def _ticks_diff_ms(now_ms, earlier_ms):
    """Compute signed millisecond delta safely across MicroPython ticks wrap."""
    ticks_diff = getattr(time, "ticks_diff", None)
    if ticks_diff is not None:
        return ticks_diff(now_ms, earlier_ms)
    return now_ms - earlier_ms


def configure_low_power_hardware():
    """Lower ESP32 clock to 80 MHz and explicitly power down Wi-Fi interfaces."""
    try:
        import machine

        if machine.freq() != CPU_FREQ_HZ:
            machine.freq(CPU_FREQ_HZ)
    except Exception:
        pass

    try:
        import network

        for iface_id in (network.STA_IF, network.AP_IF):
            wlan = network.WLAN(iface_id)
            if wlan.active():
                wlan.active(False)
    except Exception:
        pass


class PowerPolicy:
    """Pure-Python brightness dimming, loop sleep, and auto power-off controller."""

    def __init__(
        self,
        active_brightness=200,
        idle_brightness=DEFAULT_IDLE_BRIGHTNESS,
        idle_dim_s=DEFAULT_IDLE_DIM_S,
        auto_off_min=DEFAULT_AUTO_OFF_MIN,
        start_ms=0,
    ):
        self.active_brightness = int(active_brightness)
        self.idle_brightness = min(self.active_brightness, int(idle_brightness))
        self.idle_dim_ms = max(0, int(idle_dim_s)) * 1000
        self.auto_off_ms = max(0, int(auto_off_min)) * 60000
        self._last_activity_ms = start_ms

    def record_activity(self, now_ms):
        """Mark BLE data receipt or button interaction to keep full brightness."""
        self._last_activity_ms = now_ms

    def target_brightness(self, now_ms):
        """Return active brightness when BLE/buttons are active, else dimmed level."""
        if self.idle_dim_ms <= 0:
            return self.active_brightness
        idle_ms = _ticks_diff_ms(now_ms, self._last_activity_ms)
        if idle_ms >= self.idle_dim_ms:
            return self.idle_brightness
        return self.active_brightness

    def should_auto_power_off(self, now_ms, ble_connected):
        """Return True if disconnected and idle longer than ``auto_off_ms``."""
        if self.auto_off_ms <= 0 or ble_connected:
            return False
        idle_ms = _ticks_diff_ms(now_ms, self._last_activity_ms)
        return idle_ms >= self.auto_off_ms

    def loop_sleep_ms(self, buzzer_active):
        """Return fast sleep during audio tone sequencing, relaxed sleep otherwise."""
        return LOOP_SLEEP_ACTIVE_AUDIO_MS if buzzer_active else LOOP_SLEEP_IDLE_MS
