"""How positions, areas and colors are written in macro code (see the spec)."""
from __future__ import annotations


def position(x: int, y: int) -> str:
    return f"{int(x)}x{int(y)}"


def area(left: int, top: int, right: int, bottom: int) -> str:
    return f"{int(left)}x{int(top)}, {int(right)}x{int(bottom)}"


def color(r: int, g: int, b: int) -> str:
    return f"#{int(r):02X}{int(g):02X}{int(b):02X}"
