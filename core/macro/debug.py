"""Help while a macro runs: Pause / Continue / Next line, the live Variables list, and the
test mode (the macro runs, but nothing is really clicked or typed: every action is written
in the Log instead).

All of it costs almost nothing when it is not used: each line of the macro only looks at
one attribute (Debugger.active) before it runs.
"""
from __future__ import annotations

import threading

from .values import Color, fmt, kind_of

MAX_VARS = 200       # the Variables list shows at most this many
MAX_TEXT = 80        # and cuts long values


class Debugger:
    """Shared by the controller (the UI side) and the running macro (the worker side)."""

    def __init__(self):
        self.cv = threading.Condition()
        self.active = False     # a pause was asked for: the code stops at its next line
        self.paused = False     # the main code is stopped right now
        self.steps = 0          # "Next line" presses
        self.line = 0           # where the main code is stopped
        self.rt = None          # the main runtime of the current run
        self.on_pause = None    # callback(line), called on the macro's thread
        self.on_resume = None   # callback(), called on the macro's thread

    # -- the UI side --------------------------------------------------------------------
    def pause(self) -> None:
        with self.cv:
            self.active = True
            self.cv.notify_all()

    def resume(self) -> None:
        with self.cv:
            self.active = False
            self.cv.notify_all()

    def step(self) -> bool:
        """Run one more line, then stop again. False if the macro is not paused."""
        with self.cv:
            if not self.active:
                return False
            self.steps += 1
            self.cv.notify_all()
            return True

    def reset(self) -> None:
        with self.cv:
            self.active = self.paused = False
            self.line = 0
            self.cv.notify_all()

    # -- the macro side -------------------------------------------------------------------
    def hold(self, rt) -> str:
        """Called before a line (or inside a Wait) when a pause was asked for. Waits until
        Continue, Next line or Stop. Returns "step" after Next line, else "go"."""
        main = rt.main is rt
        with self.cv:
            if not self.active:
                return "go"
            ticket = self.steps
            if main:
                self.paused, self.line = True, rt.line
        if main and self.on_pause is not None:
            self.on_pause(rt.line)
        stop = rt.stop
        with self.cv:
            while self.active and self.steps == ticket and not stop.is_set():
                self.cv.wait(0.1)
            if main:
                self.paused = False
            still = self.active
        if main and not still and self.on_resume is not None:
            self.on_resume()
        if stop.is_set():
            from .runtime import StopMacro
            raise StopMacro
        return "step" if still else "go"

    # -- the Variables list ------------------------------------------------------------------
    def snapshot(self) -> list:
        """[{name, kind, value}] of the running macro, sorted by name (empty if none)."""
        rt = self.rt
        if rt is None:
            return []
        for _ in range(5):      # the macro may change the dict while it is read: try again
            try:
                frame = rt.frame             # inside a function: its own values hide the others
                items = list((dict(rt.vars, **frame) if frame else rt.vars).items())
                break
            except RuntimeError:
                continue
        else:
            return []
        names = rt.names
        out = []
        for key, value in items[:MAX_VARS]:
            text = fmt(value)
            if isinstance(value, str):
                text = '"' + text + '"'
            if len(text) > MAX_TEXT:
                text = text[:MAX_TEXT - 1] + "…"
            kind = kind_of(value)
            for word in ("a ", "an "):
                if kind.startswith(word):
                    kind = kind[len(word):]
            out.append({"name": names.get(key, key), "kind": kind, "value": text,
                        "swatch": f"#{value.r:02X}{value.g:02X}{value.b:02X}" if isinstance(value, Color) else ""})
        out.sort(key=lambda v: v["name"].lower())
        return out


# ====================================================================== test mode
def _nice(combo) -> str:
    """ctrl+c -> Ctrl+C"""
    return "+".join(p.upper() if len(p) == 1 else p[:1].upper() + p[1:] for p in str(combo).split("+"))


class TestInputs:
    """Looks like the real inputs, but only writes what it would do in the Log.
    The pointer is a pretend one: it starts where the real one is, and moves only on paper."""
    is_test = True

    def __init__(self, real, log):
        try:
            self.pos = tuple(real.position())
        except Exception:
            self.pos = (0, 0)
        self._log = log
        self._moved = None          # a move not written yet (a glide is many small moves)
        self.actions = 0
        self.skipped = 0

    def _write(self, text: str) -> None:
        self.flush()
        self.actions += 1
        self._log("🧪 " + text)

    def flush(self) -> None:
        """Write the last move (called before other actions and before waits)."""
        if self._moved is not None:
            x, y = self._moved
            self._moved = None
            self.actions += 1
            self._log(f"🧪 Move the mouse to {x}x{y}")

    def _wait(self, stop, seconds: float) -> None:
        if seconds > 0 and stop is not None:
            from .. import clock
            clock.wait_or_stop(stop, seconds)

    # -- mouse
    def position(self) -> tuple:
        return self.pos

    def move_to(self, x, y) -> None:
        self.pos = (int(x), int(y))
        self._moved = self.pos

    def move_by(self, dx, dy, raw: bool = False) -> None:
        self.move_to(self.pos[0] + dx, self.pos[1] + dy)

    def click(self, button: str, hold_s: float = 0.0, stop=None) -> bool:
        held = f" (held {hold_s * 1000:.0f} ms)" if hold_s >= 0.1 else ""
        self._write(f"{button.capitalize()} click at {self.pos[0]}x{self.pos[1]}{held}")
        self._wait(stop, hold_s)
        return True

    def button_down(self, button: str) -> bool:
        self._write(f"Hold the {button} button down at {self.pos[0]}x{self.pos[1]}")
        return True

    def button_up(self, button: str) -> None:
        self._write(f"Let go of the {button} button at {self.pos[0]}x{self.pos[1]}")

    def scroll(self, amount: int) -> None:
        self._write(f"Scroll {'up' if amount > 0 else 'down'} {abs(amount)}")

    # -- keyboard
    def key_down(self, combo: str) -> None:
        self._write(f"Hold the key {_nice(combo)} down")

    def key_up(self, combo: str) -> None:
        self._write(f"Let go of the key {_nice(combo)}")

    def press_combo(self, combo: str, hold_s: float = 0.03, stop=None) -> None:
        self._write(f"Press {_nice(combo)}")
        self._wait(stop, hold_s)

    def type_text(self, text: str, delay_s: float = None, stop=None) -> None:
        shown = text if len(text) <= 60 else text[:59] + "…"
        self._write(f'Type "{shown}"')
        self._wait(stop, (0.012 if delay_s is None else delay_s) * max(0, len(text) - 1))

    def release_all(self) -> None:
        self.flush()


class TestDesk:
    """Windows and the clipboard in test mode: reading is real, changing is only written down."""

    def __init__(self, real, log, inputs=None):
        self.real, self._log = real, log
        self.inputs = inputs        # the TestInputs (they count the actions)
        self.clip = None

    def _write(self, text: str) -> None:
        if self.inputs is not None:
            self.inputs.flush()
            self.inputs.actions += 1
        self._log("🧪 " + text)

    def active_title(self) -> str:
        return self.real.active_title()

    def find(self, text: str):
        return self.real.find(text)

    def exists(self, text: str) -> bool:
        return self.real.exists(text)

    def focus(self, text: str) -> bool:
        found = self.real.exists(text)
        self._write(f'Bring the window "{text}" to the front' + ("" if found else " (no such window now)"))
        return found

    def set_clipboard(self, text: str) -> None:
        self.clip = str(text)
        shown = self.clip if len(self.clip) <= 60 else self.clip[:59] + "…"
        self._write(f'Copy "{shown}" to the clipboard')

    def get_clipboard(self) -> str:
        return self.clip if self.clip is not None else self.real.get_clipboard()

