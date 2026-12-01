"""The kinds of values a macro works with."""
from __future__ import annotations

import math
from dataclasses import dataclass


class MacroError(Exception):
    """A problem in a macro, with the line it happened on (1 = first line)."""
    user_error = True  # shown to the user plainly, not logged as a bug

    def __init__(self, line: int, message: str):
        super().__init__(f"Line {line}: {message}" if line else message)
        self.line = line
        self.message = message


@dataclass(frozen=True)
class Position:
    """A screen position like 750x550 (also used for offsets like 50x-20)."""
    x: int
    y: int

    def __str__(self) -> str:
        return f"{self.x}x{self.y}"

    def __add__(self, other):
        if isinstance(other, Position):
            return Position(self.x + other.x, self.y + other.y)
        return NotImplemented

    def __sub__(self, other):
        if isinstance(other, Position):
            return Position(self.x - other.x, self.y - other.y)
        return NotImplemented


@dataclass(frozen=True)
class Spot(Position):
    """Where a search found something. It is a position (MoveMouse(Found) works), and it
    counts as true in `if Found:`. A search that finds nothing gives false instead."""
    score: float = 1.0

    def __str__(self) -> str:
        return f"{self.x}x{self.y}"


@dataclass(frozen=True)
class Color:
    r: int
    g: int
    b: int

    def __str__(self) -> str:
        return f"#{self.r:02X}{self.g:02X}{self.b:02X}"


@dataclass(frozen=True)
class Range:
    """What `between A and B` makes. `x = (between 1 and 5)` is true when 1 <= x <= 5."""
    low: float
    high: float

    def __contains__(self, value) -> bool:
        lo, hi = sorted((self.low, self.high))
        return lo <= value <= hi

    def __str__(self) -> str:
        return f"between {fmt(self.low)} and {fmt(self.high)}"


def fmt(value) -> str:
    """How a value is shown to the user (in Log and in error messages)."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return str(int(value))
        return f"{value:.6g}"
    return str(value)


def kind_of(value) -> str:
    """'a number', 'text', ... for error messages."""
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, Spot):
        return "a found spot"
    if isinstance(value, Position):
        return "a position"
    if isinstance(value, Color):
        return "a color"
    if isinstance(value, Range):
        return "a range"
    return "a value"


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
