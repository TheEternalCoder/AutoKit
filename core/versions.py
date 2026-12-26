"""Which version is newer? "V2.10.0" is newer than "V2.9.3"."""
from __future__ import annotations

import re


def numbers(text) -> tuple | None:
    """"V2.1.0" -> (2, 1, 0), "v2" -> (2, 0, 0). None when it is not a version."""
    number = r"(\d{1,2})(?:\.(\d{1,4}))?(?:\.(\d{1,4}))?"
    text = str(text or "")
    m = re.search(r"(?<![A-Za-z])[vV]\.?\s?" + number + r"(?!\d)", text) or re.fullmatch(rf"\s*{number}\s*", text)
    return tuple(int(x or 0) for x in m.groups()) if m else None


def newer(text, mine: str) -> bool:
    a, b = numbers(text), numbers(mine)
    return a is not None and b is not None and a > b
