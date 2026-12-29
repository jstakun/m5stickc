"""Automatic landscape screen-flip detection using the M5StickC Plus IMU.

Uses gravity along the accelerometer X-axis with hysteresis and consecutive-
sample debouncing so physically flipping the device rotates the display 180
degrees smoothly while ignoring brief road vibrations or flat-table resting.

This module has no hardware dependencies so it can be unit-tested on a host PC.
"""

DEFAULT_THRESHOLD_G = 0.45
DEFAULT_CONFIRM_SAMPLES = 2


def classify_accel_orientation(accel_x, threshold_g=DEFAULT_THRESHOLD_G, invert=False):
    """Map raw IMU X-axis acceleration (in g) to target flipped state or None.

    On M5StickC Plus under UIFlow2 (M5Unified), normal landscape (rotation 1)
    reads positive X gravity (``+0.45..+1.0g``), while flipped landscape
    (rotation 3) reads negative X gravity (``-0.45..-1.0g``).

    Returns:
      - ``False`` when tilted past ``+threshold_g`` (normal landscape, rotation 1)
      - ``True``  when tilted past ``-threshold_g`` (flipped landscape, rotation 3)
      - ``None``  inside the deadband (e.g. lying flat on a desk)
    """
    if accel_x is None:
        return None
    val = -accel_x if invert else accel_x
    if val >= threshold_g:
        return False
    if val <= -threshold_g:
        return True
    return None


class AutoFlipController:
    """Debounced IMU auto-flip state machine with hysteresis."""

    def __init__(
        self,
        initial_flipped=False,
        threshold_g=DEFAULT_THRESHOLD_G,
        confirm_samples=DEFAULT_CONFIRM_SAMPLES,
        invert=False,
    ):
        self.flipped = bool(initial_flipped)
        self._threshold_g = float(threshold_g)
        self._confirm_samples = max(1, int(confirm_samples))
        self._invert = bool(invert)
        self._pending_target = None
        self._pending_count = 0

    def set_initial_from_accel(self, accel_x):
        """Immediately align orientation at startup if gravity exceeds threshold."""
        target = classify_accel_orientation(accel_x, self._threshold_g, self._invert)
        if target is not None:
            self.flipped = target
        self._pending_target = None
        self._pending_count = 0
        return self.flipped

    def force_flip(self, flipped):
        """Manually override orientation and clear any pending debounce counter."""
        self.flipped = bool(flipped)
        self._pending_target = None
        self._pending_count = 0

    def update(self, accel_x):
        """Process one IMU X-axis sample; return True only when orientation changes."""
        target = classify_accel_orientation(accel_x, self._threshold_g, self._invert)
        if target is None or target == self.flipped:
            self._pending_target = None
            self._pending_count = 0
            return False

        if target == self._pending_target:
            self._pending_count += 1
        else:
            self._pending_target = target
            self._pending_count = 1

        if self._pending_count >= self._confirm_samples:
            self.flipped = target
            self._pending_target = None
            self._pending_count = 0
            return True

        return False
