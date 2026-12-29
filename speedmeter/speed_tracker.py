"""Section / trip average speed calculator and threshold band classification.

Computes live section average speed as ``total_distance / elapsed_time`` from
the moment a section starts (or is reset via BtnA), making it ideal for
average-speed camera zones as well as general trip monitoring.

This module has no hardware dependencies so it can be unit-tested on a host PC.
"""

import math
import time

EARTH_RADIUS_M = 6371000.0
MAX_PLAUSIBLE_SPEED_MS = 120.0  # ~432 km/h upper guard against GPS teleport spikes
MIN_ELAPSED_FOR_AVG_S = 1.0
DEFAULT_START_MOVE_M = 5.0      # Movement threshold to auto-start trip timer
DEFAULT_START_SPEED_KMH = 5.0   # Speed threshold to auto-start trip timer

# Background color thresholds (always evaluated in km/h over the speed limit).
YELLOW_OVER_KMH = 5.0
ORANGE_OVER_KMH = 10.0

# Adaptive display refresh range (milliseconds) based on speed change magnitude.
ADAPTIVE_MIN_MS = 1000
ADAPTIVE_MAX_MS = 5000
ADAPTIVE_STEADY_DELTA_KMH = 0.3
ADAPTIVE_FAST_DELTA_KMH = 3.0

BAND_IDLE = "idle"
BAND_GREEN = "green"
BAND_YELLOW = "yellow"
BAND_ORANGE = "orange"
BAND_RED = "red"


def haversine_distance_m(lat1, lon1, lat2, lon2):
    """Return great-circle distance in meters between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)

    sin_phi = math.sin(d_phi * 0.5)
    sin_lam = math.sin(d_lam * 0.5)
    a = sin_phi * sin_phi + math.cos(phi1) * math.cos(phi2) * sin_lam * sin_lam
    a = min(1.0, max(0.0, a))
    return 2.0 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def classify_speed_band(avg_speed_kmh, limit_kmh):
    """Map average speed (km/h) against the speed limit (km/h) to a color band.

    Rules:
      - ``None``                         -> ``idle`` (waiting for GPS fix)
      - ``<= limit_kmh``                 -> ``green`` (at or below limit)
      - ``<= limit_kmh + 5.0``           -> ``yellow`` (up to 5 km/h over)
      - ``<= limit_kmh + 10.0``          -> ``orange`` (up to 10 km/h over)
      - ``> limit_kmh + 10.0``           -> ``red`` (more than 10 km/h over)
    """
    if avg_speed_kmh is None:
        return BAND_IDLE
    excess = avg_speed_kmh - limit_kmh
    if excess <= 0.0:
        return BAND_GREEN
    if excess <= YELLOW_OVER_KMH:
        return BAND_YELLOW
    if excess <= ORANGE_OVER_KMH:
        return BAND_ORANGE
    return BAND_RED


def format_elapsed_time(elapsed_s):
    """Format elapsed section seconds as ``MM:SS`` (or ``H:MM:SS`` if >= 1 hour)."""
    total = max(0, int(elapsed_s))
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return "{:d}:{:02d}:{:02d}".format(hours, minutes, seconds)
    return "{:02d}:{:02d}".format(minutes, seconds)


def _ticks_diff_ms(now_ms, earlier_ms):
    """Compute signed millisecond delta safely across MicroPython ticks wrap."""
    ticks_diff = getattr(time, "ticks_diff", None)
    if ticks_diff is not None:
        return ticks_diff(now_ms, earlier_ms)
    return now_ms - earlier_ms


class SectionSpeedTracker:
    """Tracks distance, elapsed time, and average speed for the active section.

    Waits for actual movement (``start_move_m`` or ``start_speed_kmh``) before
    starting the elapsed timer so parked GPS fixes do not skew the trip average.
    """

    def __init__(
        self,
        min_move_m=1.5,
        start_move_m=DEFAULT_START_MOVE_M,
        start_speed_kmh=DEFAULT_START_SPEED_KMH,
    ):
        self.min_move_m = float(min_move_m)
        self.start_move_m = float(start_move_m)
        self.start_speed_kmh = float(start_speed_kmh)
        self.has_gps_lock = False
        self.start_ms = None
        self.last_fix_ms = None
        self.last_lat = None
        self.last_lon = None
        self.total_distance_m = 0.0
        self.current_speed_kmh = None
        self.fix_count = 0

    def reset(self):
        """Clear accumulated section distance and re-arm auto-start on movement."""
        self.has_gps_lock = False
        self.start_ms = None
        self.last_fix_ms = None
        self.last_lat = None
        self.last_lon = None
        self.total_distance_m = 0.0
        self.current_speed_kmh = None
        self.fix_count = 0

    def update_position(self, lat, lon, now_ms, reported_speed_kmh=None):
        """Incorporate a new GPS position fix and update section metrics."""
        if not self.has_gps_lock:
            self.has_gps_lock = True
            self.last_fix_ms = now_ms
            self.last_lat = lat
            self.last_lon = lon
            self.fix_count = 1
            if reported_speed_kmh is not None and reported_speed_kmh >= self.start_speed_kmh:
                self.start_ms = now_ms
                self.current_speed_kmh = reported_speed_kmh
            else:
                self.current_speed_kmh = 0.0
            return

        dt_ms = _ticks_diff_ms(now_ms, self.last_fix_ms)
        if dt_ms <= 0:
            return
        dt_s = dt_ms / 1000.0

        step_m = haversine_distance_m(self.last_lat, self.last_lon, lat, lon)
        derived_speed_ms = step_m / dt_s

        # Reject impossible GPS teleport spikes without corrupting the section.
        if derived_speed_ms > MAX_PLAUSIBLE_SPEED_MS:
            self.last_fix_ms = now_ms
            self.last_lat = lat
            self.last_lon = lon
            return

        # Armed (GPS locked, stationary): wait for real movement to start timer.
        if self.start_ms is None:
            moving_by_speed = (
                reported_speed_kmh is not None
                and reported_speed_kmh >= self.start_speed_kmh
            )
            if step_m >= self.start_move_m or moving_by_speed:
                self.start_ms = self.last_fix_ms
                self.total_distance_m = step_m if step_m >= self.min_move_m else 0.0
                self.last_lat = lat
                self.last_lon = lon
                self.current_speed_kmh = (
                    reported_speed_kmh
                    if reported_speed_kmh is not None
                    else derived_speed_ms * 3.6
                )
            else:
                # Stay anchored at stationary position; refresh last_fix_ms for staleness.
                self.current_speed_kmh = 0.0
            self.last_fix_ms = now_ms
            self.fix_count += 1
            return

        # Active trip: accumulate distance while filtering stationary GPS drift.
        if step_m >= self.min_move_m:
            self.total_distance_m += step_m
            self.last_lat = lat
            self.last_lon = lon
            if reported_speed_kmh is not None:
                self.current_speed_kmh = reported_speed_kmh
            else:
                self.current_speed_kmh = derived_speed_ms * 3.6
        else:
            self.current_speed_kmh = (
                reported_speed_kmh if reported_speed_kmh is not None else 0.0
            )

        self.last_fix_ms = now_ms
        self.fix_count += 1

    def update_speed_only(self, speed_kmh, now_ms):
        """Incorporate a speed-only reading (e.g. ``$GPVTG`` or ``SPD:`` command).

        Integrates distance via trapezoidal rule once movement begins.
        """
        if speed_kmh < 0.0:
            return
        self.has_gps_lock = True
        if self.start_ms is None:
            self.last_fix_ms = now_ms
            self.fix_count += 1
            if speed_kmh >= self.start_speed_kmh:
                self.start_ms = now_ms
                self.current_speed_kmh = speed_kmh
            else:
                self.current_speed_kmh = 0.0
            return

        dt_ms = _ticks_diff_ms(now_ms, self.last_fix_ms)
        if dt_ms <= 0:
            return
        dt_s = dt_ms / 1000.0

        prev_kmh = self.current_speed_kmh if self.current_speed_kmh is not None else speed_kmh
        step_m = ((prev_kmh + speed_kmh) * 0.5 / 3.6) * dt_s
        self.total_distance_m += max(0.0, step_m)
        self.current_speed_kmh = speed_kmh
        self.last_fix_ms = now_ms
        self.fix_count += 1

    def get_elapsed_s(self, now_ms):
        """Return elapsed seconds since movement started in the active section."""
        if self.start_ms is None:
            return 0.0
        dt_ms = _ticks_diff_ms(now_ms, self.start_ms)
        return max(0.0, dt_ms / 1000.0)

    def get_fix_elapsed_s(self):
        """Return elapsed seconds between section start and the latest GPS fix.

        Using ``last_fix_ms`` instead of live ``now_ms`` prevents average speed
        from drifting downward between consecutive GPS updates.
        """
        if self.start_ms is None or self.last_fix_ms is None:
            return 0.0
        dt_ms = _ticks_diff_ms(self.last_fix_ms, self.start_ms)
        return max(0.0, dt_ms / 1000.0)

    def get_average_speed_kmh(self, now_ms):
        """Return section average speed (km/h), 0.0 when armed, or None before GPS lock."""
        if not self.has_gps_lock:
            return None
        if self.start_ms is None:
            return 0.0
        elapsed_s = self.get_fix_elapsed_s()
        if elapsed_s < MIN_ELAPSED_FOR_AVG_S:
            return self.current_speed_kmh if self.current_speed_kmh is not None else 0.0
        return (self.total_distance_m / elapsed_s) * 3.6

    def is_stale(self, now_ms, timeout_ms=15000):
        """Return True if GPS fixes have stopped arriving longer than timeout_ms."""
        if self.last_fix_ms is None:
            return False
        return _ticks_diff_ms(now_ms, self.last_fix_ms) > timeout_ms

    def get_snapshot(self, now_ms, limit_kmh):
        """Return a read-only dictionary snapshot of all values needed for display."""
        avg_kmh = self.get_average_speed_kmh(now_ms)
        return {
            "has_fix": self.has_gps_lock,
            "started": self.start_ms is not None,
            "avg_kmh": avg_kmh,
            "current_kmh": self.current_speed_kmh,
            "distance_m": self.total_distance_m,
            "elapsed_s": self.get_elapsed_s(now_ms),
            "band": classify_speed_band(avg_kmh, limit_kmh),
            "stale": self.is_stale(now_ms),
            "fix_count": self.fix_count,
        }


def compute_adaptive_interval_ms(
    delta_kmh,
    band_changed=False,
    min_ms=ADAPTIVE_MIN_MS,
    max_ms=ADAPTIVE_MAX_MS,
):
    """Compute display refresh interval in ``[min_ms, max_ms]`` from speed delta.

    - Large speed changes (>= 3.0 km/h) or color-band transitions refresh in 1 s.
    - Steady cruising (<= 0.3 km/h change) refreshes gently every 5 s.
    - Intermediate changes linearly interpolate between 5 s and 1 s.
    """
    if band_changed:
        return min_ms
    change = abs(delta_kmh)
    if change >= ADAPTIVE_FAST_DELTA_KMH:
        return min_ms
    if change <= ADAPTIVE_STEADY_DELTA_KMH:
        return max_ms
    ratio = (change - ADAPTIVE_STEADY_DELTA_KMH) / (
        ADAPTIVE_FAST_DELTA_KMH - ADAPTIVE_STEADY_DELTA_KMH
    )
    return int(round(max_ms - ratio * (max_ms - min_ms)))


class AdaptiveSpeedFilter:
    """Gates displayed average speed updates to an adaptive 1..5 second cadence."""

    def __init__(self, min_ms=ADAPTIVE_MIN_MS, max_ms=ADAPTIVE_MAX_MS):
        self._min_ms = int(min_ms)
        self._max_ms = int(max_ms)
        self._displayed_avg_kmh = None
        self._displayed_band = BAND_IDLE
        self._last_has_fix = False
        self._last_started = False
        self._last_update_ms = None

    def reset(self):
        """Clear cached display state so the next snapshot renders immediately."""
        self._displayed_avg_kmh = None
        self._displayed_band = BAND_IDLE
        self._last_has_fix = False
        self._last_started = False
        self._last_update_ms = None

    def apply(self, snapshot, now_ms, limit_kmh, force=False):
        """Return a snapshot with adaptively paced ``avg_kmh`` and ``band``."""
        new_avg = snapshot["avg_kmh"]
        new_has_fix = snapshot["has_fix"]
        new_started = snapshot["started"]
        new_band = classify_speed_band(new_avg, limit_kmh)

        state_switched = (
            force
            or self._last_update_ms is None
            or new_has_fix != self._last_has_fix
            or new_started != self._last_started
            or new_avg is None
            or self._displayed_avg_kmh is None
        )

        should_commit = state_switched
        if not should_commit:
            delta_kmh = abs(new_avg - self._displayed_avg_kmh)
            band_changed = new_band != self._displayed_band
            required_ms = compute_adaptive_interval_ms(
                delta_kmh,
                band_changed=band_changed,
                min_ms=self._min_ms,
                max_ms=self._max_ms,
            )
            elapsed_ms = _ticks_diff_ms(now_ms, self._last_update_ms)
            if elapsed_ms >= required_ms:
                should_commit = True

        if should_commit:
            self._displayed_avg_kmh = new_avg
            self._displayed_band = new_band
            self._last_has_fix = new_has_fix
            self._last_started = new_started
            self._last_update_ms = now_ms

        # Always re-evaluate color band if limit changed while keeping displayed avg.
        effective_band = classify_speed_band(self._displayed_avg_kmh, limit_kmh)
        self._displayed_band = effective_band

        gated = dict(snapshot)
        gated["avg_kmh"] = self._displayed_avg_kmh
        gated["band"] = effective_band
        return gated
