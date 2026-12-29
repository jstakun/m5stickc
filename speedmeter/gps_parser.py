"""BLE UART stream parser supporting Bluefruit Connect, NMEA 0183, and text commands.

Supported input protocols over the Nordic UART Service (NUS) RX characteristic:
1. Adafruit Bluefruit Connect Controller ``!L`` binary location packet:
   ``b'!L' + <float32 lat> + <float32 lon> + <float32 alt> + <uint8 crc>`` (15 bytes)
2. Standard NMEA 0183 ASCII sentences:
   ``$GPRMC`` / ``$GNRMC``, ``$GPVTG`` / ``$GNVTG``, ``$GPGGA`` / ``$GNGGA``
3. Simple ASCII commands for bench testing or remote control:
   ``SPD:<kmh>``, ``POS:<lat>,<lon>``, ``LIMIT:<value>``, ``UNIT:KMH``,
   ``UNIT:MPH``, ``RESET``, ``FLIP``.

This module has no hardware dependencies so it can be unit-tested on a host PC.
"""

import struct

BLUEFRUIT_LOC_LEN = 15
KNOTS_TO_KMH = 1.852
MAX_BUFFER_BYTES = 512


def verify_bluefruit_crc(packet):
    """Verify the 1-byte inverted-sum CRC of a Bluefruit Connect packet."""
    if len(packet) < 3:
        return False
    checksum = 0
    for byte_val in packet[:-1]:
        checksum = (checksum + byte_val) & 0xFF
    expected = (~checksum) & 0xFF
    return packet[-1] == expected


def parse_bluefruit_location(packet):
    """Decode a 15-byte Bluefruit Connect ``!L`` binary location packet.

    Returns a normalized fix event dict or None if invalid.
    """
    if len(packet) != BLUEFRUIT_LOC_LEN:
        return None
    if packet[0] != 0x21 or packet[1] != 0x4C:  # '!L'
        return None
    if not verify_bluefruit_crc(packet):
        return None

    lat, lon, alt = struct.unpack("<fff", packet[2:14])
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return {
        "type": "fix",
        "lat": lat,
        "lon": lon,
        "alt": alt,
        "speed_kmh": None,
    }


def verify_nmea_checksum(sentence):
    """Validate optional ``*HH`` XOR checksum on an NMEA 0183 sentence.

    Sentences without a ``*`` delimiter are accepted to stay tolerant of
    minimal generators; sentences with ``*`` must match their hex checksum.
    """
    if not sentence.startswith("$"):
        return False
    star_idx = sentence.find("*")
    if star_idx == -1:
        return True
    if star_idx + 3 > len(sentence):
        return False

    body = sentence[1:star_idx]
    checksum_hex = sentence[star_idx + 1 : star_idx + 3]
    try:
        expected = int(checksum_hex, 16)
    except ValueError:
        return False

    computed = 0
    for ch in body:
        computed ^= ord(ch)
    return computed == expected


def parse_nmea_coord(raw_val, hemisphere):
    """Convert an NMEA ``ddmm.mmmm`` coordinate and hemisphere to decimal degrees."""
    if not raw_val or not hemisphere:
        return None
    dot_idx = raw_val.find(".")
    if dot_idx < 3:
        return None
    deg_digits = dot_idx - 2
    try:
        degrees = float(raw_val[:deg_digits])
        minutes = float(raw_val[deg_digits:])
    except ValueError:
        return None

    decimal = degrees + (minutes / 60.0)
    if hemisphere in ("S", "W"):
        decimal = -decimal
    elif hemisphere not in ("N", "E"):
        return None
    return decimal


def parse_rmc_fields(fields):
    """Parse ``$xxRMC`` fields into a fix event with coordinates and optional speed."""
    if len(fields) < 8 or fields[2] != "A":  # 'A' = active/valid fix
        return None

    lat = parse_nmea_coord(fields[3], fields[4])
    lon = parse_nmea_coord(fields[5], fields[6])
    if lat is None or lon is None:
        return None

    speed_kmh = None
    if fields[7]:
        try:
            speed_kmh = float(fields[7]) * KNOTS_TO_KMH
        except ValueError:
            speed_kmh = None

    return {
        "type": "fix",
        "lat": lat,
        "lon": lon,
        "alt": None,
        "speed_kmh": speed_kmh,
    }


def parse_vtg_fields(fields):
    """Parse ``$xxVTG`` fields into a speed-only event (km/h)."""
    speed_kmh = None
    if len(fields) >= 8 and fields[7]:
        try:
            speed_kmh = float(fields[7])
        except ValueError:
            speed_kmh = None
    elif len(fields) >= 6 and fields[5]:
        try:
            speed_kmh = float(fields[5]) * KNOTS_TO_KMH
        except ValueError:
            speed_kmh = None

    if speed_kmh is None or speed_kmh < 0.0:
        return None
    return {"type": "speed", "speed_kmh": speed_kmh}


def parse_gga_fields(fields):
    """Parse ``$xxGGA`` fields into a position fix event."""
    if len(fields) < 10:
        return None
    try:
        fix_quality = int(fields[6])
    except ValueError:
        return None
    if fix_quality <= 0:
        return None

    lat = parse_nmea_coord(fields[2], fields[3])
    lon = parse_nmea_coord(fields[4], fields[5])
    if lat is None or lon is None:
        return None

    alt = None
    if fields[9]:
        try:
            alt = float(fields[9])
        except ValueError:
            alt = None

    return {
        "type": "fix",
        "lat": lat,
        "lon": lon,
        "alt": alt,
        "speed_kmh": None,
    }


def parse_nmea_sentence(sentence):
    """Parse a single NMEA 0183 sentence into a normalized event dict or None."""
    clean = sentence.strip()
    if not verify_nmea_checksum(clean):
        return None

    star_idx = clean.find("*")
    body = clean[1:star_idx] if star_idx != -1 else clean[1:]
    fields = body.split(",")
    if not fields or len(fields[0]) < 3:
        return None

    sentence_type = fields[0][-3:].upper()
    if sentence_type == "RMC":
        return parse_rmc_fields(fields)
    if sentence_type == "VTG":
        return parse_vtg_fields(fields)
    if sentence_type == "GGA":
        return parse_gga_fields(fields)
    return None


def parse_text_command(line):
    """Parse simple ASCII BLE UART commands for testing or remote control.

    Recognized commands:
      - ``SPD:<kmh>`` -> speed-only update
      - ``POS:<lat>,<lon>`` -> position fix update
      - ``LIMIT:<value>`` -> set speed limit in current display unit
      - ``UNIT:KMH`` / ``UNIT:MPH`` -> switch display unit
      - ``RESET`` -> reset section average speed
      - ``FLIP`` -> flip screen orientation 180 degrees
    """
    text = line.strip()
    if not text:
        return None

    upper = text.upper()
    if upper == "RESET":
        return {"type": "cmd", "action": "reset"}
    if upper == "FLIP":
        return {"type": "cmd", "action": "flip"}

    if upper.startswith("UNIT:"):
        val = upper[5:].strip()
        if val in ("KMH", "KM", "KM/H"):
            return {"type": "cmd", "action": "unit", "value": "kmh"}
        if val in ("MPH", "MI", "MI/H"):
            return {"type": "cmd", "action": "unit", "value": "mph"}
        return None

    if upper.startswith("LIMIT:"):
        try:
            limit_val = float(text[6:].strip())
        except ValueError:
            return None
        if 10.0 <= limit_val <= 300.0:
            return {"type": "cmd", "action": "limit", "value": limit_val}
        return None

    if upper.startswith("SPD:"):
        try:
            speed_kmh = float(text[4:].strip())
        except ValueError:
            return None
        if 0.0 <= speed_kmh <= 450.0:
            return {"type": "speed", "speed_kmh": speed_kmh}
        return None

    if upper.startswith("POS:"):
        parts = text[4:].split(",")
        if len(parts) < 2:
            return None
        try:
            lat = float(parts[0].strip())
            lon = float(parts[1].strip())
        except ValueError:
            return None
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            return {"type": "fix", "lat": lat, "lon": lon, "alt": None, "speed_kmh": None}
        return None

    return None


class StreamParser:
    """Incremental byte-stream parser handling mixed binary and ASCII BLE chunks."""

    def __init__(self):
        self._buf = bytearray()

    def clear(self):
        """Discard any buffered partial bytes."""
        self._buf = bytearray()

    def feed(self, data):
        """Feed raw BLE bytes and return a list of parsed event dictionaries."""
        if not data:
            return []

        self._buf.extend(data)
        if len(self._buf) > MAX_BUFFER_BYTES:
            self._buf = self._buf[-MAX_BUFFER_BYTES:]

        events = []
        while self._buf:
            # 1. Check for Bluefruit Connect binary packet starting with '!'.
            if self._buf[0] == 0x21:  # '!'
                if len(self._buf) < 2:
                    break
                if self._buf[1] == 0x4C:  # '!L' location packet (15 bytes)
                    if len(self._buf) < BLUEFRUIT_LOC_LEN:
                        break
                    packet = bytes(self._buf[:BLUEFRUIT_LOC_LEN])
                    event = parse_bluefruit_location(packet)
                    if event is not None:
                        events.append(event)
                        self._buf = self._buf[BLUEFRUIT_LOC_LEN:]
                    else:
                        # Invalid CRC or header misalignment: advance by 1 byte.
                        self._buf = self._buf[1:]
                    continue
                # Other Bluefruit Controller packets (e.g. !A, !G, !Q) — skip '!'
                self._buf = self._buf[1:]
                continue

            # 2. Check for line-oriented ASCII (NMEA or plain-text command).
            nl_idx = self._find_newline()
            if nl_idx != -1:
                raw_line = bytes(self._buf[:nl_idx])
                self._buf = self._buf[nl_idx + 1 :]
                event = self._parse_ascii_frame(raw_line)
                if event is not None:
                    events.append(event)
                continue

            # 3. If a Bluefruit '!L' header appears deeper inside unframed garbage,
            #    discard leading bytes up to '!L'.
            bf_idx = self._buf.find(b"!L")
            if bf_idx > 0:
                self._buf = self._buf[bf_idx:]
                continue

            # 4. Support standalone BLE UART text commands sent without a newline
            #    (e.g. "spd:85" from Bluefruit Connect UART terminal).
            if self._buf[0] != 0x24:  # Not an NMEA '$' sentence
                event = self._parse_ascii_frame(bytes(self._buf))
                if event is not None:
                    events.append(event)
                    self._buf = bytearray()
                    continue

            # Wait for more bytes to finish the current line or packet.
            break

        return events

    def _find_newline(self):
        """Return index of first CR or LF byte in the buffer, or -1."""
        for idx, b in enumerate(self._buf):
            if b == 0x0A or b == 0x0D:
                return idx
        return -1

    def _parse_ascii_frame(self, raw_line):
        """Decode an ASCII line and route to either NMEA or text command parser."""
        try:
            text = raw_line.decode("ascii").strip()
        except UnicodeError:
            return None
        if not text:
            return None
        if text.startswith("$"):
            return parse_nmea_sentence(text)
        return parse_text_command(text)
