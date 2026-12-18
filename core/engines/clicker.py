"""AutoClicker engine: pure logic, no windows. `io` is a core.inputs.Inputs (or a fake)."""
from __future__ import annotations

import math
import random

from .. import clock

DOUBLE_CLICK_GAP = 0.015  # default seconds between the clicks of a double / triple click (cfg "multi_gap_ms")


def offset(rng, radius: float) -> tuple:
    """A random point inside a circle of `radius` pixels."""
    if radius <= 0:
        return 0, 0
    angle = rng.uniform(0, 2 * math.pi)
    dist = radius * math.sqrt(rng.random())
    return round(dist * math.cos(angle)), round(dist * math.sin(angle))


def vary(rng, interval_ms: float, percent: float) -> float:
    if percent <= 0:
        return interval_ms
    return max(1.0, interval_ms * (1 + rng.uniform(-percent, percent) / 100.0))


def steps(cfg):
    """Endless list of (position or None, button, interval in ms)."""
    mode = cfg["position"]
    if mode == "points":
        while True:
            for point in cfg["points"]:
                for _ in range(point["count"]):
                    yield (point["x"], point["y"]), point["button"], point["interval_ms"]
    elif mode == "fixed":
        while True:
            yield tuple(cfg["spot"]), cfg["button"], cfg["interval_ms"]
    else:
        while True:
            yield None, cfg["button"], cfg["interval_ms"]


def click_round(io, button: str, hold: float, stop, both=None):
    """One click of `button`. "both" = Left + Right: together (pressed at the same time) or
    one after another (both = {"together", "first", "gap_ms"}). False = nothing was clicked
    (the mouse is over the app's own window)."""
    if button != "both":
        return io.click(button, hold, stop)
    both = both or {}
    first = both.get("first", "left")
    second = "right" if first == "left" else "left"
    if both.get("together", True):
        if io.button_down(first) is False:
            return False
        try:
            io.button_down(second)
            if hold > 0:
                clock.wait_or_stop(stop, hold)
        finally:
            io.button_up(second)
            io.button_up(first)
        return True
    if io.click(first, hold, stop) is False:
        return False
    if both.get("gap_ms", 0) > 0 and clock.wait_or_stop(stop, both["gap_ms"] / 1000.0):
        return True
    io.click(second, hold, stop)
    return True


def countdown(seconds: int, stop, report) -> bool:
    """Count down before starting. Returns True if stopped during the countdown."""
    for left in range(int(seconds), 0, -1):
        report.progress(countdown=left)
        if clock.wait_or_stop(stop, 1.0):
            return True
    report.progress(countdown=0)
    return stop.is_set()


def wait_for_gate(gate, stop, report, deadline, waited: float) -> float:
    """AFK mode: the window it works in is not in front. Waits until it is (or until the run
    ends). Returns how long it has waited in all, in seconds."""
    if gate():
        return waited
    t0 = clock.perf()
    report.progress(waiting=True, waited=waited)
    while not stop.is_set() and not gate() and not (deadline and clock.perf() >= deadline):
        if clock.wait_or_stop(stop, 0.1):
            break
        report.pump()                # (the status "Waiting ..." may still be held back)
    waited += clock.perf() - t0
    report.progress(waiting=False, waited=waited)
    return waited


def run_clicker(cfg: dict, stop, io, report, rng=None) -> dict:
    rng = rng or random.Random()
    clicks = 0
    skipped = 0  # clicks not made because the mouse was over AutoKit itself
    waited = 0.0  # seconds that the window of the AFK mode was not in front
    gate = cfg.get("gate")
    started = clock.perf()
    try:
        if cfg["start_delay"] > 0 and countdown(cfg["start_delay"], stop, report):
            return {"clicks": 0, "skipped": 0, "elapsed": 0.0}
        started = clock.perf()
        deadline = started + cfg["max_runtime"] if cfg["max_runtime"] > 0 else None
        repeat = cfg["repeat"]
        burst = cfg.get("burst")
        hold = cfg["hold_ms"] / 1000.0
        gap = cfg.get("multi_gap_ms", DOUBLE_CLICK_GAP * 1000) / 1000.0
        # The interval counts from the END of a double / triple click (or of a held click):
        # the next click waits the full interval after the last button was let go. A plain
        # quick click counts from its start, so fast rates stay exact.
        both = cfg.get("both")
        from_end = cfg["click_type"] > 1 or hold > 0 or (cfg.get("button") == "both" and not (both or {}).get("together", True))
        for pos, button, interval_ms in steps(cfg):
            if stop.is_set() or (deadline and clock.perf() >= deadline):
                break
            if repeat is not None and clicks >= repeat:
                break
            if gate is not None:
                waited = wait_for_gate(gate, stop, report, deadline, waited)
                if stop.is_set() or (deadline and clock.perf() >= deadline):
                    break
            t0 = clock.perf()
            home = None
            if pos is not None:
                dx, dy = offset(rng, cfg["offset_px"])
                io.move_to(pos[0] + dx, pos[1] + dy)
            elif cfg["offset_px"] > 0:
                # Current position: click a little off the cursor, then put it back,
                # so the cursor does not slowly wander away.
                home = io.position()
                dx, dy = offset(rng, cfg["offset_px"])
                io.move_to(home[0] + dx, home[1] + dy)
            made = True
            for i in range(cfg["click_type"]):
                if click_round(io, button, hold, stop, both) is False:
                    made = False
                    break
                if i < cfg["click_type"] - 1 and gap > 0 and clock.wait_or_stop(stop, gap):
                    break
            if home is not None:
                io.move_to(*home)
            if made:
                clicks += 1
                report.progress(clicks=clicks)
            else:
                skipped += 1
                report.progress(skipped=skipped)
            if repeat is not None and clicks >= repeat:
                break
            wait = vary(rng, interval_ms, cfg["variation_pct"]) / 1000.0
            if burst and made and clicks % burst["clicks"] == 0:
                wait = max(wait, burst["pause_ms"] / 1000.0)
            if from_end:
                t0 = clock.perf()           # the clicks are over: the interval starts now
            if clock.wait_or_stop(stop, wait - (clock.perf() - t0)):
                break
        return {"clicks": clicks, "skipped": skipped, "waited": waited, "elapsed": clock.perf() - started}
    finally:
        io.release_all()
