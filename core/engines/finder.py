"""Screen Finder engine: watch the screen for an image or a pixel color, then run actions.

Ported from Screen Finder v1.3.0. New: the actions use the shared Inputs, progress goes
through the event system, identical screens are not searched again, and there is a third
way to move the mouse: "By pixels", which moves with real relative movements until the
reference point (the crosshair) touches the target. That is for FPS games.
"""
from __future__ import annotations

import math

from .. import clock, vision

from .finder_actions import (A_BEEP, A_KEY, A_LCLICK_FOUND, A_LCLICK_HERE, A_MOVE_FOUND,  # noqa: F401
                             A_MOVE_XY, A_RCLICK_FOUND, A_RCLICK_HERE, A_TYPE, A_WAIT, ACTION_TYPES,
                             MAX_ACTIONS, NEEDS_VALUE)

# -- smooth movement (from v1.3.0)
REACH_PX = 3        # close enough to the target
NEAR_PX = 12        # ...or this close for NEAR_ITERS checks in a row (a moving target)
NEAR_ITERS = 5
MAX_STEP_PX = 80    # biggest single step


# ====================================================================== moving the mouse
def teleport(io, x, y, relocate):
    """Jump the mouse onto the target. The target may be moving, so look again
    right before returning: jump, let the app notice, look again, correct."""
    pos = relocate(x, y) if relocate else None
    x, y = pos[:2] if pos else (x, y)
    io.move_to(x, y)
    if relocate:
        clock.precise_sleep(0.02)
        pos = relocate(x, y)
        x, y = pos[:2] if pos else (x, y)
        io.move_to(x, y)
    return x, y


def glide(io, x, y, relocate, speed, stop):
    """Move the mouse with REAL (relative) mouse movements at `speed` pixels per
    second, re-checking a moving target on the way. Returns (x, y, reached).

    Windows makes real movements bigger or smaller (its mouse speed, "enhance pointer
    precision": 0.6x to 2.25x on a real computer). So the first move is small, and after
    every move this measures how far the mouse really went and asks for less (or more) the
    next time. Without that it jumped over the target again and again."""
    cx, cy = io.position()
    started = clock.perf()
    last = started - 0.01
    timeout = min(6.0, 0.6 + 2.5 * math.hypot(x - cx, y - cy) / speed)
    near = 0
    factor, measured = 1.0, False         # screen pixels per pixel that was asked for
    asked = None                          # the last move: (mx, my)
    while not stop.is_set():
        now = clock.perf()
        if now - started > timeout:
            break
        px, py = cx, cy
        cx, cy = io.position()            # where the cursor REALLY is
        seen = _factor(asked, cx - px, cy - py) if asked is not None else None
        if seen is not None:
            factor = factor * 0.4 + seen * 0.6 if measured else seen
            measured = True
        pos = relocate(x, y) if relocate else None   # the target may have moved
        x, y = pos[:2] if pos else (x, y)
        dx, dy = x - cx, y - cy
        dist = math.hypot(dx, dy)
        if dist <= REACH_PX:
            return x, y, True
        near = near + 1 if dist <= NEAR_PX else 0
        if near >= NEAR_ITERS:
            return x, y, True             # keeping up with a moving target: click now
        step = min(dist, MAX_STEP_PX, max(1.0, speed * min(now - last, 0.05)))
        if not measured:
            step = min(step, FIRST_STEP_PX)
        last = now
        # a faster move is scaled more ("enhance pointer precision"): never aim past the target
        ask = min(step / factor, dist / (factor * 1.3)) if dist > 8 else min(step, dist / factor)
        mx, my = round(dx / dist * ask), round(dy / dist * ask)
        if mx == 0 and my == 0:           # never stall on a rounding error
            if abs(dx) >= abs(dy):
                mx = 1 if dx > 0 else -1
            else:
                my = 1 if dy > 0 else -1
        asked = (mx, my)
        io.move_by(mx, my, raw=True)
        clock.wait_or_stop(stop, 0.004)
    return x, y, False


def _factor(asked, dx, dy):
    """How many pixels it really moved per pixel asked for, along the way asked for. None
    when that says nothing (a tiny move, or the edge of the screen stopped it)."""
    mx, my = asked
    size = math.hypot(mx, my)
    if size < 2:
        return None
    moved = (dx * mx + dy * my) / size
    return min(12.0, max(0.1, moved / size)) if moved > 0.5 else None


FIRST_STEP_PX = 12   # a small, careful first move, to measure how fast the mouse really is
LOST_LIMIT = 2       # how many misses in a row before giving up instead of moving blindly


def move_until_touch(io, target, relocate, stop, mv, center, report=None):
    """Move by pixels until the reference point touches the target (for FPS games).

    target = (x, y, w, h): where it was found and how big it is (1 x 1 for a pixel).
    mv = {step, gain, touch, timeout, ref ('center' | 'mouse' | 'custom'), ref_xy}.
    Touching: the reference point is inside the found image, or within `touch` pixels.

    Windows mouse speed and "enhance pointer precision" make the real movement bigger or
    smaller than asked (measured on a real computer: 0.6x to 2.25x), and a game adds its
    own sensitivity on top. So the first move is small, and after every move this measures
    how far the picture really moved and corrects the next one. The user's Gain setting is
    a manual multiplier on top of that.
    Returns (x, y, reached).
    """
    x, y, w, h = target
    deadline = clock.perf() + mv["timeout"]
    factor = 1.0        # screen pixels the picture moves per pixel of mouse movement asked
    measured = False
    lost = 0
    last = None         # (the move asked for, where the target was before it: mx, my, dx, dy)
    reach = 0.0         # how far the picture may have moved since we last saw the target
    while not stop.is_set() and clock.perf() < deadline:
        if relocate:
            # look in a window that matches the last movement; if that misses, look everywhere
            found = relocate(x, y, reach * 1.6 + 60) if lost == 0 else relocate(x, y, _Run.FULL)
            if found:
                x, y, w, h = found
                lost = 0
            else:
                lost += 1
                if lost > LOST_LIMIT:
                    if report:
                        report.progress(warn="Lost sight of the target while moving the mouse. "
                                             "Try a smaller step, or a slower game camera.")
                    return x, y, False
                clock.wait_or_stop(stop, 0.02)
                continue
        if mv["ref"] == "mouse":
            rx, ry = io.position()
        elif mv["ref"] == "custom":
            rx, ry = mv["ref_xy"]
        else:
            rx, ry = center
        dx, dy = x - rx, y - ry
        dist = math.hypot(dx, dy)
        if last is not None:
            # the picture moves against the mouse. Measured along the move, so it also says
            # how much too far it went when it jumped over the target (a fast game camera).
            seen = _factor(last[:2], last[2] - dx, last[3] - dy)
            if seen is not None:
                factor = seen if not measured else factor * 0.6 + seen * 0.4
                measured = True
        if dist <= mv["touch"] or (abs(dx) <= w / 2 and abs(dy) <= h / 2):
            return x, y, True
        # how far the picture should move now, then how much mouse movement that needs
        picture = dist if measured else min(dist, FIRST_STEP_PX)
        # Step is a hard limit on one movement; Gain is a manual multiplier on top of
        # the amount this works out by itself.
        ask = min(mv["step"], picture / factor * mv["gain"],
                  dist * 1.25 / factor)   # never aim far past the target, even with a high Gain
        mx, my = round(dx / dist * ask), round(dy / dist * ask)
        if mx == 0 and my == 0:  # never stall on a rounding error
            if abs(dx) >= abs(dy):
                mx = 1 if dx > 0 else -1
            else:
                my = 1 if dy > 0 else -1
        last = (mx, my, dx, dy)
        reach = math.hypot(mx, my) * max(1.0, factor)
        io.move_by(mx, my, raw=True)
        clock.wait_or_stop(stop, 0.004)
    return x, y, False


class _Run:
    def __init__(self, cfg, stop, io, report, grabber):
        self.cfg, self.stop, self.io, self.report, self.grab = cfg, stop, io, report, grabber
        self.box = cfg["box"] or (grabber.screen_box() if hasattr(grabber, "screen_box") else grabber.main_box())
        main = grabber.main_box()  # the crosshair of an FPS game is at the centre of the main screen
        self.center = (main["left"] + main["width"] // 2, main["top"] + main["height"] // 2)

    def search(self, shot):
        cfg = self.cfg
        if cfg["mode"] == "image":
            return vision.find_image(shot, cfg["variants"], cfg["accuracy"], self.stop)
        if cfg["mode"] == "text":
            return self.find_text(shot)
        return vision.find_pixel(shot, cfg["bgr"], cfg["tol"])

    def find_text(self, shot):
        """V2.5.0: Windows' own text reader (core/ocr.py). (x, y, score, w, h) like the others, or None."""
        from .. import ocr, winutil
        b = self.box
        ignore = [(l - b["left"], t - b["top"], r - b["left"], bt - b["top"]) for l, t, r, bt in winutil.own_boxes()]
        hit = ocr.find(ocr.read(shot, ignore), self.cfg["text"])
        if hit is None:
            return None
        cx, cy = hit.center
        return cx, cy, hit.score, hit.w, hit.h

    FULL = object()  # pass as `radius` to search the whole area

    def relocate(self, x, y, radius=120):
        """Quick re-scan around (x, y), because the target may be moving.

        `radius` is how far it may have moved since we last saw it (120 px by default, as
        in v1.3.0); `_Run.FULL` searches the whole area. Returns its new (x, y, w, h), or
        None if it is not seen there any more.
        """
        cfg, box = self.cfg, self.box
        if radius is _Run.FULL:
            shot = self.grab.grab(box)
            hit = self.search(shot)
            return None if hit is None else (box["left"] + hit[0], box["top"] + hit[1], hit[3], hit[4])
        pad = int(max(40, radius))
        if cfg["mode"] == "image":
            w = max(v[0].shape[1] for v in cfg["variants"]) + 2 * pad
            h = max(v[0].shape[0] for v in cfg["variants"]) + 2 * pad
        else:
            w = h = 2 * pad + 40
        w, h = min(w, box["width"]), min(h, box["height"])
        left = int(min(max(x - w // 2, box["left"]), box["left"] + box["width"] - w))
        top = int(min(max(y - h // 2, box["top"]), box["top"] + box["height"] - h))
        shot = self.grab.grab({"left": left, "top": top, "width": w, "height": h})
        hit = self.search(shot)
        return None if hit is None else (left + hit[0], top + hit[1], hit[3], hit[4])

    def go_to(self, x, y, w, h, use_relocate):
        """Bring the mouse to the target. Returns (x, y, reached)."""
        mv = self.cfg["move"]
        relocate = self.relocate if use_relocate and self.cfg["mode"] != "text" else None     # (a text does not run away)
        if mv["mode"] == "pixels":
            x, y, ok = move_until_touch(self.io, (x, y, w, h), relocate, self.stop, mv, self.center,
                                        self.report)
            return x, y, ok
        if mv["mode"] == "smooth":
            return glide(self.io, x, y, relocate, mv["speed"], self.stop)
        x, y = teleport(self.io, x, y, relocate)
        return x, y, True

    def warn(self, text):
        self.report.progress(warn=text)

    def actions(self, fx, fy, fw, fh):
        cfg, io, stop = self.cfg, self.io, self.stop
        hold = cfg["click_hold"]
        hint = {"pixels": "try a bigger step, a higher gain or a longer timeout",
                "smooth": "try another speed, or Teleport", "teleport": ""}[cfg["move"]["mode"]]
        for kind, p in cfg["actions"]:
            if stop.is_set():
                return
            if kind == A_KEY:
                io.press_combo(p, 0.05, stop)
            elif kind == A_TYPE:
                io.type_text(p, stop=stop)
            elif kind == A_MOVE_FOUND:
                fx, fy, ok = self.go_to(fx, fy, fw, fh, True)
                if not ok:
                    self.warn("The mouse could not reach the target (" + hint + ").")
            elif kind == A_MOVE_XY:
                ok = self.go_to(p[0], p[1], 1, 1, False)[2]
                if not ok:
                    self.warn("The mouse could not reach X,Y (" + hint + ").")
            elif kind in (A_LCLICK_FOUND, A_RCLICK_FOUND):
                fx, fy, ok = self.go_to(fx, fy, fw, fh, True)
                if ok:
                    io.click("left" if kind == A_LCLICK_FOUND else "right", hold, stop)
                else:
                    self.warn("The mouse could not reach the target, click skipped (" + hint + ").")
            elif kind in (A_LCLICK_HERE, A_RCLICK_HERE):
                io.click("left" if kind == A_LCLICK_HERE else "right", hold, stop)
            elif kind == A_WAIT:
                clock.wait_or_stop(stop, p / 1000.0)
            elif kind == A_BEEP:
                try:
                    import winsound
                    winsound.Beep(1000, 150)
                except Exception:
                    pass


def run_finder(cfg: dict, stop, io, report, grabber=None) -> dict:
    """cfg: mode ('image' | 'pixel' | 'text'), gap (s), box (dict or None for the main screen),
    accuracy + variants (image) or bgr + tol (pixel) or text (text), actions [(kind, value)],
    stop_after, click_hold (s), move {mode, speed, step, gain, touch, timeout, ref, ref_xy},
    minimize."""
    own = grabber is None
    grabber = grabber or vision.ScreenGrabber()
    if own:
        grabber.__enter__()
    try:
        if cfg["mode"] == "image" and cfg.get("variants") is None:
            # Building every size x rotation copy can take a while: done here, on the
            # worker, so the window never freezes when Screen Finder starts.
            report.progress(preparing=True)
            spec = cfg["image_spec"]
            cfg = dict(cfg, variants=vision.make_variants(
                spec["bgr"], spec["alpha"], spec["scales"], spec["angles"],
                spec["max_w"], spec["max_h"]))
            report.progress(preparing=False)
        run = _Run(cfg, stop, io, report, grabber)
        if cfg["minimize"]:
            clock.wait_or_stop(stop, 0.4)  # let the window finish minimizing
        previous, found_before = None, False
        checks = 0
        while not stop.is_set():
            t0 = clock.perf()
            shot = grabber.grab(run.box)
            if (previous is not None and not found_before and shot.shape == previous.shape
                    and vision.np.array_equal(shot, previous)):
                hit = None  # the screen did not change since the last (empty) check: skip the search
            else:
                hit = run.search(shot)
            previous, found_before = shot, hit is not None
            checks += 1
            if hit:
                fx, fy = run.box["left"] + hit[0], run.box["top"] + hit[1]
                report.progress(found=(fx, fy), warn=None, check_ms=(clock.perf() - t0) * 1000)
                run.actions(fx, fy, hit[3], hit[4])
                if cfg["stop_after"]:
                    return {"found": (fx, fy), "checks": checks}
                previous = None  # the actions probably changed the screen
            else:
                report.progress(found=None, check_ms=(clock.perf() - t0) * 1000)
            clock.wait_or_stop(stop, cfg["gap"])
        return {"found": None, "checks": checks}
    finally:
        if own:
            grabber.__exit__(None, None, None)
        io.release_all()
