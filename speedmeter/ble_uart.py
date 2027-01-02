"""BLE Nordic UART Service (NUS) peripheral for MicroPython on M5StickC Plus.

Advertises the standard Nordic UART Service (``6E400001-...``) so Android apps
such as Adafruit Bluefruit Connect (Controller -> Location), nRF Connect, or
custom BLE UART senders can connect and stream GPS data while Android Auto
(wired or wireless) remains active on the phone.
"""

import struct
from micropython import const
import bluetooth

_IRQ_CENTRAL_CONNECT = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)
_IRQ_GATTS_WRITE = const(3)
_IRQ_MTU_EXCHANGED = const(21)

_FLAG_READ = const(0x0002)
_FLAG_WRITE_NO_RESPONSE = const(0x0004)
_FLAG_WRITE = const(0x0008)
_FLAG_NOTIFY = const(0x0010)

_ADV_TYPE_FLAGS = const(0x01)
_ADV_TYPE_NAME = const(0x09)
_ADV_TYPE_UUID16_COMPLETE = const(0x03)
_ADV_TYPE_UUID32_COMPLETE = const(0x05)
_ADV_TYPE_UUID128_COMPLETE = const(0x07)

_NUS_SERVICE_UUID = bluetooth.UUID("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
_NUS_RX_UUID = bluetooth.UUID("6E400002-B5A3-F393-E0A9-E50E24DCCA9E")
_NUS_TX_UUID = bluetooth.UUID("6E400003-B5A3-F393-E0A9-E50E24DCCA9E")

_NUS_SERVICE = (
    _NUS_SERVICE_UUID,
    (
        (_NUS_TX_UUID, _FLAG_NOTIFY | _FLAG_READ),
        (_NUS_RX_UUID, _FLAG_WRITE | _FLAG_WRITE_NO_RESPONSE),
    ),
)

_MAX_RX_BUFFER = 1024
_ADV_INTERVAL_US = 300000  # 300 ms balances fast reconnect with low idle power


def build_adv_payload(name=None, services=None, include_flags=True):
    """Build a BLE GAP advertising or scan-response payload (max 31 bytes).

    Flags + local name go in ``adv_data`` and the 128-bit NUS service UUID goes
    in ``resp_data`` so neither exceeds the 31-byte BLE advertising packet limit.
    """
    payload = bytearray()

    def _append(adv_type, value):
        payload.extend(struct.pack("BB", len(value) + 1, adv_type))
        payload.extend(value)

    if include_flags:
        # General discoverable mode + BR/EDR not supported (BLE-only).
        _append(_ADV_TYPE_FLAGS, struct.pack("B", 0x06))

    if name:
        _append(_ADV_TYPE_NAME, name.encode("utf-8"))

    if services:
        for uuid in services:
            raw = bytes(uuid)
            if len(raw) == 2:
                _append(_ADV_TYPE_UUID16_COMPLETE, raw)
            elif len(raw) == 4:
                _append(_ADV_TYPE_UUID32_COMPLETE, raw)
            elif len(raw) == 16:
                _append(_ADV_TYPE_UUID128_COMPLETE, raw)

    return payload


class BleUartPeripheral:
    """Non-blocking BLE Nordic UART Service peripheral with reliable re-advertising."""

    def __init__(self, device_name="M5-Speedo"):
        self._name = device_name
        self._ble = bluetooth.BLE()
        self._ble.active(False)
        self._ble.active(True)
        self._configure_ble()
        self._ble.irq(self._on_irq)

        ((self._handle_tx, self._handle_rx),) = self._ble.gatts_register_services(
            (_NUS_SERVICE,)
        )
        # Match Android's 512-byte MTU negotiation so writes never truncate.
        self._ble.gatts_set_buffer(self._handle_rx, 512, True)

        self._connections = set()
        self._rx_buffer = bytearray()
        self._adv_needed = True

        self._adv_payload = build_adv_payload(name=self._name, include_flags=True)
        self._resp_payload = build_adv_payload(
            services=(_NUS_SERVICE_UUID,), include_flags=False
        )
        self.poll()

    def _configure_ble(self):
        """Set GAP device name and high MTU (512 bytes) for modern Android phones."""
        try:
            self._ble.config(gap_name=self._name)
        except (ValueError, OSError):
            pass
        try:
            self._ble.config(mtu=512)
        except (ValueError, OSError):
            pass

    def _on_irq(self, event, data):
        """Handle BLE stack events safely without heavy work inside IRQ context."""
        if event == _IRQ_CENTRAL_CONNECT:
            conn_handle, _, _ = data
            self._connections.add(conn_handle)
            self._adv_needed = False
            print("[BLE] Connected handle=", conn_handle)
        elif event == _IRQ_CENTRAL_DISCONNECT:
            conn_handle, _, _ = data
            self._connections.discard(conn_handle)
            if not self._connections:
                self._adv_needed = True
            print("[BLE] Disconnected handle=", conn_handle)
        elif event == _IRQ_GATTS_WRITE:
            conn_handle, value_handle = data
            if conn_handle in self._connections and value_handle == self._handle_rx:
                chunk = self._ble.gatts_read(self._handle_rx)
                if chunk:
                    if len(self._rx_buffer) + len(chunk) > _MAX_RX_BUFFER:
                        self._rx_buffer = self._rx_buffer[len(chunk) :]
                    self._rx_buffer.extend(chunk)
        elif event == _IRQ_MTU_EXCHANGED:
            conn_handle, mtu = data
            print("[BLE] MTU exchanged handle=", conn_handle, "mtu=", mtu)

    def poll(self):
        """Restart BLE advertising from the main loop whenever disconnected."""
        if self._adv_needed and not self._connections:
            try:
                self._ble.gap_advertise(
                    _ADV_INTERVAL_US,
                    adv_data=self._adv_payload,
                    resp_data=self._resp_payload,
                )
                self._adv_needed = False
                print("[BLE] Advertising as", self._name)
            except OSError as exc:
                print("[BLE] Advertise retry:", exc)

    def reset_connections(self):
        """Force-disconnect any stale BLE links and restart advertising."""
        for conn_handle in tuple(self._connections):
            try:
                self._ble.gap_disconnect(conn_handle)
            except OSError:
                pass
        self._connections.clear()
        self._rx_buffer = bytearray()
        self._adv_needed = True
        self.poll()

    def is_connected(self):
        """Return True when at least one BLE central (phone) is connected."""
        return len(self._connections) > 0

    def read_available(self):
        """Drain and return all buffered RX bytes received from the BLE central."""
        if not self._rx_buffer:
            return b""
        data = bytes(self._rx_buffer)
        self._rx_buffer = bytearray()
        return data

    def send(self, text):
        """Send an optional ASCII notification over the NUS TX characteristic."""
        if not self._connections or not text:
            return
        payload = text.encode("utf-8") if isinstance(text, str) else text
        for conn_handle in tuple(self._connections):
            try:
                self._ble.gatts_notify(conn_handle, self._handle_tx, payload)
            except OSError:
                pass

    def deinit(self):
        """Stop advertising and deactivate the BLE radio cleanly."""
        try:
            self._ble.gap_advertise(None)
            self._ble.active(False)
        except OSError:
            pass
