"""Number checking shared by every tool form. No windows in here, so it is easy to test."""
from __future__ import annotations

import math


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
