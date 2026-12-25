"""Known AirPods, keyed by the Bluetooth product ID (vendor 0x004C)."""
import re
from dataclasses import dataclass

APPLE = 0x004C


@dataclass(frozen=True)
class Model:
    key: str
    name: str
    art: str                      # prefix of the pictures in assets/apple
    anc: bool = False
    adaptive: bool = False        # Adaptive mode, Conversation Awareness, Personalised Volume
    swipe: bool = False           # volume swipe on the stem
    case_sound: bool = False
    press: bool = False           # force sensor / stem press
    headset: bool = False


_AP1 = Model("1", "AirPods (1. Generation)", "1")
_AP2 = Model("2", "AirPods (2. Generation)", "2")
_AP3 = Model("3", "AirPods (3. Generation)", "3", press=True)
_AP4 = Model("4", "AirPods 4", "4", press=True)
_AP4A = Model("4anc", "AirPods 4 (ANC)", "4", anc=True, adaptive=True, press=True, case_sound=True)
_AP5 = Model("5", "AirPods 5", "5", anc=True, adaptive=True, press=True, case_sound=True)
_PRO1 = Model("pro1", "AirPods Pro (1. Generation)", "pro1", anc=True, press=True)
_PRO2 = Model("pro2", "AirPods Pro 2", "pro2", anc=True, adaptive=True, swipe=True, press=True, case_sound=True)
_PRO2C = Model("pro2c", "AirPods Pro 2 (USB‑C)", "pro2", anc=True, adaptive=True, swipe=True, press=True, case_sound=True)
_PRO3 = Model("pro3", "AirPods Pro 3", "pro3", anc=True, adaptive=True, swipe=True, press=True, case_sound=True)
_MAX = Model("max", "AirPods Max", "max", anc=True, headset=True)
_MAXC = Model("maxc", "AirPods Max (USB‑C)", "max2", anc=True, headset=True)
_MAX2 = Model("max2", "AirPods Max 2", "max2", anc=True, adaptive=True, headset=True)
UNKNOWN = Model("unknown", "AirPods", "5", anc=True, adaptive=True, press=True)

BY_PRODUCT = {
    0x2002: _AP1, 0x200F: _AP2, 0x2013: _AP3, 0x2019: _AP4, 0x201B: _AP4A,
    0x2030: _AP5, 0x2036: _AP5, 0x200E: _PRO1, 0x2014: _PRO2, 0x2024: _PRO2C,
    0x2027: _PRO3, 0x200A: _MAX, 0x201F: _MAXC, 0x202D: _MAX2,
}
BY_KEY = {m.key: m for m in BY_PRODUCT.values()}

# Apple accessory protocol service, present on every AirPods generation.
AAP_UUID = "74ec2172-0bad-4d01-8f77-997b2be0722a"


def product_id(modalias):
    m = re.fullmatch(r"bluetooth:v([0-9A-Fa-f]{4})p([0-9A-Fa-f]{4})d[0-9A-Fa-f]{4}", modalias or "")
    return int(m[2], 16) if m and int(m[1], 16) == APPLE else None


def identify(modalias, uuids=(), name=""):
    """Return the Model, or None when the device is not a pair of AirPods."""
    pid = product_id(modalias)
    if pid in BY_PRODUCT:
        return BY_PRODUCT[pid]
    apple = pid is not None or not modalias
    if apple and AAP_UUID in uuids and "airpods" in name.lower():
        return UNKNOWN
    return None
