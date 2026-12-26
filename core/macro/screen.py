"""The macro commands that look at the screen: pictures (from the Image Library) and colors.

    Found = SearchForImage("Play button")             # a found spot, or false
    Found = WaitForImage("Play button", 5000)         # waits up to 5 s
    C = GetPixelColor(750x550)
    if CheckPixel(750x550, #FF8800, 10):
    Found = SearchForColor(#FF8800, 0x0, 960x540)
    Found = WaitForColor(#FF8800, 3000)

The screen is read with the same fast code as Screen Finder (core/vision.py), on the
macro's own thread. Pictures are prepared once per run and kept.
"""
from __future__ import annotations

import threading

from .. import clock
from .values import Color, MacroError, Position, Spot

WAIT_GAP = 0.03          # seconds between two looks at the screen while waiting
NEEDS_LIBS = ("Searching the screen needs three more libraries. Install them with:  "
              "pip install opencv-python numpy mss")


class Screen:
    """What the screen commands need from the computer. Tests replace it with a fake.

    Every thread gets its own screen reader (mss belongs to the thread that made it): a
    macro's background parts and together: lines look at the screen from their own threads.
    Each thread closes its own reader when it ends."""

    def __init__(self):
        self._local = threading.local()

    def _grab_obj(self):
        grabber = getattr(self._local, "grabber", None)
        if grabber is None:
            try:
                from .. import vision
                grabber = vision.ScreenGrabber().__enter__()
            except ImportError:
                raise MacroError(0, NEEDS_LIBS) from None
            self._local.grabber = grabber
        return grabber

    def main_box(self) -> dict:
        return self._grab_obj().main_box()

    def screen_box(self) -> dict:
        """The whole screen for a search with no area (the main monitor, or all of them)."""
        obj = self._grab_obj()
        return obj.screen_box() if hasattr(obj, "screen_box") else obj.main_box()

    def grab(self, box: dict):
        return self._grab_obj().grab(box)

    def pixel(self, x: int, y: int) -> tuple:
        """(r, g, b) of one pixel."""
        from .. import display
        try:
            return display.get_pixel(x, y)
        except OSError:
            shot = self.grab({"left": int(x), "top": int(y), "width": 1, "height": 1})
            b, g, r = (int(v) for v in shot[0, 0])
            return r, g, b

    def close(self) -> None:
        """Close this thread's screen reader."""
        grabber = getattr(self._local, "grabber", None)
        if grabber is not None:
            self._local.grabber = None
            try:
                grabber.__exit__(None, None, None)
            except Exception:
                pass


# ------------------------------------------------------------------------------ helpers
def _box(rt, start, end, cmd: str) -> dict:
    """The part of the screen to look at. No area = the whole screen (the main monitor, or every
    monitor: Settings > Screens)."""
    io = rt.screen_io
    main = io.screen_box() if hasattr(io, "screen_box") else io.main_box()
    left, top = (start.x, start.y) if isinstance(start, Position) else (main["left"], main["top"])
    if not isinstance(end, Position):        # the default: to the end of the main screen
        right, bottom = main["left"] + main["width"], main["top"] + main["height"]
    else:
        right, bottom = end.x, end.y
    if right - left < 1 or bottom - top < 1:
        raise MacroError(rt.line, f"{cmd}: 'to' ({right}x{bottom}) must be to the right of and below "
                                  f"'from' ({left}x{top}).")
    return {"left": left, "top": top, "width": right - left, "height": bottom - top}


def _picture(rt, key, cmd: str):
    """(name, variants) of a library picture, prepared once per run."""
    cache = rt.picture_cache
    k = str(int(key)) if isinstance(key, (int, float)) and not isinstance(key, bool) else str(key).strip().lower()
    if k in cache:
        return cache[k]
    entry = rt.images.get(k) if rt.images else None
    if entry is None:
        what = f"number {k}" if k.isdigit() else f'"{key}"'
        raise MacroError(rt.line, f"{cmd}: there is no picture {what} in the Image Library. "
                                  "Add it there (sidebar -> Image Library).")
    name, path = entry
    try:
        from .. import vision
    except ImportError:
        raise MacroError(rt.line, NEEDS_LIBS) from None
    try:
        bgr, alpha = vision.load_template(path)
        variants = vision.make_variants(bgr, alpha, [100.0], [0.0], 100_000, 100_000)
    except ValueError as exc:
        raise MacroError(rt.line, f'{cmd}: the picture "{name}" cannot be used: {exc}') from None
    cache[k] = (name, variants)
    return cache[k]


def _accuracy(rt, value, cmd: str) -> float:
    if not 1 <= value <= 100:
        raise MacroError(rt.line, f"{cmd}: accuracy is a percent from 1 to 100 (85 is a good start).")
    return value / 100.0


def _tolerance(rt, value, cmd: str) -> int:
    if not 0 <= value <= 255:
        raise MacroError(rt.line, f"{cmd}: tolerance goes from 0 (exact color) to 255.")
    return int(value)


def _unchanged(memo, shot) -> bool:
    """While waiting: the screen is exactly as it was at the last (empty) look, so the
    search would find nothing again. Comparing costs a few ms, a search up to 100+."""
    if memo is None:
        return False
    import numpy as np
    last = memo.get("shot")
    memo["shot"] = shot
    return last is not None and last.shape == shot.shape and np.array_equal(last, shot)


def _look_image(rt, args, cmd, memo=None):
    from .. import vision
    _name, variants = _picture(rt, args["image"], cmd)
    box = _box(rt, args["from"], args["to"], cmd)
    shot = rt.screen_io.grab(box)
    if _unchanged(memo, shot):
        return False
    hit = vision.find_image(shot, variants, _accuracy(rt, args["accuracy"], cmd), rt.stop)
    if hit is None:
        return False
    return Spot(box["left"] + hit[0], box["top"] + hit[1], round(float(hit[2]), 3))


def _look_color(rt, args, cmd, memo=None):
    from .. import vision
    color = args["color"]
    box = _box(rt, args["from"], args["to"], cmd)
    shot = rt.screen_io.grab(box)
    if _unchanged(memo, shot):
        return False
    hit = vision.find_pixel(shot, (color.b, color.g, color.r), _tolerance(rt, args["tolerance"], cmd))
    if hit is None:
        return False
    return Spot(box["left"] + hit[0], box["top"] + hit[1], 1.0)


def _wait_for(rt, look, args, cmd):
    """Look again and again until found or the timeout (0 = no limit) passes."""
    timeout = args["timeout"] / 1000.0
    started = clock.perf()
    memo: dict = {}
    while True:
        rt.tick_report()
        t0 = clock.perf()
        found = look(rt, args, cmd, memo)
        if found is not False:
            return found
        if timeout and clock.perf() - started >= timeout:
            return False
        spent = clock.perf() - t0
        if clock.wait_or_stop(rt.stop, max(0.0, WAIT_GAP - spent) + 0.001):
            from .runtime import StopMacro
            raise StopMacro


# ------------------------------------------------------------------------------ the commands
def search_for_image(rt, a):
    return _look_image(rt, a, "SearchForImage")


def wait_for_image(rt, a):
    return _wait_for(rt, _look_image, a, "WaitForImage")


def search_for_color(rt, a):
    return _look_color(rt, a, "SearchForColor")


def wait_for_color(rt, a):
    return _wait_for(rt, _look_color, a, "WaitForColor")


def get_pixel_color(rt, a):
    pos = a["position"]
    try:
        return Color(*rt.screen_io.pixel(pos.x, pos.y))
    except OSError as exc:
        raise MacroError(rt.line, f"GetPixelColor: cannot read {pos}: {exc}") from None


def check_pixel(rt, a):
    pos, want = a["position"], a["color"]
    tol = _tolerance(rt, a["tolerance"], "CheckPixel")
    try:
        r, g, b = rt.screen_io.pixel(pos.x, pos.y)
    except OSError as exc:
        raise MacroError(rt.line, f"CheckPixel: cannot read {pos}: {exc}") from None
    return abs(r - want.r) <= tol and abs(g - want.g) <= tol and abs(b - want.b) <= tol



def move_until_touch(rt, a):
    """For FPS games: raw mouse movements until the crosshair touches the target."""
    from ..engines import finder
    target = a["target"]
    if isinstance(target, Color):
        cfg = {"mode": "pixel", "bgr": (target.b, target.g, target.r), "tol": 10}
    else:
        _name, variants = _picture(rt, target, "MoveUntilTouch")
        cfg = {"mode": "image", "variants": variants, "accuracy": 0.85}
    step = a["step"]
    if not 1 <= step <= 1000:
        raise MacroError(rt.line, "MoveUntilTouch: step is the most pixels per move, from 1 to 1000 (40 is a good start).")
    cross = a["crosshair"]
    cfg["box"] = None
    cfg["move"] = {"mode": "pixels", "step": step, "gain": 1.0, "touch": max(0, a["touch"]),
                   "timeout": a["timeout"] / 1000.0,
                   "ref": "mouse" if a.get("mouse") else ("custom" if isinstance(cross, Position) else "center"),
                   "ref_xy": (cross.x, cross.y) if isinstance(cross, Position) else (0, 0)}
    run = finder._Run(cfg, rt.stop, rt.io, rt.report, rt.screen_io)
    hit = run.search(rt.screen_io.grab(run.box))
    if hit is None:
        return False
    found = (run.box["left"] + hit[0], run.box["top"] + hit[1], hit[3], hit[4])
    _x, _y, reached = finder.move_until_touch(rt.io, found, run.relocate, rt.stop, cfg["move"], run.center, rt.report)
    rt.check_stop()
    return bool(reached)
