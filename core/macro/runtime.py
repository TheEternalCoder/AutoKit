"""Runs a macro.

The statements are compiled ONCE into small Python functions (closures). While the macro
runs, the text is never read again: each line is one function call, plus a cheap check
of the Stop flag, so even a tight loop stops at once when you press Esc.
"""
from __future__ import annotations

import logging
import math
import random
import sys
import threading

from .. import clock
from .commands import BUILTINS, COMMANDS, convert
from .parser import (AlwaysBlock, AlwaysValue, Assign, Between, Binary, Break, Call, CallStmt, Const, Continue,
                     Function, If, Lock, Logic, Loop, Not, Prop, RangeExpr, Repeat, Return, StopStmt, Together, Unary,
                     Var, While)
from .values import MacroError, Position, Range, Spot, fmt, is_number, kind_of
from .debug import Debugger, TestDesk, TestInputs

log = logging.getLogger(__name__)
REPORT_EVERY = 0.25  # seconds between "which line is running" updates


class StopMacro(Exception):
    """The macro must end (Stop pressed, or the `stop` command)."""


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value):
        self.value = value


_NO_VALUE = object()          # what a function gives back when it has no return value
MAX_DEPTH = 200               # functions calling functions (or themselves): this deep at most
PY_DEPTH = 10_000             # what Python itself needs for that (each level is a few calls)


MIN_ALWAYS_MS = 10       # the fastest an always part may check


class _Background:
    """Everything the background parts of ONE run share: their own stop flag (set when the
    run ends), their threads, the first error, `lock:` and the interrupt hand-over."""

    def __init__(self):
        self.stop = threading.Event()
        self.threads: dict = {}
        self.failure = None
        self.main_done = False
        self.stopped_by_line = False     # a `stop` line in a background part ended the macro
        self.lock_depth = 0
        self.cv = threading.Condition()
        self.pause = threading.Event()   # an interrupting part wants the main code to wait
        self.want = 0                    # interrupt requests made so far
        self.parked_for = 0              # the request the main code is waiting for
        self.turn = threading.Lock()     # one interrupting part at a time


class _Either:
    """The stop flag of a background part: the macro's Stop, or the end of its run."""

    def __init__(self, main):
        self.main = main

    def is_set(self) -> bool:
        return self.main.stop.is_set() or self.main.bg.stop.is_set()

    def wait(self, timeout=None) -> bool:
        end = None if timeout is None else clock.perf() + timeout
        while True:
            if self.is_set():
                return True
            left = 0.05 if end is None else min(0.05, end - clock.perf())
            if left <= 0:
                return self.is_set()
            self.main.bg.stop.wait(left)


class _ChildReport:
    """What a background part may report: log lines, notices and warnings (not "running
    line N": the status shows the main code)."""

    def __init__(self, report):
        self.report = report

    def progress(self, **data) -> None:
        if data.get("warn"):
            self.report.progress(warn=data["warn"])

    def log(self, line, text) -> None:
        logger = getattr(self.report, "log", None)
        if logger:
            logger(line, text)

    def notify(self, text) -> None:
        notifier = getattr(self.report, "notify", None)
        if notifier:
            notifier(text)

    def pump(self, force=False) -> None:
        pump = getattr(self.report, "pump", None)
        if pump:
            pump(force=force)


class Runtime:
    """What the running macro can reach: inputs, the Stop flag, variables, the log."""

    def __init__(self, io, stop, report, screen=(1920, 1080), rng=None, images=None, screen_io=None, desk=None,
                 debug=None):
        self.io, self.stop, self.report = io, stop, report
        self.debug = debug if debug is not None else Debugger()   # Pause / Next line
        if desk is None:
            from ..winutil import Desktop
            desk = Desktop()
        self.desk = desk                # windows and the clipboard
        self.main = self                # background parts point at the main runtime
        self.bg = _Background()         # made new for every run
        self.interruptible = False      # the macro has always(..., interrupt) parts
        self.functions: dict = {}       # name -> Function (the macro's own functions)
        self.compiled_functions: dict = {}  # name -> compiled body, for THIS runtime
        self.frame: dict | None = None  # the values of the function that runs now (its own names)
        self.depth = 0
        self.images = images or {}      # Image Library: lower-case name / id -> (name, file)
        self.picture_cache: dict = {}   # pictures prepared for searching, once per run
        if screen_io is None:
            from .screen import Screen
            screen_io = Screen()
        self.screen_io = screen_io
        self.screen = screen
        self.rng = rng or random.Random()
        self.vars: dict = {}
        self.names: dict = {}       # lower-case name -> spelling, for messages
        self.line = 0
        self.run_number = 1
        self.runs_total = None      # None = loop forever
        self._last_report = 0.0
        self._ticks = 0
        self._warned: set = set()
        self.now = clock.perf
        self.app = None                 # the app link: Timing and Detector commands (Stage 11)

    def child(self, stop=None) -> "Runtime":
        """A runtime for a background part ("always") or a together: line (with its `stop`), on
        its own thread. It shares the variables, inputs and pictures; it has its own current
        line and its own functions' values."""
        main = self.main
        c = Runtime(self.io, stop or _Either(main), _ChildReport(main.report),
                    self.screen, self.rng, self.images, self.screen_io, self.desk, main.debug)
        c.vars, c.names, c.picture_cache, c.main = main.vars, main.names, main.picture_cache, main
        c.functions = main.functions
        c.app = main.app
        return c

    # -- background parts ------------------------------------------------------------------
    def start_part(self, key, target, line: int) -> None:
        """Start a background thread (once: reaching the line again does nothing)."""
        bg = self.main.bg
        old = bg.threads.get(key)
        if old is not None and old.is_alive():
            return
        main = self.main

        def run():
            try:
                target()
            except StopMacro:
                if not (main.stop.is_set() or bg.stop.is_set()):
                    bg.stopped_by_line = True
                    main.stop.set()          # a `stop` line in a background part stops the macro
            except (_Break, _Continue):
                self._fail(bg, MacroError(line, "'break' and 'continue' can only be used inside a loop."))
            except MacroError as exc:
                self._fail(bg, exc)
            except Exception as exc:
                self._fail(bg, MacroError(line, f"A background part failed: {exc}"))
            finally:
                main.screen_io.close()       # this thread's screen reader
        t = threading.Thread(target=run, name=f"macro-line-{line}", daemon=True)
        bg.threads[key] = t
        t.start()

    def _fail(self, bg, exc) -> None:
        if bg.failure is None:
            bg.failure = exc
        self.main.stop.set()

    def end_background(self) -> None:
        bg = self.bg
        bg.main_done = True
        bg.stop.set()
        with bg.cv:
            bg.pause.clear()
            bg.cv.notify_all()
        for t in list(bg.threads.values()):
            t.join(2.0)

    def wait_unlocked(self) -> None:
        """A background part waits while the main code is inside a lock: block."""
        bg = self.main.bg
        with bg.cv:
            while bg.lock_depth and not self.stop.is_set():
                bg.cv.wait(0.05)
        if self.stop.is_set():
            raise StopMacro

    def interrupt(self, body) -> None:
        """Run `body` while the main code waits at the start of its next line (or in a Wait)."""
        bg = self.main.bg
        with bg.turn:
            self.wait_unlocked()
            with bg.cv:
                bg.want += 1
                ticket = bg.want
                bg.pause.set()
                while bg.parked_for != ticket and not bg.main_done and not self.stop.is_set():
                    bg.cv.wait(0.02)
            try:
                if self.stop.is_set():
                    raise StopMacro
                Compiler.run_block(body)
            finally:
                with bg.cv:
                    bg.pause.clear()
                    bg.cv.notify_all()

    def park(self) -> None:
        """The main code: wait here while an interrupting part runs (not inside a lock)."""
        bg = self.bg
        with bg.cv:
            if bg.lock_depth:
                return
            while bg.pause.is_set():
                bg.parked_for = bg.want
                bg.cv.notify_all()
                bg.cv.wait(0.05)
                if self.stop.is_set():
                    raise StopMacro

    # -- called by the compiled code ----------------------------------------------------
    def check_stop(self) -> None:
        if self.stop.is_set():
            raise StopMacro

    def tick(self) -> None:
        """Called once per loop turn: sends "running line N" now and then."""
        self._ticks += 1
        if self._ticks & 63 == 0:
            now = clock.perf()
            if now - self._last_report >= REPORT_EVERY:
                self._last_report = now
                self.report.progress(line=self.line, run=self.run_number)

    def wait(self, ms) -> None:
        self.tick_report()
        flush = getattr(self.io, "flush", None)
        if flush:
            flush()               # test mode: write the last move before waiting
        pump = getattr(self.report, "pump", None)
        if pump:
            pump(force=ms >= 50)  # a longer wait: show the log lines now, not after it
        debug = self.debug
        interruptible = self.interruptible and self.main is self
        if ms <= 100 and not interruptible:
            if clock.wait_or_stop(self.stop, ms / 1000.0):
                raise StopMacro
            if debug.active:
                debug.hold(self)
            return
        # a longer wait: look every 50 ms for Pause (and for an interrupting always part)
        end = clock.perf() + ms / 1000.0
        stepped = False
        while True:
            left = end - clock.perf()
            if left <= 0:
                return
            if clock.wait_or_stop(self.stop, min(left, 0.05)):
                raise StopMacro
            if debug.active and not stepped:
                paused_at = clock.perf()
                stepped = debug.hold(self) == "step"     # Next line: finish this Wait first
                end += clock.perf() - paused_at          # the paused time does not count
            if interruptible and self.bg.pause.is_set():
                self.park()

    def tick_report(self) -> None:
        now = clock.perf()
        if now - self._last_report >= REPORT_EVERY:
            self._last_report = now
            self.report.progress(line=self.line, run=self.run_number)

    def truth(self, value, where: str) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, Spot):     # if Found:  (a search that found something)
            return True
        raise MacroError(self.line, f"{where} needs true or false, but got {kind_of(value)} "
                                    f"({fmt(value)}). Compare it, like: if X > 5:")

    def warn_once(self, key: str, text: str) -> None:
        """A warning shown once per run (not for every click)."""
        if key not in self._warned:
            self._warned.add(key)
            self.report.progress(warn=text)

    def log(self, text: str) -> None:
        flush = getattr(self.io, "flush", None)
        if flush:
            flush()               # test mode: the last move comes first
        logger = getattr(self.report, "log", None)
        if logger:
            logger(self.line, text)

    def notify(self, text: str) -> None:
        notifier = getattr(self.report, "notify", None)
        if notifier:
            notifier(text)

    # -- mouse movement -------------------------------------------------------------------
    def move_to(self, pos: Position, speed) -> None:
        self.tick_report()
        if speed <= 0:
            self.io.move_to(pos.x, pos.y)
            return
        try:
            # real (relative) mouse movement, so games that ignore a jump still see it
            self._glide(pos, float(speed))
        except OSError:  # not Windows: move in small jumps instead
            self._glide_jumps(pos, float(speed))
        self.check_stop()
        if self.io.position() != (pos.x, pos.y):
            self.io.move_to(pos.x, pos.y)  # the last pixel or two (and Windows mouse acceleration)

    def _glide(self, pos: Position, speed: float) -> None:
        """Glide with relative moves at `speed` px/s. It steers by the REAL cursor position,
        so Windows mouse acceleration cannot make it miss; slow speeds stay slow."""
        io, stop = self.io, self.stop
        x0, y0 = io.position()
        started = last = clock.perf()
        limit = 1.0 + 2.5 * math.hypot(pos.x - x0, pos.y - y0) / speed
        while True:
            if stop.is_set():
                raise StopMacro
            now = clock.perf()
            if now - started > limit:
                return
            cx, cy = io.position()
            dx, dy = pos.x - cx, pos.y - cy
            dist = math.hypot(dx, dy)
            if dist <= 1.5:
                return
            step = min(dist, speed * min(now - last, 0.05))
            if step >= 1.0:
                mx, my = round(dx / dist * step), round(dy / dist * step)
                if mx or my:
                    io.move_by(mx, my, raw=True)
                    last = now
            if clock.wait_or_stop(stop, 0.004):
                raise StopMacro

    def _glide_jumps(self, pos: Position, speed: float) -> bool:
        x0, y0 = self.io.position()
        dist = math.hypot(pos.x - x0, pos.y - y0)
        steps = max(1, int(dist / max(1.0, speed * 0.004)))
        for i in range(1, steps + 1):
            self.io.move_to(round(x0 + (pos.x - x0) * i / steps), round(y0 + (pos.y - y0) * i / steps))
            if clock.wait_or_stop(self.stop, 0.004):
                raise StopMacro
        return True

    def move_raw(self, offset: Position, speed) -> None:
        """Relative raw movement (what FPS games read), spread over time at `speed`."""
        self.tick_report()
        dist = math.hypot(offset.x, offset.y)
        if speed <= 0 or dist <= 0:
            self.io.move_by(offset.x, offset.y, raw=True)
            return
        steps = max(1, math.ceil(dist / max(1.0, speed * 0.004)))
        sent_x = sent_y = 0
        for i in range(1, steps + 1):
            tx, ty = round(offset.x * i / steps), round(offset.y * i / steps)
            if tx != sent_x or ty != sent_y:
                self.io.move_by(tx - sent_x, ty - sent_y, raw=True)
                sent_x, sent_y = tx, ty
            if i < steps and clock.wait_or_stop(self.stop, 0.004):
                raise StopMacro


# ============================================================================== compiling
class Compiler:
    def __init__(self, rt: Runtime, main: bool = True, own=frozenset()):
        self.rt = rt
        self.main = main      # the main code (not a background part or a together: line)
        self.own = own        # inside a function: the names of its values (see _user_call)

    # -- statements -----------------------------------------------------------------------
    def block(self, stmts) -> list:
        return [self.stmt(s) for s in stmts if not isinstance(s, Function)]   # functions are not run where they stand

    def stmt(self, s):
        rt = self.rt
        stop_is_set = rt.stop.is_set
        debug = rt.debug
        line = s.line
        action = self._action(s)
        if self.main and rt.interruptible:
            def run_interruptible():
                rt.line = line
                if stop_is_set():
                    raise StopMacro
                if rt.bg.pause.is_set():
                    rt.park()              # an always(..., interrupt) part runs first
                    rt.line = line
                if debug.active:
                    debug.hold(rt)         # Pause / Next line
                action()
            return run_interruptible

        def run():
            rt.line = line
            if stop_is_set():
                raise StopMacro
            if debug.active:
                debug.hold(rt)             # Pause / Next line
            action()
        return run

    @staticmethod
    def run_block(fns) -> None:
        for fn in fns:
            fn()

    def _action(self, s):
        rt = self.rt
        if isinstance(s, Assign) and isinstance(s.expr, AlwaysValue):
            return self._always_value(s)
        if isinstance(s, AlwaysBlock):
            return self._always_block(s)
        if isinstance(s, Together):
            return self._together(s)
        if isinstance(s, Lock):
            fns = self.block(s.body)
            run_block = self.run_block

            def run_lock():
                bg = rt.main.bg
                with bg.cv:
                    bg.lock_depth += 1
                try:
                    run_block(fns)
                finally:
                    with bg.cv:
                        bg.lock_depth -= 1
                        bg.cv.notify_all()
            return run_lock
        if isinstance(s, Assign):
            value = self.expr(s.expr)
            key = s.name
            rt.names.setdefault(key, s.spelled)
            variables = rt.vars
            if key in self.own:
                def assign_own():
                    rt.frame[key] = value()
                return assign_own

            def assign():
                variables[key] = value()
            return assign
        if isinstance(s, CallStmt):
            return self.call(s.call, as_statement=True)
        if isinstance(s, If):
            branches = [(self.cond(c, "if"), self.block(body)) for _line, c, body in s.branches]
            else_fns = self.block(s.else_body) if s.else_body is not None else None
            run_block = self.run_block

            def run_if():
                for test, fns in branches:
                    if test():
                        run_block(fns)
                        return
                if else_fns is not None:
                    run_block(else_fns)
            return run_if
        if isinstance(s, Repeat):
            count = self.expr(s.count)
            fns = self.block(s.body)
            return self._loop(fns, count=count, line=s.line)
        if isinstance(s, While):
            return self._loop(self.block(s.body), cond=self.cond(s.cond, "while"))
        if isinstance(s, Loop):
            return self._loop(self.block(s.body))
        if isinstance(s, Break):
            def do_break():
                raise _Break
            return do_break
        if isinstance(s, Continue):
            def do_continue():
                raise _Continue
            return do_continue
        if isinstance(s, StopStmt):
            def do_stop():
                raise StopMacro
            return do_stop
        if isinstance(s, Return):
            value = self.expr(s.expr) if s.expr is not None else (lambda: _NO_VALUE)

            def do_return():
                raise _Return(value())
            return do_return
        raise AssertionError(type(s))

    # -- background parts --------------------------------------------------------------------
    def _interval(self, e, line: int):
        get = self.expr(e)

        def ms():
            v = get()
            if not is_number(v) or v < MIN_ALWAYS_MS:
                raise MacroError(line, f"always needs a time of at least {MIN_ALWAYS_MS} ms, not {fmt(v)}.")
            return v / 1000.0
        return ms

    def _always_value(self, s):
        """X = Always(200).SearchForImage(...): a value at once, then kept up to date."""
        rt = self.rt
        first = self.expr(s.expr.call)
        child = rt.child()
        again = Compiler(child, main=False, own=self.own).expr(s.expr.call)
        interval = self._interval(s.expr.interval, s.line)
        key, name, line = id(s), s.name, s.line
        rt.names.setdefault(name, s.spelled)
        variables = rt.vars

        def start():
            frame = rt.frame
            where = frame if name in self.own else variables
            where[name] = first()
            gap = interval()

            def keep_up():
                child.line, child.frame = line, frame
                while not child.stop.wait(gap):
                    where[name] = again()
            rt.start_part(key, keep_up, line)
        return start

    def _always_block(self, s):
        """always(50).if Cond: ... end - checked in the background while the macro runs."""
        rt = self.rt
        child = rt.child()
        comp = Compiler(child, main=False, own=self.own)
        cond = comp.cond(s.cond, "always ... if") if s.cond is not None else None
        body = comp.block(s.body)
        interval = self._interval(s.interval, s.line)
        key, line, once, interrupt = id(s), s.line, s.once, s.interrupt
        run_block = self.run_block

        def start():
            gap = interval()
            frame = rt.frame

            def watch():
                child.frame = frame
                while True:
                    child.line = line
                    if child.stop.is_set():
                        return
                    if cond is None or cond():
                        if interrupt:
                            child.interrupt(body)
                        else:
                            child.wait_unlocked()
                            run_block(body)
                        if once:
                            return
                    if child.stop.wait(gap):
                        return
            rt.start_part(key, watch, line)
        return start

    def _together(self, s):
        """Every line inside starts at the same time; the block ends when all have ended. An
        error in one line (or a `stop`) ends the others at once."""
        rt = self.rt
        branches = []
        group = clock.LinkedStop(rt.stop)
        for stmt in s.body:
            child = rt.child(group)
            branches.append((child, Compiler(child, main=False, own=self.own).stmt(stmt)))
        line = s.line

        def run_together():
            errors: list = []
            group.clear()
            for child, _fn in branches:
                child.frame, child.depth = rt.frame, rt.depth

            def branch(child, fn):
                try:
                    fn()
                except (_Break, _Continue):
                    errors.append(MacroError(child.line, "'break' and 'continue' cannot leave a together: block."))
                    group.set()
                except BaseException as exc:
                    errors.append(exc)
                    group.set()
                finally:
                    child.screen_io.close()
            threads = [threading.Thread(target=branch, args=b, name=f"together-{line}", daemon=True) for b in branches]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            if errors:
                for exc in errors:
                    if isinstance(exc, MacroError):
                        raise exc
                raise errors[0] if isinstance(errors[0], StopMacro) else MacroError(line, f"together: {errors[0]}")
        return run_together

    def _loop(self, fns, count=None, cond=None, line=0):
        rt = self.rt
        run_block = self.run_block
        tick = rt.tick

        def turns():
            if count is None:
                while True:
                    yield
            n = count()
            if not is_number(n) or n < 0 or n != int(n):
                raise MacroError(line, f"repeat needs a whole number of times (0 or more), not {fmt(n)}.")
            for _ in range(int(n)):
                yield

        def run_loop():
            for _ in turns():
                if cond is not None and not cond():
                    return
                tick()
                try:
                    run_block(fns)
                except _Continue:
                    continue
                except _Break:
                    return
        return run_loop

    # -- expressions --------------------------------------------------------------------
    def cond(self, e, where: str):
        rt = self.rt
        value = self.expr(e)
        truth = rt.truth
        return lambda: truth(value(), where)

    def expr(self, e):
        rt = self.rt
        if isinstance(e, Const):
            v = e.value
            return lambda: v
        if isinstance(e, Var):
            key = e.name
            variables = rt.vars
            spelled = e.spelled
            if key in self.own:
                return lambda: rt.frame[key]

            def read():
                try:
                    return variables[key]
                except KeyError:
                    raise MacroError(rt.line, f"'{spelled}' has no value yet. Set it first, like: "
                                              f"{spelled} = 0") from None
            return read
        if isinstance(e, Prop):
            return self._prop(e)
        if isinstance(e, Call):
            return self.call(e, as_statement=False)
        if isinstance(e, Unary):
            inner = self.expr(e.operand)

            def negate():
                v = inner()
                if is_number(v):
                    return -v
                if isinstance(v, Position):
                    return Position(-v.x, -v.y)
                raise MacroError(rt.line, f"'-' cannot be used on {kind_of(v)}.")
            return negate
        if isinstance(e, Not):
            inner = self.expr(e.operand)
            truth = rt.truth
            return lambda: not truth(inner(), "not")
        if isinstance(e, Logic):
            left, right = self.expr(e.left), self.expr(e.right)
            truth = rt.truth
            if e.op == "and":
                return lambda: truth(left(), "and") and truth(right(), "and")
            return lambda: truth(left(), "or") or truth(right(), "or")
        if isinstance(e, Between):
            value, low, high = self.expr(e.value), self.expr(e.low), self.expr(e.high)

            def between():
                v, lo, hi = value(), low(), high()
                for x in (v, lo, hi):
                    if not is_number(x):
                        raise MacroError(rt.line, f"'between' works with numbers, not {kind_of(x)}.")
                return v in Range(lo, hi)
            return between
        if isinstance(e, RangeExpr):
            low, high = self.expr(e.low), self.expr(e.high)

            def make_range():
                lo, hi = low(), high()
                if not (is_number(lo) and is_number(hi)):
                    raise MacroError(rt.line, "'between' works with numbers.")
                return Range(lo, hi)
            return make_range
        if isinstance(e, Binary):
            return self._binary(e)
        raise AssertionError(type(e))

    def _prop(self, e):
        rt = self.rt
        if isinstance(e.obj, Var) and e.obj.name in BUILTINS:
            obj, name = e.obj.name, e.name
            if name not in BUILTINS[obj]:
                raise MacroError(0, f"{e.obj.spelled} has no '{e.spelled}'.")
            io = rt.io
            if obj == "window":
                desk = rt.desk
                return lambda: desk.active_title()
            if obj == "mouse":
                if name == "x":
                    return lambda: io.position()[0]
                if name == "y":
                    return lambda: io.position()[1]
                return lambda: Position(*io.position())
            if name == "width":
                return lambda: rt.screen[0]
            return lambda: rt.screen[1]
        target = self.expr(e.obj)
        name, spelled = e.name, e.spelled

        def read_prop():
            v = target()
            if isinstance(v, Position) and name in ("x", "y"):
                return v.x if name == "x" else v.y
            if v is False and name in ("x", "y"):
                raise MacroError(rt.line, f"Nothing was found (the value is false), so there is no .{spelled}. "
                                          "Check it first, like: if Found:")
            if hasattr(v, "r") and name in ("r", "g", "b"):
                return getattr(v, name)
            raise MacroError(rt.line, f"{kind_of(v).capitalize()} has no '.{spelled}'.")
        return read_prop

    def _binary(self, e):
        rt = self.rt
        left, right = self.expr(e.left), self.expr(e.right)
        op = e.op

        def fail(a, b, what):
            raise MacroError(rt.line, f"Cannot {what} {kind_of(a)} and {kind_of(b)} "
                                      f"({fmt(a)} {op} {fmt(b)}).")

        if op == "+":
            def add():
                a, b = left(), right()
                if is_number(a) and is_number(b):
                    return a + b
                if isinstance(a, str) or isinstance(b, str):
                    return fmt(a) + fmt(b)  # joining text: "Count: " + 5
                if isinstance(a, Position) and isinstance(b, Position):
                    return a + b
                fail(a, b, "add")
            return add
        if op == "-":
            def sub():
                a, b = left(), right()
                if is_number(a) and is_number(b):
                    return a - b
                if isinstance(a, Position) and isinstance(b, Position):
                    return a - b
                fail(a, b, "subtract")
            return sub
        if op in ("*", "/", "%"):
            def arith():
                a, b = left(), right()
                if not (is_number(a) and is_number(b)):
                    fail(a, b, {"*": "multiply", "/": "divide", "%": "take the remainder of"}[op])
                if op != "*" and b == 0:
                    raise MacroError(rt.line, "Division by zero.")
                try:
                    if op == "*":
                        out = a * b
                        if isinstance(out, int) and out.bit_length() > 4000:
                            raise OverflowError
                        return out
                    if op == "/":
                        q = a / b
                        return int(q) if q.is_integer() and isinstance(a, int) and isinstance(b, int) else q
                    return a % b
                except OverflowError:
                    raise MacroError(rt.line, f"The number gets too big ({op}).") from None
            return arith
        if op == "contains":
            def contains():
                a, b = left(), right()
                if not (isinstance(a, str) and isinstance(b, str)):
                    raise MacroError(rt.line, "'contains' works with text, like: "
                                              'if Title contains "Roblox":')
                return b.lower() in a.lower()
            return contains
        if op in ("=", "!="):
            want = op == "="

            def equal():
                a, b = left(), right()
                if isinstance(b, Range):
                    if not is_number(a):
                        raise MacroError(rt.line, "'between' works with numbers.")
                    return (a in b) == want
                if is_number(a) and is_number(b):
                    return (a == b) == want
                if isinstance(a, Position) and isinstance(b, Position):   # a found spot is a position too
                    return (a.x == b.x and a.y == b.y) == want
                if isinstance(a, bool) or isinstance(b, bool) or type(a) is not type(b):
                    return ((a is b) if isinstance(a, bool) and isinstance(b, bool) else False) == want
                return (a == b) == want
            return equal
        # < > <= >=
        compare = {"<": lambda a, b: a < b, ">": lambda a, b: a > b,
                   "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}[op]

        def order():
            a, b = left(), right()
            if not (is_number(a) and is_number(b)):
                raise MacroError(rt.line, f"'{op}' compares numbers, not {kind_of(a)} and {kind_of(b)}.")
            return compare(a, b)
        return order

    # -- calls --------------------------------------------------------------------------
    def _user_call(self, c: Call, as_statement: bool):
        """A call of one of the macro's own functions. Its values are names that exist only
        while it runs; all other variables are the macro's own (shared)."""
        rt = self.rt
        fn = rt.functions[c.name]
        getters = [self.expr(a) for a in c.args]
        params = [n for n, _ in fn.params]
        own = frozenset(params)
        name, spelled = c.name, fn.spelled
        main = self.main
        run_block = self.run_block
        for p, sp in fn.params:
            rt.names.setdefault(p, sp)

        def too_deep(line):
            return MacroError(line, f"{spelled} calls itself (or other functions) too deep: more than "
                                    f"{MAX_DEPTH} at once. Something must make it stop.")

        def run_function():
            body = rt.compiled_functions.get(name)
            if body is None:     # compiled the first time it is called (it may call itself)
                body = rt.compiled_functions[name] = Compiler(rt, main=main, own=own).block(fn.body)
            # Each call has its own values ("frame"), also when the main code and a background
            # part (or the function itself) call it at the same time.
            frame = {p: g() for p, g in zip(params, getters)}
            line = rt.line
            if rt.depth >= MAX_DEPTH:
                raise too_deep(line)
            before, rt.frame = rt.frame, frame
            rt.depth += 1
            result = _NO_VALUE
            try:
                run_block(body)
            except _Return as r:
                result = r.value
            except (_Break, _Continue):
                raise MacroError(rt.line, "'break' and 'continue' can only be used inside a loop.") from None
            except RecursionError:
                raise too_deep(line) from None
            finally:
                rt.depth -= 1
                rt.frame = before
                rt.line = line
            if result is _NO_VALUE and not as_statement:
                raise MacroError(line, f"{spelled} did not give back a value (no 'return' with a value ran).")
            return None if result is _NO_VALUE else result
        return run_function

    def call(self, c: Call, as_statement: bool):
        rt = self.rt
        if c.name in rt.functions:
            return self._user_call(c, as_statement)
        cmd = COMMANDS.get(c.name)
        if cmd is None:
            raise MacroError(0, f"Unknown command '{c.spelled}'.")  # the checker reports it first
        flags = {a.name for a in c.args if isinstance(a, Var) and a.name in cmd.flags}
        values = [a for a in c.args if not (isinstance(a, Var) and a.name in cmd.flags)]
        name = cmd.name
        impl = cmd.impl
        if cmd.variadic:
            getters = [self.expr(a) for a in values]

            def run_variadic():
                return impl(rt, {"values": [g() for g in getters]})
            return run_variadic
        plan = []  # (param, getter or None, is_lazy)
        for i, p in enumerate(cmd.params):
            if i < len(values):
                src = values[i]
            elif p.name.lower() in c.named:
                src = c.named[p.name.lower()]
            else:
                src = None
            if p.kind == "cond":
                plan.append((p, self.expr(src) if src is not None else None, True))
            else:
                plan.append((p, self.expr(src) if src is not None else None, False))
        flag_values = {f: (f in flags) for f in cmd.flags}

        def run_call():
            args = dict(flag_values)
            line = rt.line
            for p, getter, lazy in plan:
                if getter is None:
                    args[p.name] = p.default
                elif lazy:
                    args[p.name] = getter
                else:
                    args[p.name] = convert(p.kind, getter(), line, name, p.name)
            try:
                return impl(rt, args)
            except (MacroError, StopMacro, _Break, _Continue, RecursionError):
                raise
            except Exception as exc:  # a failure inside Windows/pynput: say which line
                raise MacroError(line, f"{name} failed: {exc}") from exc
        return run_call


# ============================================================================== running
def compile_program(source: str, rt: Runtime):
    """Check the macro, then turn it into functions. Raises MacroError on the first error."""
    from .checker import check_program, has_interrupts
    program, problems = check_program(source, rt.screen, tips=False)
    for problem in problems:
        if problem.level == "error":
            raise MacroError(problem.line, problem.text)
    rt.interruptible = has_interrupts(program.body)
    rt.functions = {s.name: s for s in program.body if isinstance(s, Function)}
    return Compiler(rt).block(program.body)


def run_macro(cfg: dict, stop, io, report, rng=None) -> dict:
    """cfg: source (text), repeat ("once" | "times" | "loop"), count (for "times"),
    screen ((width, height) of the main screen)."""
    debug = cfg.get("debug") or Debugger()
    desk = cfg.get("desk")
    if cfg.get("test"):
        # test mode: nothing real is clicked, pressed, typed or changed; the Log says what would be
        log_box = []
        io = TestInputs(io, lambda text: log_box[0].log(text))
        if desk is None:
            from ..winutil import Desktop
            desk = Desktop()
        desk = TestDesk(desk, lambda text: log_box[0].log(text), io)
    rt = Runtime(io, stop, report, cfg.get("screen", (1920, 1080)), rng, cfg.get("images"), cfg.get("screen_io"),
                 desk, debug)
    if cfg.get("test"):
        log_box.append(rt)
    app = cfg.get("app")
    if cfg.get("test"):
        from .appcmds import TestApp
        app = TestApp(app, lambda text: io._write(text))
    rt.app = app
    debug.rt = rt
    if sys.version_info >= (3, 11) and sys.getrecursionlimit() < PY_DEPTH:
        sys.setrecursionlimit(PY_DEPTH)      # (from 3.11 on a deep Python call needs no C stack)
    try:
        fns = compile_program(cfg["source"], rt)
    except BaseException:
        rt.screen_io.close()
        if app is not None:
            app.close()
        raise
    mode = cfg.get("repeat", "once")
    total = None if mode == "loop" else (cfg.get("count", 1) if mode == "times" else 1)
    rt.runs_total = total
    done = 0
    started = clock.perf()
    try:
        while total is None or done < total:
            rt.run_number = done + 1
            rt.vars.clear()  # every run starts fresh
            rt.frame, rt.depth = None, 0
            rt.bg = _Background()
            report.progress(line=1, run=rt.run_number, total=total)
            try:
                Compiler.run_block(fns)
            except (_Break, _Continue):
                raise MacroError(rt.line, "'break' and 'continue' can only be used inside a loop.")
            finally:
                rt.end_background()      # the always parts of this run end with it
            if rt.bg.failure is not None:
                raise rt.bg.failure
            done += 1
            if stop.is_set():
                break
    except StopMacro:
        if rt.bg.failure is not None:   # a background part failed: say why the macro stopped
            raise rt.bg.failure from None
        if rt.bg.stopped_by_line or not stop.is_set():
            done += 1                   # its own `stop` line: this run ended the way it was written
    except MacroError:
        raise
    except Exception as exc:            # not a mistake in the macro, but say where it happened
        log.exception("The macro failed")
        raise MacroError(rt.line, f"This line failed: {exc or type(exc).__name__}") from exc
    finally:
        io.release_all()
        rt.screen_io.close()
        if app is not None:
            try:
                app.close()
            except Exception:
                pass
    out = {"runs": done, "elapsed": clock.perf() - started, "line": rt.line}
    if cfg.get("test"):
        out["test_actions"] = io.actions
    return out
