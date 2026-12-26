"""Number (and color) checking shared by every tool form. No windows in here, so it is easy to test."""
from __future__ import annotations

import math
import re

_HEX6 = re.compile(r"(?:#|0x)([0-9a-f]{6})(?![0-9a-z])", re.I)
_RGB = re.compile(r"(\d{1,3})\s*[,;\s]\s*(\d{1,3})\s*[,;\s]\s*(\d{1,3})(?!\d)")


def color_hex(text) -> str | None:
    """A color as "#RRGGBB", from what people copy or type (the same as parseColor in the page):
    #FF8800, ff8800, #f80, 0xFF8800, rgb(255, 136, 0), 255, 136, 0 ... None if it is not one."""
    t = str(text if text is not None else "").strip()
    if not t:
        return None
    m = _HEX6.search(t) or re.fullmatch(r"([0-9a-f]{6})", t, re.I)
    if m:
        return "#" + m.group(1).upper()
    m = _RGB.search(t)
    if m and all(int(n) <= 255 for n in m.groups()) and not re.search(r"\d\s*[,;\s]\s*$", t[:m.start()]):
        return "#" + "".join(f"{int(n):02X}" for n in m.groups())
    m = re.fullmatch(r"#?([0-9a-f])([0-9a-f])([0-9a-f])", t, re.I)
    if m:
        return "#" + "".join(c * 2 for c in m.groups()).upper()
    return None


def fmt(n) -> str:
    """5.0 -> '5', 0.5 -> '0.5'"""
    return str(int(n)) if float(n).is_integer() else str(n)


def is_partial_number(text: str) -> bool:
    """True if `text` could be a number that is still being typed."""
    if text == "":
        return True
    if text.count(".") > 1:
        return False
    return all(ch.isdigit() or ch == "." for ch in text)


def parse_number(text, lo, hi, name, integer: bool = False):
    """Read a number from text. Raises ValueError with a short, friendly message."""
    raw = str(text).strip().replace(",", ".")
    if not raw:
        raise ValueError(f"{name}: please write a number")
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name}: please write a number") from None
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"{name}: please write a number")
    if integer and abs(value - round(value)) > 1e-9:
        raise ValueError(f"{name}: must be a whole number")
    if not lo <= value <= hi:
        raise ValueError(f"{name}: must be between {fmt(lo)} and {fmt(hi)}")
    return int(round(value)) if integer else value


def clamp_text(text, lo, hi, integer: bool = False) -> str:
    """For when a field loses focus: empty or out of range snaps to the nearest limit."""
    raw = (text or "").strip().replace(",", ".")
    try:
        value = float(raw) if raw else lo
    except ValueError:
        value = lo
    if math.isnan(value):
        value = lo
    value = max(lo, min(hi, value))
    if integer:
        value = round(value)
    return fmt(value)


# -- interval calculator ("I want 10 clicks per second") ------------------------------
RATE_UNITS = {"second": 1000, "minute": 60_000, "hour": 3_600_000}
MAX_INTERVAL_MS = 86_400_000  # 24 hours


def interval_from_rate(rate: float, unit: str) -> int:
    """How many milliseconds between actions for `rate` actions per second/minute/hour."""
    if rate <= 0:
        raise ValueError("Type a number bigger than 0")
    ms = RATE_UNITS[unit] / rate
    if ms < 1:
        raise ValueError("Too fast: the shortest interval is 1 ms (1000 per second)")
    ms = max(1, round(ms))
    if ms > MAX_INTERVAL_MS:
        raise ValueError("Too slow: the longest interval is 24 hours")
    return ms


def split_ms(total: int) -> tuple:
    """Milliseconds -> (hours, minutes, seconds, milliseconds)."""
    total = max(0, int(total))
    seconds, ms = divmod(total, 1000)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return h, m, s, ms


def describe_ms(total: int) -> str:
    h, m, s, ms = split_ms(total)
    parts = [f"{v} {name}" for v, name in ((h, "h"), (m, "min"), (s, "s"), (ms, "ms")) if v]
    return " ".join(parts) or "0 ms"


def number_in(text: str):
    """The first number in a text: "Price: 1,299.50 coins" -> 1299.5, "12,50 EUR" -> 12.5. None if there is none."""
    m = re.search(r"-?\d[\d.,]*", str(text))
    if m is None:
        return None
    s = m.group(0).rstrip(".,")
    neg, digits = s.startswith("-"), s.lstrip("-")
    if "." in digits and "," in digits:              # 1,299.50 or 1.299,50: the last one is the decimal point
        point = "." if digits.rfind(".") > digits.rfind(",") else ","
        digits = digits.replace("," if point == "." else ".", "").replace(point, ".")
    elif "," in digits:
        parts = digits.split(",")
        digits = digits.replace(",", ".") if len(parts) == 2 and len(parts[1]) != 3 else digits.replace(",", "")
    elif digits.count(".") > 1:
        digits = digits.replace(".", "")              # 1.299.000
    try:
        value = float(digits)
    except ValueError:
        return None
    value = -value if neg else value
    return int(value) if value.is_integer() and abs(value) < 1e15 else value
