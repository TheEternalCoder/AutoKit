"""AutoPress engine: presses keys (or key combos) over and over."""
from __future__ import annotations

import random

from .. import clock
from .clicker import countdown, vary, wait_for_gate


def key_steps(cfg: dict) -> list:
    """The keys of one round: [{combo, hold_ms, wait_ms}]. Old settings (one hold and one
    wait for every key) still work."""
    if cfg.get("steps"):
        return cfg["steps"]
    return [{"combo": c, "hold_ms": cfg.get("hold_ms", 30), "wait_ms": cfg.get("gap_ms", 20)} for c in cfg["combos"]]


def run_presser(cfg: dict, stop, io, report, rng=None) -> dict:
    """cfg: steps [{combo, hold_ms, wait_ms (after this key)}] (or combos + hold_ms + gap_ms),
    together (all keys as one combo), press_type (1-3 presses each time), multi_gap_ms (between
    those presses), interval_ms (after the round ENDS), variation_pct, burst {rounds, pause_ms},
    repeat (None = until stopped), max_runtime, start_delay."""
    rng = rng or random.Random()
    presses = 0
    waited = 0.0          # seconds that the window of the AFK mode was not in front
    gate = cfg.get("gate")
    try:
        if cfg["start_delay"] > 0 and countdown(cfg["start_delay"], stop, report):
            return {"presses": 0, "elapsed": 0.0}
        started = clock.perf()
        deadline = started + cfg["max_runtime"] if cfg["max_runtime"] > 0 else None
        steps = key_steps(cfg)
        times = max(1, int(cfg.get("press_type", 1)))
        mgap = cfg.get("multi_gap_ms", 15) / 1000.0
        burst = cfg.get("burst")
        # like the AutoClicker: when a round takes time (holds, several keys, double presses),
        # the interval starts after the round has ended
        from_end = times > 1 or len(steps) > 1 or any(st["hold_ms"] > 0 for st in steps)
        while not stop.is_set():
            if (deadline and clock.perf() >= deadline) or \
                    (cfg["repeat"] is not None and presses >= cfg["repeat"]):
                break
            if gate is not None:
                waited = wait_for_gate(gate, stop, report, deadline, waited)
                if stop.is_set() or (deadline and clock.perf() >= deadline):
                    break
            t0 = clock.perf()
            if cfg["together"]:
                hold = max(st["hold_ms"] for st in steps) / 1000.0
                for t in range(times):
                    io.press_combos([st["combo"] for st in steps], hold, stop)
                    if t < times - 1 and clock.wait_or_stop(stop, mgap):
                        break
            else:
                for i, st in enumerate(steps):
                    for t in range(times):
                        io.press_combo(st["combo"], st["hold_ms"] / 1000.0, stop)
                        if t < times - 1 and clock.wait_or_stop(stop, mgap):
                            break
                    if stop.is_set():
                        break
                    if i < len(steps) - 1 and st["wait_ms"] > 0 and clock.wait_or_stop(stop, st["wait_ms"] / 1000.0):
                        break
            if stop.is_set():
                break
            presses += 1
            report.progress(presses=presses)
            if cfg["repeat"] is not None and presses >= cfg["repeat"]:
                break
            wait = vary(rng, cfg["interval_ms"], cfg["variation_pct"]) / 1000.0
            if burst and presses % burst["rounds"] == 0:
                wait = max(wait, burst["pause_ms"] / 1000.0)
            if from_end:
                t0 = clock.perf()           # the round is over: the interval starts now
            if clock.wait_or_stop(stop, wait - (clock.perf() - t0)):
                break
        return {"presses": presses, "waited": waited, "elapsed": clock.perf() - started}
    finally:
        io.release_all()
