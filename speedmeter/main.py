"""Main entry point for the M5StickC Plus BLE Average Speedmeter (UIFlow2).

Hardware controls:
  - BtnA (front M5) short click : Reset section average speed & alert limits (or reset stuck BLE if no GPS fix yet)
  - BtnA (front M5) long hold   : Toggle unit of measure (km/h <-> mph)
  - BtnB (side) short click     : Cycle speed limit through common presets
  - BtnB (side) long hold       : Toggle audio alerts ON / OFF (mute)
  - BtnPWR (power) short click  : Restart device cleanly
  - BtnPWR (power) long hold    : Power off device cleanly
  - Screen flip                 : Automatic 180-degree rotation via built-in IMU

BLE connection:
  - Advertises Nordic UART Service (NUS) as ``M5-Speedo`` (configurable in
    ``config.json``). Works simultaneously with Wired and Wireless Android Auto.
  - Accepts Adafruit Bluefruit Connect ``!L`` location packets, standard NMEA
    0183 sentences (``$GPRMC``/``$GNRMC``, ``$GPVTG``, ``$GPGGA``), and simple
    text commands (``SPD:``, ``POS:``, ``LIMIT:``, ``UNIT:``, ``RESET``, ``FLIP``).
"""

import gc
import machine
import sys
import time

import M5

import alerts
import ble_uart
import config
import display
import gps_parser
import orientation
import power
import speed_tracker

RENDER_INTERVAL_MS = 500
BATTERY_INTERVAL_MS = 15000
IMU_INTERVAL_MS = 500
GC_INTERVAL_MS = 30000


def read_battery_percent():
    """Return battery percentage (0..100) from M5Unified Power, or -1 if unavailable."""
    try:
        return int(M5.Power.getBatteryLevel())
    except Exception:
        return -1


def read_accel_x():
    """Return accelerometer X-axis reading in g, or None if IMU is unavailable."""
    try:
        ax, _, _ = M5.Imu.getAccel()
        return float(ax)
    except Exception:
        return None


def init_app():
    """Initialize M5StickC Plus hardware, low-power clocks, BLE, parser, IMU, and tracker."""
    M5.begin()
    power.configure_low_power_hardware()
    try:
        M5.BtnA.setHoldThresh(600)
        M5.BtnB.setHoldThresh(600)
        M5.BtnPWR.setHoldThresh(1200)
    except AttributeError:
        pass
    cfg = config.load_config()
    auto_flip = orientation.AutoFlipController(
        initial_flipped=cfg["flipped"],
        invert=cfg["invert_auto_flip"],
    )
    if cfg["auto_flip"]:
        cfg["flipped"] = auto_flip.set_initial_from_accel(read_accel_x())

    screen = display.SpeedDisplay(
        M5.Display,
        flipped=cfg["flipped"],
        brightness=cfg["brightness"],
    )
    ble = ble_uart.BleUartPeripheral(device_name=cfg["ble_name"])
    parser = gps_parser.StreamParser()
    tracker = speed_tracker.SectionSpeedTracker(min_move_m=cfg["min_move_m"])
    speed_filter = speed_tracker.AdaptiveSpeedFilter()
    alerter = alerts.AlertController(muted=not cfg["sound"])
    buzzer = alerts.BuzzerPlayer(speaker=getattr(M5, "Speaker", None))
    power_policy = power.PowerPolicy(
        active_brightness=cfg["brightness"],
        idle_brightness=cfg["idle_brightness"],
        idle_dim_s=cfg["idle_dim_s"],
        auto_off_min=cfg["auto_off_min"],
        start_ms=time.ticks_ms(),
    )
    return (
        cfg,
        screen,
        ble,
        parser,
        tracker,
        auto_flip,
        speed_filter,
        alerter,
        buzzer,
        power_policy,
    )


def apply_command_event(
    event, cfg, tracker, screen, ble, auto_flip, speed_filter, alerter, buzzer, now_ms
):
    """Execute a remote BLE text control command (reset, flip, unit, limit)."""
    action = event.get("action")
    if action == "reset":
        tracker.reset()
        speed_filter.reset()
        alerter.reset()
        buzzer.stop()
        screen.show_toast("TRIP RESET", now_ms)
        ble.send("OK:RESET\n")
    elif action == "flip":
        cfg["flipped"] = not cfg["flipped"]
        auto_flip.force_flip(cfg["flipped"])
        config.save_config(cfg)
        screen.apply_rotation(cfg["flipped"])
        screen.show_toast("FLIPPED", now_ms)
        ble.send("OK:FLIP\n")
    elif action == "unit":
        cfg["unit"] = event["value"]
        config.save_config(cfg)
        screen.show_toast("UNIT: {}".format(config.unit_label(cfg["unit"])), now_ms)
        ble.send("OK:UNIT:{}\n".format(cfg["unit"]))
    elif action == "limit":
        cfg["speed_limit_kmh"] = int(
            round(config.display_to_kmh(event["value"], cfg["unit"]))
        )
        config.save_config(cfg)
        alerter.reset()
        buzzer.stop()
        lim_val = config.format_limit_value(cfg["speed_limit_kmh"], cfg["unit"])
        u_lbl = config.unit_label(cfg["unit"])
        screen.show_toast("LIM: {} {}".format(lim_val, u_lbl), now_ms)
        ble.send("OK:LIMIT:{}\n".format(cfg["speed_limit_kmh"]))


def process_ble_stream(
    ble, parser, tracker, cfg, screen, auto_flip, speed_filter, alerter, buzzer, now_ms
):
    """Read incoming BLE UART bytes, parse events, and update tracker state.

    Returns True if any GPS or command event was processed.
    """
    raw = ble.read_available()
    if not raw:
        return False

    changed = False
    for event in parser.feed(raw):
        event_type = event.get("type")
        if event_type == "fix":
            tracker.update_position(
                event["lat"],
                event["lon"],
                now_ms,
                reported_speed_kmh=event.get("speed_kmh"),
            )
            changed = True
        elif event_type == "speed":
            tracker.update_speed_only(event["speed_kmh"], now_ms)
            changed = True
        elif event_type == "cmd":
            apply_command_event(
                event, cfg, tracker, screen, ble, auto_flip, speed_filter, alerter, buzzer, now_ms
            )
            changed = True
    return changed


def toggle_display_unit(cfg, screen, ble, now_ms):
    """Toggle between km/h and mph, persist config, and show toast feedback."""
    cfg["unit"] = config.toggle_unit(cfg["unit"])
    config.save_config(cfg)
    screen.show_toast("UNIT: {}".format(config.unit_label(cfg["unit"])), now_ms)
    ble.send("UNIT:{}\n".format(cfg["unit"]))


def toggle_sound_alerts(cfg, screen, alerter, buzzer, now_ms):
    """Toggle audio warning beeps ON/OFF, persist config, and show toast feedback."""
    cfg["sound"] = not cfg["sound"]
    config.save_config(cfg)
    alerter.set_muted(not cfg["sound"])
    if not cfg["sound"]:
        buzzer.stop()
        screen.show_toast("MUTED", now_ms)
    else:
        screen.show_toast("SOUND ON", now_ms)


def handle_button_a(cfg, tracker, screen, ble, speed_filter, alerter, buzzer, now_ms):
    """Handle BtnA (front M5): click resets trip & alerts (or stuck BLE); hold toggles unit."""
    if M5.BtnA.wasHold():
        toggle_display_unit(cfg, screen, ble, now_ms)
        return True

    if M5.BtnA.wasClicked():
        if ble.is_connected() and not tracker.has_gps_lock:
            ble.reset_connections()
            screen.show_toast("BLE RESET", now_ms)
        else:
            tracker.reset()
            speed_filter.reset()
            alerter.reset()
            buzzer.stop()
            screen.show_toast("TRIP RESET", now_ms)
            ble.send("RESET\n")
        return True

    return False


def handle_button_pwr(cfg, screen, ble, buzzer, now_ms):
    """Handle BtnPWR (left power button): click restarts; hold powers off."""
    if M5.BtnPWR.wasHold():
        screen.show_toast("POWER OFF", now_ms, duration_ms=1000)
        snapshot = {"band": speed_tracker.BAND_IDLE, "avg_kmh": None, "has_fix": False, "stale": False, "distance_m": 0.0, "elapsed_s": 0.0, "current_kmh": None}
        screen.render(snapshot, cfg, False, -1, now_ms)
        buzzer.stop()
        ble.deinit()
        time.sleep_ms(500)
        M5.Power.powerOff()
        return True

    if M5.BtnPWR.wasClicked():
        screen.show_toast("RESTART...", now_ms, duration_ms=1000)
        snapshot = {"band": speed_tracker.BAND_IDLE, "avg_kmh": None, "has_fix": False, "stale": False, "distance_m": 0.0, "elapsed_s": 0.0, "current_kmh": None}
        screen.render(snapshot, cfg, False, -1, now_ms)
        buzzer.stop()
        ble.deinit()
        time.sleep_ms(300)
        machine.reset()
        return True

    return False


def handle_button_b(cfg, screen, ble, alerter, buzzer, now_ms):
    """Handle BtnB (side): short click cycles speed limit; long hold toggles mute."""
    if M5.BtnB.wasHold():
        toggle_sound_alerts(cfg, screen, alerter, buzzer, now_ms)
        return True

    if M5.BtnB.wasClicked():
        cfg["speed_limit_kmh"] = config.next_speed_limit_kmh(
            cfg["speed_limit_kmh"], cfg["unit"]
        )
        config.save_config(cfg)
        alerter.reset()
        buzzer.stop()
        lim_val = config.format_limit_value(cfg["speed_limit_kmh"], cfg["unit"])
        u_lbl = config.unit_label(cfg["unit"])
        screen.show_toast("LIM: {} {}".format(lim_val, u_lbl), now_ms)
        ble.send("LIMIT:{}\n".format(cfg["speed_limit_kmh"]))
        return True

    return False


def check_auto_flip(cfg, screen, auto_flip):
    """Automatically flip landscape orientation when the physical device is flipped."""
    if not cfg.get("auto_flip", True):
        return False
    if auto_flip.update(read_accel_x()):
        cfg["flipped"] = auto_flip.flipped
        screen.apply_rotation(cfg["flipped"])
        return True
    return False


def power_off_device(cfg, screen, ble, buzzer, message, now_ms):
    """Display shutdown toast, silence peripherals, and power off cleanly."""
    screen.set_brightness(cfg["brightness"])
    screen.show_toast(message, now_ms, duration_ms=1000)
    snapshot = {
        "band": speed_tracker.BAND_IDLE,
        "avg_kmh": None,
        "has_fix": False,
        "stale": False,
        "distance_m": 0.0,
        "elapsed_s": 0.0,
        "current_kmh": None,
    }
    screen.render(snapshot, cfg, False, -1, now_ms)
    buzzer.stop()
    ble.deinit()
    time.sleep_ms(500)
    M5.Power.powerOff()


def run():
    """Run the main speedmeter event loop until interrupted."""
    (
        cfg,
        screen,
        ble,
        parser,
        tracker,
        auto_flip,
        speed_filter,
        alerter,
        buzzer,
        power_policy,
    ) = init_app()
    battery_pct = read_battery_percent()
    prev_connected = False
    current_brightness = cfg["brightness"]

    now_ms = time.ticks_ms()
    last_render_ms = now_ms - RENDER_INTERVAL_MS
    last_battery_ms = now_ms
    last_imu_ms = now_ms
    last_gc_ms = now_ms

    try:
        while True:
            M5.update()
            ble.poll()
            now_ms = time.ticks_ms()
            buzzer.poll(now_ms)

            connected = ble.is_connected()
            force_render = connected != prev_connected
            force_speed_update = False
            if connected and not prev_connected:
                power_policy.record_activity(now_ms)
            if not connected and prev_connected:
                parser.clear()
            prev_connected = connected

            try:
                if process_ble_stream(
                    ble, parser, tracker, cfg, screen, auto_flip, speed_filter, alerter, buzzer, now_ms
                ):
                    power_policy.record_activity(now_ms)
                    force_render = True
            except Exception as exc:
                sys.print_exception(exc)
                parser.clear()
            if handle_button_a(
                cfg, tracker, screen, ble, speed_filter, alerter, buzzer, now_ms
            ):
                power_policy.record_activity(now_ms)
                force_render = True
                force_speed_update = True
            if handle_button_b(cfg, screen, ble, alerter, buzzer, now_ms):
                power_policy.record_activity(now_ms)
                force_render = True
                force_speed_update = True
            if handle_button_pwr(cfg, screen, ble, buzzer, now_ms):
                power_policy.record_activity(now_ms)
                force_render = True

            # Keep brightness high while BLE updates arrive; dim only after idle.
            desired_brightness = power_policy.target_brightness(now_ms)
            if desired_brightness != current_brightness:
                screen.set_brightness(desired_brightness)
                current_brightness = desired_brightness

            if power_policy.should_auto_power_off(now_ms, connected):
                power_off_device(cfg, screen, ble, buzzer, "AUTO OFF", now_ms)
                return

            if time.ticks_diff(now_ms, last_imu_ms) >= IMU_INTERVAL_MS:
                last_imu_ms = now_ms
                if check_auto_flip(cfg, screen, auto_flip):
                    force_render = True

            if time.ticks_diff(now_ms, last_battery_ms) >= BATTERY_INTERVAL_MS:
                last_battery_ms = now_ms
                battery_pct = read_battery_percent()

            if force_render or time.ticks_diff(now_ms, last_render_ms) >= RENDER_INTERVAL_MS:
                last_render_ms = now_ms
                raw_snapshot = tracker.get_snapshot(now_ms, cfg["speed_limit_kmh"])
                snapshot = speed_filter.apply(
                    raw_snapshot, now_ms, cfg["speed_limit_kmh"], force=force_speed_update
                )
                alert = alerter.evaluate(
                    snapshot["avg_kmh"],
                    cfg["speed_limit_kmh"],
                    snapshot["current_kmh"],
                    now_ms,
                )
                if alert is not None:
                    volume, steps = alert
                    buzzer.play(volume, steps, now_ms)
                screen.render(snapshot, cfg, connected, battery_pct, now_ms)

            if time.ticks_diff(now_ms, last_gc_ms) >= GC_INTERVAL_MS:
                last_gc_ms = now_ms
                gc.collect()

            time.sleep_ms(power_policy.loop_sleep_ms(buzzer.is_active()))
    finally:
        buzzer.stop()
        ble.deinit()


if __name__ == "__main__":
    run()
