"""Apple Accessory Protocol: building and parsing packets. No I/O in here."""
from dataclasses import dataclass

PSM = 0x1001
HEADER = bytes.fromhex("04000400")
HANDSHAKE = bytes.fromhex("00000400010002000000000000000000")
FEATURES = HEADER + bytes.fromhex("4d00d700000000000000")
NOTIFY = HEADER + bytes.fromhex("0f00ffffffff")

HEAD_START = HEADER + bytes.fromhex("1700000010001000 08a102420b080e10021a0501409c0000")
HEAD_STOP = HEADER + bytes.fromhex("1700000010001100 087e1002420b084e10021a050100000000")

# control command identifiers
MIC, MODE, CYCLE, ONE_BUD = 0x01, 0x0D, 0x1A, 0x1B
CLICK_SPEED, HOLD_TIME, TONE_VOLUME = 0x17, 0x18, 0x1F
VOLUME_SWIPE, PERSONAL_VOLUME, CONVERSATION = 0x25, 0x26, 0x28
ADAPTIVE_LEVEL, CASE_SOUND, ALLOW_OFF, SLEEP = 0x2E, 0x31, 0x34, 0x35

OFF, ANC, TRANSPARENCY, ADAPTIVE = 1, 2, 3, 4
MODES = {"off": OFF, "anc": ANC, "transparency": TRANSPARENCY, "adaptive": ADAPTIVE}
MODE_BIT = {OFF: 1, ANC: 2, TRANSPARENCY: 4, ADAPTIVE: 8}

IN_EAR, OUT, IN_CASE = 0, 1, 2
COMPONENT = {0x01: "headset", 0x02: "right", 0x04: "left", 0x08: "case"}


@dataclass(frozen=True)
class Cell:
    level: int
    charging: bool = False
    stale: bool = False       # last known value, the part is out of reach right now
    rough: bool = False       # from a Bluetooth LE advert, 10 % steps


def control(ident, *values):
    data = bytes(values[:4])
    return HEADER + bytes((0x09, 0x00, ident)) + data + bytes(4 - len(data))


def rename(name):
    raw = name.encode()
    if not 1 <= len(raw) <= 32:
        raise ValueError("Der Name muss 1 bis 32 Byte lang sein")
    return HEADER + bytes((0x1A, 0x00, 0x01, len(raw), 0x00)) + raw


def parse(packet):
    """Return (kind, value) or None for packets we do not use."""
    if len(packet) < 6 or packet[:4] != HEADER:
        return None
    op, body = packet[4], packet[6:]
    if op == 0x04 and body:
        cells = []
        for i in range(body[0]):
            part = body[1 + 5 * i:6 + 5 * i]
            if len(part) < 4:
                break
            name = COMPONENT.get(part[0])
            if name:
                here = part[3] != 4 and part[2] <= 100
                cells.append((name, Cell(part[2], part[3] == 1) if here else None))
        return ("battery", cells) if cells else None
    if op == 0x06 and len(body) >= 2:
        return "ear", (body[0], body[1])
    if op == 0x09 and len(body) >= 2:
        return "control", (body[0], bytes(body[1:5]))
    if op == 0x17 and len(packet) >= 55:
        a, b, c = (int.from_bytes(packet[i:i + 2], "little", signed=True) for i in (43, 45, 47))
        side, up = (int.from_bytes(packet[i:i + 2], "little", signed=True) for i in (51, 53))
        return "head", (a, b, c, side, up)
    if op == 0x4B and len(body) >= 4:
        return "speech", body[3]
    if op == 0x1D and len(body) > 5:
        text = [p.decode("utf-8", "replace") for p in body[5:].split(b"\0")]
        keys = ("name", "model", "maker", "serial", "firmware", "_", "hardware", "_", "serial_left", "serial_right")
        return "info", {k: v for k, v in zip(keys, text) if k != "_" and v and v.isprintable()}
    return None


def parse_advert(data):
    """Decode the proximity message AirPods broadcast. Returns (product, cells) or None."""
    if len(data) < 9 or data[0] != 0x07 or data[2] == 0x00:
        return None
    product = data[4] << 8 | data[3]
    left_first = bool(data[5] & 0x20)
    lo, hi, flags = data[6] & 15, data[6] >> 4, data[7] >> 4
    left, right = (lo, hi) if left_first else (hi, lo)
    lc, rc = (flags & 1, flags & 2) if left_first else (flags & 2, flags & 1)
    cells = {}
    for name, value, charging in (("left", left, lc), ("right", right, rc), ("case", data[7] & 15, flags & 4)):
        if value <= 10:
            cells[name] = Cell(value * 10, bool(charging), rough=True)
    return product, cells
