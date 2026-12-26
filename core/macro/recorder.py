"""Macro recording: what the mouse and keyboard really did -> clean macro code.

Recording only collects raw events (the hooks must stay fast: a hook that takes too long
makes the whole computer's input lag). Turning them into code happens afterwards, in
`generate`, which is a plain function (no Windows, no threads), so it is easy to test:

  * mouse movement becomes a few MoveMouse(position, speed) lines (the path is
    simplified, the speed is the speed you moved at)
  * a button down + up becomes LeftClick(); two quick clicks become LeftClick(2, ...);
    moving while holding becomes MouseDown / MoveMouse / MouseUp (or Drag)
  * wheel turns become Scroll(n)
  * typed letters become Type("hello"), shortcuts become Hotkey("Ctrl+C"), single keys
    Press("Enter"), and a key held while other things happen KeyDown / KeyUp
  * the pauses in between become Wait(ms)

Events (all times from time.perf_counter, in seconds):
  ("move", t, x, y)  ("down", t, button, x, y)  ("up", t, button, x, y)
  ("scroll", t, amount, x, y)  ("kdown", t, name)  ("kup", t, name)
A "kdown" may have one value more: the letter that the key wrote in the window in front (its
keyboard language counts), or None if it wrote none.
"""
from __future__ import annotations

import math
import threading
import time
from bisect import bisect_left, bisect_right

MAX_EVENTS = 400_000          # about 6 minutes of a 1000 Hz mouse; clicks and keys are always kept
CLICK_SLOP = 6                # moving less than this while a button is down is still a click
MULTI_CLICK_GAP = 0.40        # seconds between two clicks of a double click
MULTI_CLICK_SLOP = 4
TYPE_GAP = 1.5                # seconds: a longer pause between letters starts a new Type(...)
TYPE_MAX_HOLD = 0.5           # a letter held longer than this is a held key, not typing
STROKE_GAP = 0.10             # seconds without movement split a mouse movement into two
PATH_EPSILON = 5.0            # pixels: how closely the written path follows the real one
MIN_STEP = 20                 # pixels: the shortest MoveMouse step written inside a movement
MIN_WAIT_MS = 30

MOD_NAMES = {"shift": "shift", "shift_l": "shift", "shift_r": "shift", "ctrl": "ctrl", "ctrl_l": "ctrl",
             "ctrl_r": "ctrl", "alt": "alt", "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt", "cmd": "win",
             "cmd_l": "win", "cmd_r": "win", "win": "win", "win_r": "win"}
_SYMBOL_CHARS = {"minus": "-", "equals": "=", "left_bracket": "[", "right_bracket": "]", "backslash": "\\",
                 "semicolon": ";", "quote": "'", "comma": ",", "period": ".", "slash": "/", "backtick": "`"}
MOD_ORDER = ("ctrl", "alt", "shift", "win")
_ASK = object()               # an event without the letter: go by the name of the key
MOD_TEXT = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}
DEFAULT_OPTIONS = {"moves": True, "clicks": True, "keys": True, "type_text": True, "waits": True, "pictures": False}
PICTURE_HALF = 30             # smart recording: a 60x60 picture around each click
PICTURE_MIN_DETAIL = 12.0     # a picture flatter than this (one color) cannot be found reliably
PICTURE_WAIT_MS = 5000        # how long the recorded macro waits for each picture


# ====================================================================== recording
class Recorder:
    """Collects events from the mouse hook and the app's keyboard hook. Every callback
    only appends to a list (they run inside Windows input hooks)."""

    def __init__(self, ignore_keys=(), own_window=None, clock=time.perf_counter, typed=None):
        self.events: list = []
        self.ignore_keys = {k.lower() for k in ignore_keys}   # the app's own hotkeys ("f6", "ctrl+shift+s")
        self.typed = typed        # (key name, shift, altgr) -> the letter it writes now, or None
        self._ignored: set = set()      # hotkeys that are held now (their release is not recorded either)
        self.own_window = own_window                          # pos -> True over our window
        self.clock = clock
        self.started = clock()
        self.stopped = None
        self.actions = 0          # clicks + key presses so far (for the live counter)
        self._moves = 0
        self._lock = threading.Lock()
        self._listener = None
        self._held_keys: set = set()
        self._held_buttons: set = set()
        self.pictures = None      # a PictureTaker for smart recording, or None

    # -- the hooks ------------------------------------------------------------------------
    def on_move(self, x, y) -> None:
        if self.stopped is None and len(self.events) < MAX_EVENTS:
            self.events.append(("move", self.clock(), int(x), int(y)))

    def on_click(self, x, y, button, pressed) -> None:
        if self.stopped is not None:
            return
        name = getattr(button, "name", str(button)).lower()
        if name not in ("left", "right", "middle"):
            return
        t = self.clock()
        if pressed:
            if self.own_window and self.own_window((int(x), int(y))):
                return            # a click on AutoKit itself (like the Stop button)
            self._held_buttons.add(name)
            self.events.append(("down", t, name, int(x), int(y)))
            if self.pictures is not None:
                self.pictures.ask(t, int(x), int(y))
            self.actions += 1
        elif name in self._held_buttons:
            self._held_buttons.discard(name)
            self.events.append(("up", t, name, int(x), int(y)))

    def on_scroll(self, x, y, _dx, dy) -> None:
        if self.stopped is None and dy:
            if self.own_window and self.own_window((int(x), int(y))):
                return
            self.events.append(("scroll", self.clock(), int(dy), int(x), int(y)))

    def on_key(self, kind: str, name: str) -> None:
        """kind is "kdown" or "kup"; auto-repeat of a held key is dropped here."""
        if self.stopped is not None or not name:
            return
        name = name.lower()
        key = MOD_NAMES.get(name, name)
        if kind != "kdown":
            self._ignored.discard(key)
            if key in self._held_keys:
                self._held_keys.discard(key)
                self.events.append((kind, self.clock(), key))
            return
        if key in self._held_keys or key in self._ignored:
            return
        if key in MOD_ORDER:
            self._held_keys.add(key)
            self.events.append((kind, self.clock(), key))
            return
        mods = {m for m in MOD_ORDER if m in self._held_keys}
        combo = "+".join([m for m in MOD_ORDER if m in mods] + [key])
        if key in self.ignore_keys or combo in self.ignore_keys:      # one of AutoKit's hotkeys
            self._ignored.add(key)
            self._forget(mods)
            return
        self._held_keys.add(key)
        self.actions += 1
        if self.typed is None:
            self.events.append((kind, self.clock(), key))
            return
        t, letter = self.clock(), None
        if "win" not in mods and ("ctrl" in mods) == ("alt" in mods):       # (Ctrl + Alt = AltGr)
            try:
                letter = self.typed(name, "shift" in mods, "ctrl" in mods)
            except Exception:
                letter = _ASK
        self.events.append((kind, t, key) if letter is _ASK else (kind, t, key, letter))

    def _forget(self, mods: set) -> None:
        """Ctrl and Shift were only pressed for the hotkey Ctrl+Shift+S: they are not recorded
        either. (If something else was done while they were held, they stay.)"""
        mods = set(mods)
        for i in range(len(self.events) - 1, max(-1, len(self.events) - 3000), -1):
            e = self.events[i]
            if e[0] == "move":
                continue
            if e[0] != "kdown" or e[2] not in mods:
                break
            del self.events[i]
            mods.discard(e[2])
            self._held_keys.discard(e[2])

    # -- start / stop -----------------------------------------------------------------------
    def start_mouse(self, listener_factory) -> None:
        """listener_factory(on_move, on_click, on_scroll) -> a started listener with .stop()"""
        self._listener = listener_factory(self.on_move, self.on_click, self.on_scroll)

    def stop(self) -> list:
        self.stopped = self.clock()
        if self.pictures is not None:
            self.pictures.finish()
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
        return list(self.events)

    @property
    def seconds(self) -> float:
        return (self.stopped or self.clock()) - self.started


class PictureTaker:
    """Smart recording: takes a small picture of the screen around each click, on its own
    thread (the mouse hook only puts the click in a queue). The screen is grabbed within a
    few milliseconds of the click."""

    def __init__(self, grab_factory=None):
        import queue
        self.results: list = []     # (t, x, y, picture, (dx, dy) = click inside the picture)
        self._queue = queue.Queue()
        self._grab_factory = grab_factory
        self._thread = threading.Thread(target=self._run, name="record-pictures", daemon=True)
        self._thread.start()

    def ask(self, t, x, y) -> None:
        self._queue.put_nowait((t, x, y))

    def finish(self, timeout: float = 2.0) -> None:
        self._queue.put_nowait(None)
        self._thread.join(timeout)

    def _run(self) -> None:
        grabber = None
        try:
            if self._grab_factory:
                grabber = self._grab_factory()
            else:
                from .. import vision
                grabber = vision.ScreenGrabber().__enter__()
            # every monitor: a click on a second screen gets its picture too
            screen = grabber.virtual_box() if hasattr(grabber, "virtual_box") else grabber.main_box()
        except Exception:
            screen = None
        while True:
            job = self._queue.get()
            if job is None:
                break
            if screen is None or len(self.results) >= 100:
                continue
            t, x, y = job
            left = max(screen["left"], min(x - PICTURE_HALF, screen["left"] + screen["width"] - 2 * PICTURE_HALF))
            top = max(screen["top"], min(y - PICTURE_HALF, screen["top"] + screen["height"] - 2 * PICTURE_HALF))
            try:
                pic = grabber.grab({"left": left, "top": top, "width": 2 * PICTURE_HALF, "height": 2 * PICTURE_HALF})
            except Exception:
                continue
            self.results.append((t, x, y, pic, (x - left - PICTURE_HALF, y - top - PICTURE_HALF)))
        try:
            if grabber is not None and hasattr(grabber, "__exit__"):
                grabber.__exit__(None, None, None)
        except Exception:
            pass

    def detailed(self) -> list:
        """The pictures that can be found again (not one flat color)."""
        return [r for r in self.results if float(r[3].std()) >= PICTURE_MIN_DETAIL]


def pynput_mouse_listener(on_move, on_click, on_scroll):
    from pynput import mouse
    listener = mouse.Listener(on_move=on_move, on_click=on_click, on_scroll=on_scroll)
    listener.daemon = True
    listener.start()
    return listener


# ====================================================================== events -> code
class _Item:
    __slots__ = ("t0", "t1", "kind", "data", "order")

    def __init__(self, t0, t1, kind, order=0, **data):
        self.t0, self.t1, self.kind, self.data, self.order = t0, t1, kind, data, order


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def simplify(points: list, epsilon: float = PATH_EPSILON) -> list:
    """Ramer-Douglas-Peucker on (t, x, y) points: keeps the corners of a path."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = points[a][1], points[a][2]
        bx, by = points[b][1], points[b][2]
        length = math.hypot(bx - ax, by - ay)
        far, at = -1.0, None
        for i in range(a + 1, b):
            px, py = points[i][1], points[i][2]
            if length == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length
            if d > far:
                far, at = d, i
        if at is not None and far > epsilon:
            keep[at] = True
            stack += [(a, at), (at, b)]
    kept = [p for p, k in zip(points, keep) if k]
    # a shaky hand leaves many tiny corners: steps shorter than MIN_STEP are joined
    out = [kept[0]]
    for p in kept[1:-1]:
        if math.hypot(p[1] - out[-1][1], p[2] - out[-1][2]) >= MIN_STEP:
            out.append(p)
    out.append(kept[-1])
    return out


def key_text(name: str) -> str:
    """'enter' -> 'Enter', 'a' -> 'A', 'page_up' -> 'Page_Up'"""
    if name in MOD_TEXT:
        return MOD_TEXT[name]
    if len(name) == 1:
        return name.upper()
    return "_".join(part[:1].upper() + part[1:] for part in name.split("_"))


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _ms(seconds: float, step: int = 10) -> int:
    return int(round(seconds * 1000 / step) * step)


def _typed_char(name: str, mods: set, letter=_ASK):
    """The character a key press typed, or None if it is not plain typing. `letter`: what it
    wrote in the window in front, when the recorder asked Windows."""
    if letter is not _ASK:
        return letter
    if mods & {"ctrl", "alt", "win"}:
        return None
    if name == "space":
        return " "
    if name in _SYMBOL_CHARS:
        return None if "shift" in mods else _SYMBOL_CHARS[name]   # Shift+symbol differs per keyboard
    if len(name) != 1 or not name.isprintable():
        return None
    if name.isalpha():
        return name.upper() if "shift" in mods else name
    if name.isdigit() and "shift" in mods:
        return None          # Shift+1 is "!" on one keyboard and something else on another
    return name


def generate(events: list, options: dict | None = None, start: float | None = None, pictures: dict | None = None) -> tuple:
    """Raw events -> (code, info). info: {"actions": n, "lines": n, "seconds": s}
    pictures (smart recording): time of a mouse-button press -> (picture name, (dx, dy))."""
    opt = dict(DEFAULT_OPTIONS, **(options or {}))
    pictures = pictures or {}
    events = sorted(events, key=lambda e: e[1])
    end_t = events[-1][1] if events else 0.0
    items: list = []

    # ---------------------------------------------------------------- the mouse
    # (a long recording has 100,000s of moves: every "which ones are between ..." is a search
    # in a sorted list, never a walk through all of them)
    moves = [e for e in events if e[0] == "move"]
    move_times = [m[1] for m in moves]
    drag_spans: list = []
    if opt["clicks"]:
        downs: dict = {}
        clicks: list = []
        for e in events:
            if e[0] == "down":
                downs[e[2]] = e
            elif e[0] == "up" and e[2] in downs:
                d = downs.pop(e[2])
                path = moves[bisect_left(move_times, d[1]):bisect_right(move_times, e[1])]
                far = max([_dist((d[3], d[4]), (m[2], m[3])) for m in path] + [_dist((d[3], d[4]), (e[3], e[4]))])
                if far > CLICK_SLOP:
                    drag_spans.append((d[1], e[1]))
                    items.append(_Item(d[1], e[1], "drag", button=d[2], start=(d[3], d[4]), end=(e[3], e[4]),
                                       path=[(d[1], d[3], d[4])] + [m[1:] for m in path] + [(e[1], e[3], e[4])]))
                else:
                    clicks.append(_Item(d[1], e[1], "click", button=d[2], pos=(d[3], d[4]), times=1,
                                        holds=[e[1] - d[1]], gaps=[]))
        for button, d in downs.items():   # still held when the recording stopped
            clicks.append(_Item(d[1], end_t, "click", button=button, pos=(d[3], d[4]), times=1,
                                holds=[end_t - d[1]], gaps=[]))
        clicks.sort(key=lambda c: c.t0)
        merged: list = []
        for c in clicks:     # double and triple clicks
            last = merged[-1] if merged else None
            if (last and last.data["button"] == c.data["button"] and last.data["times"] < 3
                    and c.t0 - last.t1 <= MULTI_CLICK_GAP and _dist(last.data["pos"], c.data["pos"]) <= MULTI_CLICK_SLOP):
                last.data["gaps"].append(c.t0 - last.t1)
                last.data["holds"] += c.data["holds"]
                last.data["times"] += 1
                last.t1 = c.t1
            else:
                merged.append(c)
        items += merged
        # wheel: turns close together in time and place become one Scroll
        scroll = None
        for e in events:
            if e[0] != "scroll":
                continue
            if scroll and e[1] - scroll.t1 <= 0.4 and _dist(scroll.data["pos"], (e[3], e[4])) <= 20:
                scroll.data["amount"] += e[2]
                scroll.t1 = e[1]
            else:
                scroll = _Item(e[1], e[1], "scroll", amount=e[2], pos=(e[3], e[4]))
                items.append(scroll)
        items = [i for i in items if i.kind != "scroll" or i.data["amount"]]

    # ---------------------------------------------------------------- the keyboard
    if opt["keys"]:
        held: dict = {}
        presses: list = []
        mods_now: set = set()
        for e in events:
            if e[0] == "kdown":
                held[e[2]] = (e[1], set(mods_now), e[3] if len(e) > 3 else _ASK)
                if e[2] in MOD_ORDER:
                    mods_now.add(e[2])
            elif e[0] == "kup" and e[2] in held:
                t0, mods, letter = held.pop(e[2])
                mods_now.discard(e[2])
                presses.append([e[2], t0, e[1], mods, letter])
        for name, (t0, mods, letter) in held.items():
            presses.append([name, t0, end_t, mods, letter])
        presses.sort(key=lambda p: p[1])
        mouse_starts = sorted(i.t0 for i in items)
        keys = [p for p in presses if p[0] not in MOD_ORDER]
        key_times = [k[1] for k in keys]
        for m in [p for p in presses if p[0] in MOD_ORDER]:
            name, t0, t1 = m[:3]
            inside_keys = keys[bisect_left(key_times, t0):bisect_right(key_times, t1)]
            if bisect_left(mouse_starts, t0) < bisect_right(mouse_starts, t1):
                # held while clicking (Shift+click, Ctrl+drag): written as KeyDown / KeyUp
                items.append(_Item(t0, t0, "keydown", key=key_text(name), order=-1))
                items.append(_Item(t1, t1, "keyup", key=key_text(name), order=1))
                for k in inside_keys:
                    k[3] = k[3] - {name}
                    if k[4] is not _ASK and name in ("ctrl", "alt"):
                        k[4] = None
            elif not inside_keys:
                items.append(_Item(t0, t1, "press", key=key_text(name), hold=t1 - t0))
        others = sorted([i.t0 for i in items] + key_times)
        typing: list = []
        for name, t0, t1, mods, letter in keys:
            ch = _typed_char(name, mods, letter) if opt["type_text"] else None
            if ch is not None and t1 - t0 <= TYPE_MAX_HOLD:
                typing.append(_Item(t0, t1, "char", ch=ch))
                continue
            combo = "+".join([MOD_TEXT[m] for m in MOD_ORDER if m in mods] + [key_text(name)])
            busy = bisect_right(others, t0) < bisect_left(others, t1)
            if busy and t1 - t0 > 0.15:
                items.append(_Item(t0, t0, "keydown", key=combo, order=-1))
                items.append(_Item(t1, t1, "keyup", key=combo, order=1))
            else:
                kind = "hotkey" if mods & {"ctrl", "alt", "win"} else "press"
                items.append(_Item(t0, t1, kind, key=combo, hold=t1 - t0))
        # letters typed one after another become one Type("...")
        other_starts = sorted(i.t0 for i in items)
        run = None
        for c in sorted(typing, key=lambda c: c.t0):
            between = run is not None and bisect_right(other_starts, run.data["last"]) < bisect_left(other_starts, c.t0)
            if run is not None and not between and c.t0 - run.data["last"] <= TYPE_GAP:
                run.data["text"] += c.data["ch"]
                run.data["starts"].append(c.t0)
                run.data["last"] = c.t0
                run.t1 = c.t1
            else:
                run = _Item(c.t0, c.t1, "type", text=c.data["ch"], starts=[c.t0], last=c.t0)
                items.append(run)

    # ---------------------------------------------------------------- mouse movement
    if opt["moves"]:
        free, at = [], 0                          # the moves that are not part of a drag
        for a, b in sorted(drag_spans):
            a, b = max(at, bisect_left(move_times, a)), bisect_right(move_times, b)
            free += moves[at:a]
            at = max(at, b)
        free += moves[at:]
        cuts = sorted(i.t0 for i in items)
        strokes: list = []
        for m in free:
            if strokes:
                last = strokes[-1][-1]
                cut = bisect_right(cuts, last[0]) < bisect_right(cuts, m[1])
                if not cut and m[1] - last[0] <= STROKE_GAP:
                    strokes[-1].append(m[1:])
                    continue
            strokes.append([m[1:]])
        for s in strokes:
            if len(s) < 2 or max(_dist((s[0][1], s[0][2]), (p[1], p[2])) for p in s) < 3:
                if s:
                    items.append(_Item(s[-1][0], s[-1][0], "move", pos=(s[-1][1], s[-1][2]), speed=0, order=-2))
                continue
            pts = simplify(s)
            items.append(_Item(pts[0][0], pts[0][0], "move", pos=(pts[0][1], pts[0][2]), speed=0, order=-2,
                               lead=True))
            for a, b in zip(pts, pts[1:]):
                dt = max(b[0] - a[0], 0.001)
                d = _dist((a[1], a[2]), (b[1], b[2]))
                speed = 0 if dt < 0.004 else max(10, min(50_000, int(round(d / dt / 10) * 10)))
                items.append(_Item(a[0], b[0], "move", pos=(b[1], b[2]), speed=speed, order=-2))

    # ---------------------------------------------------------------- writing it out
    items.sort(key=lambda i: (i.t0, i.order))
    lines: list = []
    actions = 0
    pos = None          # where the replayed mouse is
    clock = None        # where the replay is in time
    if items:
        clock = items[0].t0

    def wait_until(t):
        nonlocal clock
        gap = _ms(t - clock)
        if opt["waits"] and gap >= MIN_WAIT_MS:
            lines.append(f"Wait({gap})")
        clock = max(clock, t)

    def go(p, t):
        """Make sure the mouse is at p before an action there."""
        nonlocal pos
        if pos is None or _dist(pos, p) > 2:
            lines.append(f"MoveMouse({p[0]}x{p[1]})")
            pos = p

    for it in items:
        k, d = it.kind, it.data
        if k == "move":
            if d.get("lead") and pos is not None and _dist(pos, d["pos"]) <= 2:
                continue
            if d["speed"] == 0 and pos is not None and _dist(pos, d["pos"]) <= 2:
                continue
            wait_until(it.t0)
            if d["speed"]:
                lines.append(f"MoveMouse({d['pos'][0]}x{d['pos'][1]}, {d['speed']})")
                clock += _dist(pos or d["pos"], d["pos"]) / d["speed"]
            else:
                lines.append(f"MoveMouse({d['pos'][0]}x{d['pos'][1]})")
            pos = d["pos"]
            continue
        wait_until(it.t0)
        actions += 1
        if k == "click":
            picture = pictures.get(it.t0)
            if picture is not None:
                # smart recording: wait for the picture, then click on it (wherever it is now)
                pname, (dx, dy) = picture
                spot = "Spot" if not (dx or dy) else f"Spot + {dx}x{dy}"
                lines.append(f"Spot = WaitForImage({quote(pname)}, {PICTURE_WAIT_MS})")
                lines.append("if Spot:")
                lines.append(f"    MoveMouse({spot})")
                indent = "    "
                pos = d["pos"]
            else:
                go(d["pos"], it.t0)
                indent = ""
            name = {"left": "LeftClick", "right": "RightClick", "middle": "MiddleClick"}[d["button"]]
            hold = _ms(sum(d["holds"]) / len(d["holds"]))
            if d["times"] == 1:
                lines.append(indent + (f"{name}()" if hold <= 50 else f"{name}(1, {hold})"))
                clock += (30 if hold <= 50 else hold) / 1000
            else:
                gap = _ms(sum(d["gaps"]) / len(d["gaps"]))
                lines.append(indent + f"{name}({d['times']}, {max(hold, 10)}, {gap})")
                clock += (d["times"] * max(hold, 10) + (d["times"] - 1) * gap) / 1000
            if picture is not None:
                lines.append("end")
        elif k == "drag":
            go(d["start"], it.t0)
            button = "" if d["button"] == "left" else f'"{d["button"]}"'
            if opt["moves"]:
                lines.append(f"MouseDown({button})")
                pts = simplify(d["path"])
                for a, b in zip(pts, pts[1:]):
                    dt = max(b[0] - a[0], 0.001)
                    dd = _dist((a[1], a[2]), (b[1], b[2]))
                    if dd < 1:
                        continue
                    wait_until(a[0])          # a pause in the middle of the drag
                    speed = max(10, min(50_000, int(round(dd / dt / 10) * 10)))
                    lines.append(f"MoveMouse({b[1]}x{b[2]}, {speed})")
                    clock += dd / speed
                    pos = (b[1], b[2])
                go(d["end"], it.t1)
                wait_until(it.t1)
                lines.append(f"MouseUp({button})")
            else:
                length = sum(_dist((a[1], a[2]), (b[1], b[2])) for a, b in zip(d["path"], d["path"][1:]))
                speed = max(10, min(50_000, int(round(length / max(it.t1 - it.t0, 0.001) / 10) * 10)))
                extra = "" if d["button"] == "left" else f', "{d["button"]}"'
                lines.append(f"Drag({d['start'][0]}x{d['start'][1]}, {d['end'][0]}x{d['end'][1]}, {speed}{extra})")
                clock += _dist(d["start"], d["end"]) / speed
            pos = d["end"]
        elif k == "scroll":
            go(d["pos"], it.t0)
            lines.append(f"Scroll({d['amount']})")
        elif k in ("press", "hotkey"):
            hold = _ms(d["hold"])
            name = "Hotkey" if k == "hotkey" else "Press"
            lines.append(f"{name}({quote(d['key'])})" if hold <= 50 else f"{name}({quote(d['key'])}, {hold})")
            clock += (30 if hold <= 50 else hold) / 1000
        elif k == "keydown":
            lines.append(f"KeyDown({quote(d['key'])})")
        elif k == "keyup":
            actions -= 1
            lines.append(f"KeyUp({quote(d['key'])})")
        elif k == "type":
            starts = d["starts"]
            if len(starts) > 1:
                gaps = sorted(b - a for a, b in zip(starts, starts[1:]))
                delay = max(0, _ms(gaps[len(gaps) // 2]))
            else:
                delay = 12
            lines.append(f"Type({quote(d['text'])})" if delay == 12 else f"Type({quote(d['text'])}, {delay})")
            clock += delay * (len(d["text"]) - 1) / 1000
    seconds = (end_t - (start if start is not None else (events[0][1] if events else 0))) if events else 0.0
    return "\n".join(lines), {"actions": actions, "lines": len(lines), "seconds": round(seconds, 1)}


def recording_code(events: list, options: dict | None, seconds: float, when: str, actions: int | None = None,
                   pictures: dict | None = None) -> tuple:
    """The code that goes into the editor, with a short note on top. `actions` is what the
    live counter showed (clicks and key presses), so the note says the same number."""
    body, info = generate(events, options, pictures=pictures)
    if actions is not None:
        info["actions"] = actions
    if not body:
        return "", info
    head = f"# Recorded {when}: {seconds:.1f} s, {info['actions']} action{'s' if info['actions'] != 1 else ''}"
    return head + "\n" + body + "\n", info
