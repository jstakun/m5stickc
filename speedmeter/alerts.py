"""Speed-adaptive entry-only audio warning controller and non-blocking buzzer driver.

Designed for in-car use on the M5StickC Plus passive piezo buzzer (GPIO 2):
  - Uses high-clarity piezo resonant frequencies (2.8–4.0 kHz) that cut above
    low-frequency road, tire, and wind noise.
  - Scales volume and pulse duration with driving speed (city -> highway).
  - Beeps ONLY on entry into a warning band (yellow / orange / red), never
    repeating continuously while staying in the same band and silent when
    slowing down.
  - Prevents nag/chatter when oscillating across a threshold via:
      1. 1.0 km/h drop-back hysteresis per band,
      2. 1-minute re-entry cooldown per band, and
      3. Per-trip cap (max 3 entry beeps per band), fully cleared on trip reset.
"""

import time

import speed_tracker

WARNING_BANDS = (
    speed_tracker.BAND_YELLOW,
    speed_tracker.BAND_ORANGE,
    speed_tracker.BAND_RED,
)

# Minimum km/h over the speed limit where each warning band starts.
BAND_EXCESS_THRESHOLDS_KMH = {
    speed_tracker.BAND_YELLOW: 0.0,
    speed_tracker.BAND_ORANGE: speed_tracker.YELLOW_OVER_KMH,
    speed_tracker.BAND_RED: speed_tracker.ORANGE_OVER_KMH,
}

BAND_RANK = {
    speed_tracker.BAND_IDLE: 0,
    speed_tracker.BAND_GREEN: 1,
    speed_tracker.BAND_YELLOW: 2,
    speed_tracker.BAND_ORANGE: 3,
    speed_tracker.BAND_RED: 4,
}

HYSTERESIS_KMH = 1.0
REENTRY_COOLDOWN_MS = 60000  # 1 minute per band
MAX_BEEPS_PER_BAND_PER_TRIP = 3

# Base tone patterns: list of (frequency_hz, duration_ms); 0 Hz is silence.
# Tuned to the M5StickC Plus piezo resonance sweet spot (3.8–4.2 kHz).
_BASE_PATTERNS = {
    speed_tracker.BAND_YELLOW: ((3800, 100),),
    speed_tracker.BAND_ORANGE: ((4000, 120), (0, 70), (4000, 120)),
    speed_tracker.BAND_RED: (
        (4200, 140),
        (0, 60),
        (3800, 120),
        (0, 60),
        (4200, 180),
    ),
}


def _ticks_diff_ms(now_ms, earlier_ms):
    """Compute signed millisecond delta safely across MicroPython ticks wrap."""
    ticks_diff = getattr(time, "ticks_diff", None)
    if ticks_diff is not None:
        return ticks_diff(now_ms, earlier_ms)
    return now_ms - earlier_ms


def compute_audio_profile(speed_kmh):
    """Return ``(volume_0_255, duration_scale)`` adapted to cabin noise at speed.

    - City (< 70 km/h): softer duty cycle, shorter pulses.
    - Suburban (70..100 km/h): strong duty cycle, medium pulses.
    - Highway (>= 100 km/h): full 50% square-wave PWM duty (max piezo output)
      and longer punchy pulses over wind/tire noise.
    """
    spd = max(0.0, float(speed_kmh or 0.0))
    if spd < 70.0:
        return 175, 0.90
    if spd < 100.0:
        return 220, 1.05
    return 255, 1.25


def build_tone_pattern(band, speed_kmh):
    """Build speed-scaled ``(volume, [(freq_hz, duration_ms), ...])`` for a band."""
    base = _BASE_PATTERNS.get(band)
    if not base:
        return None
    volume, dur_scale = compute_audio_profile(speed_kmh)
    steps = []
    for freq_hz, dur_ms in base:
        scaled_ms = max(40, int(round(dur_ms * dur_scale))) if freq_hz > 0 else dur_ms
        steps.append((freq_hz, scaled_ms))
    return volume, steps


class AlertController:
    """Pure-Python entry-only alert policy with hysteresis, cooldown, and per-trip cap."""

    def __init__(
        self,
        muted=False,
        hysteresis_kmh=HYSTERESIS_KMH,
        cooldown_ms=REENTRY_COOLDOWN_MS,
        max_beeps_per_band=MAX_BEEPS_PER_BAND_PER_TRIP,
    ):
        self.muted = bool(muted)
        self._hysteresis_kmh = float(hysteresis_kmh)
        self._cooldown_ms = int(cooldown_ms)
        self._max_beeps_per_band = int(max_beeps_per_band)
        self._armed = {}
        self._last_beep_ms = {}
        self._beep_count = {}
        self.reset()

    def reset(self):
        """Re-arm all warning bands and clear cooldowns/counters for a new trip."""
        for band in WARNING_BANDS:
            self._armed[band] = True
            self._last_beep_ms[band] = None
            self._beep_count[band] = 0

    def set_muted(self, muted):
        """Enable or disable sound alerts without losing hysteresis state."""
        self.muted = bool(muted)

    def get_beep_count(self, band):
        """Return how many entry alerts have fired for ``band`` in the current trip."""
        return self._beep_count.get(band, 0)

    def _rearm_bands_below(self, excess_kmh):
        """Re-arm any warning band once speed drops at least hysteresis below it."""
        for band in WARNING_BANDS:
            threshold = BAND_EXCESS_THRESHOLDS_KMH[band]
            if excess_kmh <= (threshold - self._hysteresis_kmh):
                self._armed[band] = True

    def _disarm_at_or_below(self, target_band):
        """Disarm ``target_band`` and all lower warning bands upon entry."""
        target_rank = BAND_RANK[target_band]
        for band in WARNING_BANDS:
            if BAND_RANK[band] <= target_rank:
                self._armed[band] = False

    def evaluate(self, avg_kmh, limit_kmh, current_kmh, now_ms):
        """Evaluate current speed against limit; return ``(volume, steps)`` or None."""
        if avg_kmh is None:
            return None

        excess_kmh = avg_kmh - limit_kmh
        self._rearm_bands_below(excess_kmh)

        band = speed_tracker.classify_speed_band(avg_kmh, limit_kmh)
        if band not in self._armed:
            return None

        if not self._armed[band]:
            return None

        # Entering this warning band: disarm it (and lower bands) until drop-back.
        self._disarm_at_or_below(band)

        if self.muted:
            return None
        if self._beep_count[band] >= self._max_beeps_per_band:
            return None

        last_ms = self._last_beep_ms[band]
        if last_ms is not None and _ticks_diff_ms(now_ms, last_ms) < self._cooldown_ms:
            return None

        self._beep_count[band] += 1
        self._last_beep_ms[band] = now_ms
        ref_speed = max(avg_kmh, current_kmh if current_kmh is not None else 0.0)
        return build_tone_pattern(band, ref_speed)


class BuzzerPlayer:
    """Non-blocking direct GPIO 2 square-wave PWM piezo tone sequencer.

    Releases ``M5.Speaker`` on startup so direct 50% duty PWM can drive the
    passive piezo buzzer at maximum resonant output (3.8–4.2 kHz).
    """

    def __init__(self, speaker=None, buzzer_pin=2):
        self._speaker = speaker
        self._buzzer_pin = int(buzzer_pin)
        self._pwm = None
        self._queue = []
        self._step_end_ms = 0
        self._volume = 255
        self._active = False
        self._release_speaker()

    def _release_speaker(self):
        """Release M5.Speaker's LEDC channel so direct GPIO PWM owns the piezo pin."""
        if self._speaker is not None:
            try:
                self._speaker.stop()
                self._speaker.end()
            except Exception:
                pass

    def is_active(self):
        """Return True while a tone sequence is currently playing."""
        return self._active

    def play(self, volume, steps, now_ms):
        """Start playing a sequence of ``(freq_hz, duration_ms)`` steps immediately."""
        if not steps:
            return
        self.stop()
        self._volume = max(0, min(255, int(volume)))
        self._queue = list(steps)
        self._active = True
        self._advance(now_ms)

    def poll(self, now_ms):
        """Advance the tone sequencer without blocking the main event loop."""
        if not self._active:
            return
        if _ticks_diff_ms(now_ms, self._step_end_ms) >= 0:
            self._advance(now_ms)

    def stop(self):
        """Silence the buzzer immediately and clear any pending steps."""
        self._queue = []
        self._active = False
        self._stop_tone()

    def _advance(self, now_ms):
        """Trigger the next tone or pause step, or finish playback."""
        if not self._queue:
            self.stop()
            return

        freq_hz, dur_ms = self._queue.pop(0)
        ticks_add = getattr(time, "ticks_add", None)
        self._step_end_ms = (
            ticks_add(now_ms, dur_ms) if ticks_add is not None else now_ms + dur_ms
        )
        if freq_hz > 0:
            self._start_tone(freq_hz)
        else:
            self._stop_tone()

    def _start_tone(self, freq_hz):
        """Drive the piezo directly with a square-wave PWM signal on GPIO 2."""
        try:
            from machine import Pin, PWM

            if self._pwm is None:
                self._pwm = PWM(Pin(self._buzzer_pin))
            self._pwm.freq(int(freq_hz))
            # Scale 0..255 volume onto piezo square-wave duty (max 50% = 32768).
            duty_u16 = int((self._volume / 255.0) * 32768)
            self._pwm.duty_u16(duty_u16)
        except Exception:
            pass

    def _stop_tone(self):
        """Silence active PWM output on GPIO 2."""
        if self._pwm is not None:
            try:
                self._pwm.duty_u16(0)
            except Exception:
                pass
