"""Host-side unit tests for pure-Python speedmeter modules."""

import os
import struct
import sys
import tempfile
import unittest

SPEEDMETER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SPEEDMETER_DIR not in sys.path:
    sys.path.insert(0, SPEEDMETER_DIR)

import alerts  # noqa: E402
import config  # noqa: E402
import gps_parser  # noqa: E402
import orientation  # noqa: E402
import power  # noqa: E402
import speed_tracker  # noqa: E402


def _make_bluefruit_loc(lat, lon, alt=100.0):
    payload = b"!L" + struct.pack("<fff", lat, lon, alt)
    crc = (~(sum(payload) & 0xFF)) & 0xFF
    return payload + bytes([crc])


def _make_nmea(body):
    csum = 0
    for ch in body:
        csum ^= ord(ch)
    return "${}*{:02X}\r\n".format(body, csum)


class TestConfig(unittest.TestCase):
    def test_defaults_and_validation(self):
        cfg = config.validate_config({"speed_limit_kmh": 999, "unit": "bad", "brightness": 5})
        self.assertEqual(cfg["speed_limit_kmh"], 80)
        self.assertEqual(cfg["unit"], config.UNIT_KMH)
        self.assertEqual(cfg["brightness"], 20)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            orig = config.default_config()
            orig["speed_limit_kmh"] = 120
            orig["unit"] = config.UNIT_MPH
            orig["flipped"] = True
            self.assertTrue(config.save_config(orig, path=path))
            loaded = config.load_config(path=path)
            self.assertEqual(loaded["speed_limit_kmh"], 120)
            self.assertEqual(loaded["unit"], config.UNIT_MPH)
            self.assertTrue(loaded["flipped"])

    def test_speed_limit_stepping_kmh_and_mph(self):
        self.assertEqual(config.next_speed_limit_kmh(80, config.UNIT_KMH), 90)
        self.assertEqual(config.next_speed_limit_kmh(140, config.UNIT_KMH), 30)
        next_mph_in_kmh = config.next_speed_limit_kmh(80, config.UNIT_MPH)
        self.assertEqual(config.format_limit_value(next_mph_in_kmh, config.UNIT_MPH), 55)

    def test_unit_conversion(self):
        self.assertAlmostEqual(config.kmh_to_display(100.0, config.UNIT_MPH), 62.1371, places=3)
        self.assertAlmostEqual(
            config.display_to_kmh(62.137119, config.UNIT_MPH), 100.0, places=3
        )
        self.assertEqual(config.unit_label(config.UNIT_KMH), "km/h")
        self.assertEqual(config.unit_label(config.UNIT_MPH), "mph")


class TestGpsParser(unittest.TestCase):
    def test_bluefruit_location_chunked(self):
        pkt = _make_bluefruit_loc(52.2297, 21.0122, 115.5)
        parser = gps_parser.StreamParser()
        # Split across two BLE chunks.
        self.assertEqual(parser.feed(pkt[:6]), [])
        events = parser.feed(pkt[6:])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "fix")
        self.assertAlmostEqual(events[0]["lat"], 52.2297, places=4)
        self.assertAlmostEqual(events[0]["lon"], 21.0122, places=4)
        self.assertAlmostEqual(events[0]["alt"], 115.5, places=2)

    def test_bluefruit_bad_crc_rejected(self):
        pkt = bytearray(_make_bluefruit_loc(52.2297, 21.0122))
        pkt[-1] ^= 0xFF
        self.assertIsNone(gps_parser.parse_bluefruit_location(bytes(pkt)))

    def test_nmea_rmc_and_vtg(self):
        rmc = _make_nmea("GNRMC,123519,A,5213.7820,N,02100.7320,E,054.0,084.4,281226,,,A")
        vtg = _make_nmea("GNVTG,084.4,T,,M,054.0,N,100.0,K,A")
        parser = gps_parser.StreamParser()
        events = parser.feed((rmc + vtg).encode("ascii"))
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["type"], "fix")
        self.assertAlmostEqual(events[0]["lat"], 52.2297, places=4)
        self.assertAlmostEqual(events[0]["lon"], 21.0122, places=4)
        self.assertAlmostEqual(events[0]["speed_kmh"], 54.0 * 1.852, places=2)
        self.assertEqual(events[1], {"type": "speed", "speed_kmh": 100.0})

    def test_nmea_bad_checksum_rejected(self):
        bad = "$GNRMC,123519,A,5213.7820,N,02100.7320,E,054.0,084.4,281226,,,A*00"
        self.assertIsNone(gps_parser.parse_nmea_sentence(bad))

    def test_text_commands(self):
        parser = gps_parser.StreamParser()
        events = parser.feed(b"SPD:84.5\nLIMIT:100\nUNIT:MPH\nRESET\nFLIP\n")
        self.assertEqual(events[0], {"type": "speed", "speed_kmh": 84.5})
        self.assertEqual(events[1], {"type": "cmd", "action": "limit", "value": 100.0})
        self.assertEqual(events[2], {"type": "cmd", "action": "unit", "value": "mph"})
        self.assertEqual(events[3], {"type": "cmd", "action": "reset"})
        self.assertEqual(events[4], {"type": "cmd", "action": "flip"})
        # Also verify standalone command without trailing newline.
        self.assertEqual(parser.feed(b"spd:85"), [{"type": "speed", "speed_kmh": 85.0}])


class TestSpeedTracker(unittest.TestCase):
    def test_color_band_boundaries(self):
        limit = 80.0
        self.assertEqual(speed_tracker.classify_speed_band(None, limit), "idle")
        self.assertEqual(speed_tracker.classify_speed_band(79.9, limit), "green")
        self.assertEqual(speed_tracker.classify_speed_band(80.0, limit), "green")
        self.assertEqual(speed_tracker.classify_speed_band(80.1, limit), "yellow")
        self.assertEqual(speed_tracker.classify_speed_band(85.0, limit), "yellow")
        self.assertEqual(speed_tracker.classify_speed_band(85.1, limit), "orange")
        self.assertEqual(speed_tracker.classify_speed_band(90.0, limit), "orange")
        self.assertEqual(speed_tracker.classify_speed_band(90.1, limit), "red")
        self.assertEqual(speed_tracker.classify_speed_band(120.0, limit), "red")

    def test_haversine_known_distance(self):
        # 1 degree of latitude is ~111.195 km.
        dist = speed_tracker.haversine_distance_m(52.0, 21.0, 53.0, 21.0)
        self.assertAlmostEqual(dist, 111195.0, delta=250.0)

    def test_section_average_from_positions(self):
        tracker = speed_tracker.SectionSpeedTracker(min_move_m=1.0)
        # Move ~1112 m north in 40 seconds -> ~100.08 km/h average.
        tracker.update_position(52.0000, 21.0000, now_ms=0)
        tracker.update_position(52.0050, 21.0000, now_ms=20000)
        tracker.update_position(52.0100, 21.0000, now_ms=40000)
        snap = tracker.get_snapshot(now_ms=40000, limit_kmh=90)
        self.assertTrue(snap["has_fix"])
        self.assertAlmostEqual(snap["avg_kmh"], 100.08, delta=0.5)
        self.assertEqual(snap["band"], "red")  # > 10 km/h over 90

    def test_section_average_from_speed_only_and_reset(self):
        tracker = speed_tracker.SectionSpeedTracker()
        tracker.update_speed_only(80.0, now_ms=0)
        tracker.update_speed_only(80.0, now_ms=10000)
        tracker.update_speed_only(100.0, now_ms=20000)
        # First 10s @ 80 km/h + next 10s @ avg 90 km/h -> 85 km/h overall.
        snap = tracker.get_snapshot(now_ms=20000, limit_kmh=80)
        self.assertAlmostEqual(snap["avg_kmh"], 85.0, places=2)
        self.assertEqual(snap["band"], "yellow")

        tracker.reset()
        snap_reset = tracker.get_snapshot(now_ms=21000, limit_kmh=80)
        self.assertFalse(snap_reset["has_fix"])
        self.assertEqual(snap_reset["band"], "idle")

    def test_stationary_jitter_ignored(self):
        tracker = speed_tracker.SectionSpeedTracker(min_move_m=2.0, start_move_m=5.0)
        tracker.update_position(52.229700, 21.012200, now_ms=0)
        # ~0.5m drift while parked should stay armed ("GPS OK - Ready") without starting timer.
        tracker.update_position(52.229704, 21.012200, now_ms=60000)
        snap = tracker.get_snapshot(now_ms=60000, limit_kmh=80)
        self.assertTrue(snap["has_fix"])
        self.assertFalse(snap["started"])
        self.assertEqual(snap["avg_kmh"], 0.0)
        self.assertEqual(snap["band"], "green")
        self.assertEqual(tracker.total_distance_m, 0.0)
        self.assertEqual(snap["elapsed_s"], 0.0)

        # Rolling out ~111 m in 5 seconds starts timer from t=60s (excluding parked minute).
        tracker.update_position(52.230700, 21.012200, now_ms=65000)
        snap_moving = tracker.get_snapshot(now_ms=65000, limit_kmh=80)
        self.assertTrue(snap_moving["started"])
        self.assertAlmostEqual(snap_moving["elapsed_s"], 5.0, places=2)
        self.assertAlmostEqual(snap_moving["avg_kmh"], 80.06, delta=0.5)

    def test_no_sawtooth_drift_between_fixes(self):
        tracker = speed_tracker.SectionSpeedTracker()
        tracker.update_speed_only(80.0, now_ms=0)
        tracker.update_speed_only(80.0, now_ms=5000)
        snap_at_fix = tracker.get_snapshot(now_ms=5000, limit_kmh=80)
        # 1.5 seconds later without a new fix, avg_kmh must stay 80.0 (not decay).
        snap_later = tracker.get_snapshot(now_ms=6500, limit_kmh=80)
        self.assertAlmostEqual(snap_at_fix["avg_kmh"], 80.0, places=2)
        self.assertAlmostEqual(snap_later["avg_kmh"], 80.0, places=2)


class TestAdaptiveSpeedFilter(unittest.TestCase):
    def test_adaptive_interval_curve(self):
        self.assertEqual(speed_tracker.compute_adaptive_interval_ms(0.1), 5000)
        self.assertEqual(speed_tracker.compute_adaptive_interval_ms(3.5), 1000)
        self.assertEqual(speed_tracker.compute_adaptive_interval_ms(0.2, band_changed=True), 1000)
        mid = speed_tracker.compute_adaptive_interval_ms(1.65)
        self.assertTrue(2800 <= mid <= 3200)

    def test_steady_holds_5s_and_fast_change_updates_in_1s(self):
        filt = speed_tracker.AdaptiveSpeedFilter(min_ms=1000, max_ms=5000)
        base = {"has_fix": True, "started": True, "avg_kmh": 80.0, "band": "green"}
        out0 = filt.apply(base, now_ms=10000, limit_kmh=80)
        self.assertEqual(out0["avg_kmh"], 80.0)

        # Tiny change (0.2 km/h) held back at +2s and +4s, commits at +5s.
        s_small = {"has_fix": True, "started": True, "avg_kmh": 80.2, "band": "green"}
        # Note: 80.2 crosses 80->yellow (band_changed), test below-limit tiny change:
        s_steady = {"has_fix": True, "started": True, "avg_kmh": 79.8, "band": "green"}
        self.assertEqual(filt.apply(s_steady, now_ms=12000, limit_kmh=80)["avg_kmh"], 80.0)
        self.assertEqual(filt.apply(s_steady, now_ms=14900, limit_kmh=80)["avg_kmh"], 80.0)
        self.assertEqual(filt.apply(s_steady, now_ms=15000, limit_kmh=80)["avg_kmh"], 79.8)

        # Large change (+4.0 km/h) commits after 1s.
        s_fast = {"has_fix": True, "started": True, "avg_kmh": 83.8, "band": "yellow"}
        self.assertEqual(filt.apply(s_fast, now_ms=15500, limit_kmh=80)["avg_kmh"], 79.8)
        out_fast = filt.apply(s_fast, now_ms=16000, limit_kmh=80)
        self.assertEqual(out_fast["avg_kmh"], 83.8)
        self.assertEqual(out_fast["band"], "yellow")


class TestAutoFlipOrientation(unittest.TestCase):
    def test_debounced_flip_ignores_single_bump(self):
        ctrl = orientation.AutoFlipController(initial_flipped=False, confirm_samples=2)
        # Single negative-X spike should not flip immediately.
        self.assertFalse(ctrl.update(-0.8))
        self.assertFalse(ctrl.flipped)
        # Returning to deadband resets debounce counter.
        self.assertFalse(ctrl.update(-0.1))
        self.assertFalse(ctrl.update(-0.8))
        self.assertFalse(ctrl.flipped)
        # Second consecutive confirmed sample flips to rotation 3.
        self.assertTrue(ctrl.update(-0.9))
        self.assertTrue(ctrl.flipped)

    def test_flip_back_and_startup_alignment(self):
        ctrl = orientation.AutoFlipController(initial_flipped=False, confirm_samples=2)
        self.assertTrue(ctrl.set_initial_from_accel(-0.95))
        self.assertTrue(ctrl.flipped)
        self.assertFalse(ctrl.update(0.9))
        self.assertTrue(ctrl.update(0.9))
        self.assertFalse(ctrl.flipped)

    def test_invert_axis_option(self):
        ctrl = orientation.AutoFlipController(
            initial_flipped=False, confirm_samples=1, invert=True
        )
        self.assertTrue(ctrl.update(0.8))
        self.assertTrue(ctrl.flipped)


class TestAlertController(unittest.TestCase):
    def test_beeps_only_on_entry_and_silent_on_descent(self):
        ctrl = alerts.AlertController(cooldown_ms=30000, max_beeps_per_band=3)
        limit = 80.0
        # Below limit: silent
        self.assertIsNone(ctrl.evaluate(75.0, limit, 75.0, now_ms=0))
        # Enter yellow: 1 chirp
        res_y = ctrl.evaluate(82.0, limit, 82.0, now_ms=1000)
        self.assertIsNotNone(res_y)
        self.assertEqual(len(res_y[1]), 1)
        # Stay in yellow: silent (entry-only)
        self.assertIsNone(ctrl.evaluate(83.0, limit, 83.0, now_ms=60000))
        # Escalate to orange: double beep (tone, pause, tone)
        res_o = ctrl.evaluate(87.0, limit, 87.0, now_ms=62000)
        self.assertIsNotNone(res_o)
        self.assertEqual(len(res_o[1]), 3)
        # Escalate to red: triple alternating tone (5 steps incl. pauses)
        res_r = ctrl.evaluate(95.0, limit, 95.0, now_ms=65000)
        self.assertIsNotNone(res_r)
        self.assertEqual(len(res_r[1]), 5)
        # Slowing down red -> orange -> yellow -> green: all silent
        self.assertIsNone(ctrl.evaluate(88.0, limit, 88.0, now_ms=100000))
        self.assertIsNone(ctrl.evaluate(82.0, limit, 82.0, now_ms=105000))
        self.assertIsNone(ctrl.evaluate(75.0, limit, 75.0, now_ms=110000))

    def test_hysteresis_cooldown_cap_and_trip_reset(self):
        self.assertEqual(alerts.REENTRY_COOLDOWN_MS, 60000)
        ctrl = alerts.AlertController(
            hysteresis_kmh=1.0, max_beeps_per_band=3
        )
        limit = 80.0
        # 1st entry into yellow at t=1s
        self.assertIsNotNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=1000))
        # Small dip to 79.5 (< 1.0 km/h below 80) does NOT re-arm even after 1 min cooldown
        self.assertIsNone(ctrl.evaluate(79.5, limit, 79.5, now_ms=70000))
        self.assertIsNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=71000))

        # Full drop to 78.5 re-arms, but re-entry within 1 min cooldown is suppressed
        self.assertIsNone(ctrl.evaluate(78.5, limit, 78.5, now_ms=20000))
        self.assertIsNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=40000))

        # Re-arm and re-enter after 1 min cooldown -> 2nd and 3rd beeps succeed
        self.assertIsNone(ctrl.evaluate(78.0, limit, 78.0, now_ms=65000))
        self.assertIsNotNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=66000))
        self.assertIsNone(ctrl.evaluate(78.0, limit, 78.0, now_ms=130000))
        self.assertIsNotNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=131000))

        # 4th entry into yellow in same trip is capped!
        self.assertIsNone(ctrl.evaluate(78.0, limit, 78.0, now_ms=200000))
        self.assertIsNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=201000))
        self.assertEqual(ctrl.get_beep_count("yellow"), 3)

        # Escalating to orange still fires because each band has its own budget
        self.assertIsNotNone(ctrl.evaluate(87.0, limit, 87.0, now_ms=202000))

        # Resetting the trip restores yellow budget and clears cooldown immediately
        ctrl.reset()
        self.assertEqual(ctrl.get_beep_count("yellow"), 0)
        self.assertIsNotNone(ctrl.evaluate(81.0, limit, 81.0, now_ms=203000))

    def test_speed_adaptive_loudness_and_mute(self):
        vol_city, dur_city = alerts.compute_audio_profile(55.0)
        vol_sub, dur_sub = alerts.compute_audio_profile(85.0)
        vol_hwy, dur_hwy = alerts.compute_audio_profile(120.0)
        self.assertLess(vol_city, vol_sub)
        self.assertLess(vol_sub, vol_hwy)
        self.assertEqual(vol_hwy, 255)
        self.assertLess(dur_city, dur_hwy)

        ctrl = alerts.AlertController(muted=True)
        self.assertIsNone(ctrl.evaluate(95.0, 80.0, 95.0, now_ms=1000))
        ctrl.set_muted(False)
        ctrl.reset()
        self.assertIsNotNone(ctrl.evaluate(95.0, 80.0, 95.0, now_ms=2000))


class TestPowerPolicy(unittest.TestCase):
    def test_stays_bright_during_ble_updates_and_dims_when_idle(self):
        pol = power.PowerPolicy(
            active_brightness=200,
            idle_brightness=55,
            idle_dim_s=60,
            auto_off_min=20,
            start_ms=0,
        )
        # Active right after start
        self.assertEqual(pol.target_brightness(10000), 200)
        # BLE update at 50s keeps brightness high past 60s
        pol.record_activity(50000)
        self.assertEqual(pol.target_brightness(100000), 200)
        # 60s after last BLE update (110s) -> dims to 55
        self.assertEqual(pol.target_brightness(110000), 55)
        # Next BLE update or button press restores full brightness immediately
        pol.record_activity(120000)
        self.assertEqual(pol.target_brightness(120000), 200)

    def test_auto_power_off_only_when_disconnected(self):
        self.assertEqual(power.DEFAULT_AUTO_OFF_MIN, 10)
        pol = power.PowerPolicy(start_ms=0)
        ten_min_ms = 10 * 60 * 1000
        # Never powers off while BLE is connected
        self.assertFalse(pol.should_auto_power_off(ten_min_ms + 5000, ble_connected=True))
        # Before 10 min disconnected -> still stays on
        self.assertFalse(pol.should_auto_power_off(ten_min_ms - 1000, ble_connected=False))
        # At 10 min disconnected -> triggers auto power-off
        self.assertTrue(pol.should_auto_power_off(ten_min_ms, ble_connected=False))

    def test_adaptive_loop_sleep(self):
        pol = power.PowerPolicy()
        self.assertEqual(pol.loop_sleep_ms(buzzer_active=True), 15)
        self.assertEqual(pol.loop_sleep_ms(buzzer_active=False), 50)


if __name__ == "__main__":
    unittest.main()
