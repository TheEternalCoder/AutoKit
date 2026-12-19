"""A short, quiet sound when a tool starts (it goes up) and when it stops (it goes down): for games in full
screen, where you cannot see AutoKit. Settings has the switch. Nothing is needed for it but Windows."""
from __future__ import annotations

import io
import logging
import math
import struct
import sys
import threading
import time
import wave

log = logging.getLogger(__name__)
RATE = 22050
LOUD = 0.13                                   # 1 = as loud as it gets
NOTES = {"start": (660, 990), "stop": (660, 440)}          # hertz
TIMES = (0.085, 0.175)                        # seconds. (A Bluetooth speaker may swallow the first note: the second one is enough)
GAP = 0.12                                    # not more often than this
_ready: dict = {}
_last = [0.0]


def sound(which: str) -> bytes:
    """The sound as a small .wav."""
    if which not in _ready:
        samples = []
        for hertz, seconds in zip(NOTES[which], TIMES):
            n = int(RATE * seconds)
            for i in range(n):
                swell = min(1.0, i / (RATE * 0.006)) * (1 - i / n) ** 1.4          # (soft at both ends: no click)
                samples.append(int(32767 * LOUD * swell * (math.sin(2 * math.pi * hertz * i / RATE) + 0.25 * math.sin(4 * math.pi * hertz * i / RATE)) / 1.25))
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        _ready[which] = out.getvalue()
    return _ready[which]


def play(which: str) -> bool:
    """On a thread of its own: it never holds anything up. A new sound ends the one before it."""
    now = time.monotonic()
    if which == "start" and now - _last[0] < GAP:          # (a tool that starts again and again; the stop is always heard)
        return False
    _last[0] = now
    data = sound(which)
    if sys.platform != "win32":
        return True

    def go():
        try:
            import winsound
            winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            log.debug("The sound could not be played", exc_info=True)
    threading.Thread(target=go, name="blip", daemon=True).start()
    return True
