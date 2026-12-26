"""Finds mistakes BEFORE the macro runs, with the line number and a helpful message.

Errors stop the macro from starting. Warnings are things that will probably work, but
look like a mistake (a loop that never waits, a variable that is never used, ...).
"""
from __future__ import annotations

import difflib

from .commands import BUILTINS, COMMANDS, KIND_TEXT, LATER_COMMANDS, convert, is_param
from .parser import (AlwaysBlock, AlwaysValue, Assign, Between, Binary, Break, Call, CallStmt, Const, Continue,
                     Function, If, Lock, Logic, Loop, Not, Problem, Program, Prop, RangeExpr, Repeat, Return, StopStmt,
                     Together, Unary, Var, While, parse)
from .values import Color, MacroError, Position, is_number, kind_of

# what kind of value a command parameter accepts, by the kind of value we know we have
_ACCEPTS = {
    "number": {"number"}, "count": {"number"}, "time": {"number"}, "speed": {"number"},
    "byte": {"number"}, "text": {"text", "number"}, "position": {"position", "spot"},
    "offset": {"position", "spot"}, "button": {"text"}, "key": {"text"}, "image": {"text", "number"},
    "color": {"color", "text"},
}
_KIND_NAMES = {"number": "number", "text": "text", "position": "position", "color": "color",
               "bool": "true/false", "spot": "a found spot (or false)"}


def _suggest(word: str, choices) -> str:
    match = difflib.get_close_matches(word.lower(), list(choices), n=1, cutoff=0.6)
    return match[0] if match else ""


class _Checker:
    def __init__(self, program: Program, screen, images=None):
        self.program = program
        self.screen = screen
        self.images = images      # Image Library names/ids (lower case), or None = do not check
        self.problems: list = list(program.problems)
        self.assigned: dict = {}   # name -> first line it is set on
        self.spelled: dict = {}
        self.used: set = set()
        self.line = 0
        self.exprs: dict = {}      # name -> every value it is set to
        self.background = 0        # > 0 while checking the inside of an always or together: block
        self.var_kinds: dict = {}  # name -> kind, when every assignment gives the same kind
        self.functions: dict = {}  # name -> Function (the macro's own)
        self.locals: set = set()   # a function's values, while checking its inside
        self.in_function = None
        self.called: set = set()
        self.top = {id(s) for s in program.body}
        for s in program.body:
            if isinstance(s, Function):
                if s.name in self.functions:
                    self.error(f"There are two functions called {s.spelled}. Give one another name.", s.line)
                self.functions.setdefault(s.name, s)
        self._collect(program.body)
        self._infer()

    # -- helpers ------------------------------------------------------------------------
    def error(self, text: str, line: int = None) -> None:
        self.problems.append(Problem("error", line or self.line, text))

    def warn(self, text: str, line: int = None) -> None:
        self.problems.append(Problem("warning", line or self.line, text))

    def tip(self, text: str, line: int = None) -> None:
        """Not a problem: a way to make the code shorter or clearer."""
        self.problems.append(Problem("tip", line or self.line, text))

    def _collect(self, body) -> None:
        for s in body:
            if isinstance(s, Assign):
                self.assigned.setdefault(s.name, s.line)
                self.spelled.setdefault(s.name, s.spelled)
                self.exprs.setdefault(s.name, []).append(s.expr)
            for inner in _children(s):
                self._collect(inner)

    def _infer(self) -> None:
        """Work out what kind of value each variable holds (number, text, position...).

        Only when every line that sets it gives that same kind. As soon as one of them could
        be anything (a function of the macro, a value of one), the variable can be anything.
        Each variable starts as "not looked at yet" (_NOT_YET), so Count = Count + 1 says
        nothing about Count by itself: the other line (Count = 0) decides."""
        kinds = {name: _NOT_YET for name in self.exprs}
        values = {n for f in self.functions.values() for n, _ in f.params}     # a function's own names
        for name in values:
            kinds[name] = None
        for _ in range(2 * len(kinds) + 2):       # (each one can change twice at most)
            changed = False
            for name, exprs in self.exprs.items():
                if name in values:
                    continue
                kind = kinds[name]
                for e in exprs:
                    kind = _join(kind, _quiet_kind(e, kinds))
                if kind != kinds[name]:
                    kinds[name] = kind
                    changed = True
            if not changed:
                break
        self.var_kinds = {n: k for n, k in kinds.items() if k not in (None, _NOT_YET)}

    # -- statements -----------------------------------------------------------------------
    def block(self, body, in_loop: bool) -> None:
        ended_by, warned = None, False
        for s in body:
            self.line = s.line
            if ended_by and not warned:
                self.warn(f"This line never runs: the '{ended_by}' above it always leaves "
                          "this block first.")
                warned = True  # one warning per block is enough
            self.stmt(s, in_loop)
            if ended_by is None and (isinstance(s, (StopStmt, Return)) or
                                     (in_loop and isinstance(s, (Break, Continue)))):
                ended_by = {Break: "break", Continue: "continue", StopStmt: "stop", Return: "return"}[type(s)]

    def stmt(self, s, in_loop: bool) -> None:
        if isinstance(s, Function):
            if id(s) not in self.top:
                self.error("A function must stand on its own, not inside another block.")
            if s.name in COMMANDS:
                self.error(f"{s.spelled} is the name of a command. Give the function another name.")
            elif s.name in BUILTINS:
                self.error(f"{s.spelled} is built in. Give the function another name.")
            names = [n for n, _ in s.params]
            if len(set(names)) != len(names):
                self.error(f"{s.spelled} has two values with the same name.")
            saved = (self.locals, self.in_function)
            self.locals, self.in_function = set(names), s
            self.block(s.body, False)
            self.locals, self.in_function = saved
            return
        if isinstance(s, Return):
            if self.in_function is None:
                self.error("'return' can only be used inside a function.")
            elif s.expr is not None:
                self.expr(s.expr, want_value=True)
            return
        if isinstance(s, Assign):
            if s.name in BUILTINS:
                self.error(f"'{s.spelled}' is built in and cannot be changed. Choose another name.")
            if s.name in COMMANDS:
                self.warn(f"'{s.spelled}' is also the name of a command. A different name is clearer.")
            if isinstance(s.expr, AlwaysValue):
                if self.background:
                    self.error("Always(...) cannot be inside an always or together: block.")
                self._interval(s.expr.interval)
                cmd = COMMANDS.get(s.expr.call.name)
                kind = self.call(s.expr.call, as_statement=False)
                if cmd is not None and cmd.returns is None:
                    return
                return
            self.expr(s.expr, want_value=True)
        elif isinstance(s, AlwaysBlock):
            if self.background:
                self.error("An always block cannot be inside another always or together: block.")
            self._interval(s.interval)
            if s.cond is not None:
                self.condition(s.cond, "always ... if")
            if not s.body:
                self.warn("This always block is empty.")
            self.background += 1
            self.block(s.body, False)
            self.background -= 1
        elif isinstance(s, Together):
            if len(s.body) < 2:
                self.warn("together: runs its lines at the same time. With one line it is not needed.")
            self.background += 1
            for inner in s.body:
                self.line = inner.line
                if isinstance(inner, (Break, Continue)):
                    self.error("'break' and 'continue' cannot leave a together: block.")
                    continue
                self.stmt(inner, False)
            self.background -= 1
        elif isinstance(s, Lock):
            self.block(s.body, in_loop)
        elif isinstance(s, CallStmt):
            self.call(s.call, as_statement=True)
        elif isinstance(s, If):
            for line, cond, body in s.branches:
                self.line = line
                self.condition(cond, "if")
                self.block(body, in_loop)
            if s.else_body is not None:
                self.block(s.else_body, in_loop)
        elif isinstance(s, Repeat):
            kind = self.expr(s.count, want_value=True)
            if isinstance(s.count, Const) or (isinstance(s.count, Unary) and isinstance(s.count.operand, Const)):
                value = s.count.value if isinstance(s.count, Const) else None
                if value is None or (is_number(value) and value < 0):
                    self.error("repeat needs a number of times that is 0 or more.")
                elif not is_number(value):
                    self.error(f"repeat needs a number of times, not {kind_of(value)}. Example: repeat 10:")
                elif value != int(value):
                    self.error("repeat needs a whole number of times, like 10 (not 2.5).")
            elif kind not in (None, "number"):
                self.error(f"repeat needs a number of times, not {_KIND_NAMES.get(kind, kind)}.")
            self.block(s.body, True)
        elif isinstance(s, While):
            self.condition(s.cond, "while")
            self._check_waits(s, "while")
            self.block(s.body, True)
        elif isinstance(s, Loop):
            self._check_waits(s, "loop")
            self.block(s.body, True)
        elif isinstance(s, (Break, Continue)):
            if not in_loop:
                word = "break" if isinstance(s, Break) else "continue"
                self.error(f"'{word}' can only be used inside repeat, while or loop.")

    def _interval(self, e) -> None:
        kind = self.expr(e, want_value=True)
        value = e.value if isinstance(e, Const) else None
        if value is not None and (not is_number(value) or value < 10):
            self.error("always needs how often to check, in ms (10 or more): always(100)")
        elif kind not in (None, "number"):
            self.error(f"always needs a time in ms, not {_KIND_NAMES.get(kind, kind)}.")

    def _check_waits(self, s, word: str) -> None:
        if not _waits(s.body):
            self.warn(f"This '{word}' never waits, so it runs as fast as it can and uses a lot of CPU. "
                      "Add a Wait(...) inside it (even Wait(10) helps).")

    def condition(self, e, where: str) -> None:
        kind = self.expr(e, want_value=True)
        if kind not in (None, "bool", "spot"):
            self.error(f"'{where}' needs something true or false, but this is "
                       f"{_KIND_NAMES.get(kind, kind)}. Compare it, like: {where} Count > 5:")

    # -- expressions: returns the kind of value when it is known, else None ---------------
    def expr(self, e, want_value: bool):
        if isinstance(e, Const):
            return _kind(e.value)
        if isinstance(e, Var):
            self.used.add(e.name)
            if e.name in BUILTINS:
                props = ", ".join(f"{e.spelled}.{p.capitalize()}" for p in BUILTINS[e.name])
                self.error(f"'{e.spelled}' is not a value by itself. Use {props}.")
            elif e.name not in self.assigned and e.name not in self.locals:
                if e.name in self.functions:
                    self.error(f"'{e.spelled}' is a function: add () to use it, like {self.functions[e.name].spelled}().")
                elif e.name in COMMANDS:
                    self.error(f"'{e.spelled}' is a command: add () to use it, like {COMMANDS[e.name].name}().")
                elif e.name in LATER_COMMANDS:
                    name, stage = LATER_COMMANDS[e.name]
                    self.error(f"{name} is coming in Stage {stage}.")
                else:
                    hint = _suggest(e.name, self.assigned)
                    if hint:
                        self.error(f"'{e.spelled}' has no value. Did you mean '{self.spelled[hint]}'?")
                    else:
                        self.error(f"'{e.spelled}' has no value. Set it first, like: {e.spelled} = 0")
                return None
            return self.var_kinds.get(e.name)
        if isinstance(e, Prop):
            if isinstance(e.obj, Var) and e.obj.name in BUILTINS:
                props = BUILTINS[e.obj.name]
                if e.name not in props:
                    hint = _suggest(e.name, props)
                    extra = f" Did you mean {e.obj.spelled}.{hint.capitalize()}?" if hint else \
                        " It has: " + ", ".join(p.capitalize() for p in props) + "."
                    self.error(f"{e.obj.spelled} has no '{e.spelled}'.{extra}")
                    return None
                return props[e.name]
            kind = self.expr(e.obj, want_value=True)
            if e.name in ("x", "y"):
                if kind not in (None, "position", "spot"):
                    self.error(f"'.{e.spelled}' works on a position, not {_KIND_NAMES.get(kind, kind)}.")
                return "number"
            if e.name in ("r", "g", "b"):
                if kind not in (None, "color"):
                    self.error(f"'.{e.spelled}' works on a color, not {_KIND_NAMES.get(kind, kind)}.")
                return "number"
            self.error(f"'.{e.spelled}' is not known. A position has .X and .Y; a color has .R, .G and .B.")
            return None
        if isinstance(e, Call):
            return self.call(e, as_statement=False)
        if isinstance(e, AlwaysValue):
            self.error("Always(...).Command(...) works only on its own line, like: X = Always(200).SearchForImage(\"Enemy\")")
            return None
        if isinstance(e, Unary):
            kind = self.expr(e.operand, want_value=True)
            if kind not in (None, "number", "position"):
                self.error(f"'-' cannot be used on {_KIND_NAMES.get(kind, kind)}.")
            return kind
        if isinstance(e, Not):
            self.condition(e.operand, "not")
            return "bool"
        if isinstance(e, Logic):
            self.condition(e.left, e.op)
            self.condition(e.right, e.op)
            return "bool"
        if isinstance(e, Between):
            for part in (e.value, e.low, e.high):
                self._number(part, "'between'")
            return "bool"
        if isinstance(e, RangeExpr):
            self._number(e.low, "'between'")
            self._number(e.high, "'between'")
            return "range"
        if isinstance(e, Binary):
            return self._binary(e)
        return None

    def _number(self, e, what: str) -> None:
        kind = self.expr(e, want_value=True)
        if kind not in (None, "number"):
            self.error(f"{what} works with numbers, not {_KIND_NAMES.get(kind, kind)}.")

    def _binary(self, e):
        a = self.expr(e.left, want_value=True)
        b = self.expr(e.right, want_value=True)
        op = e.op
        if op in ("+", "-"):      # Found + 20x0: a found spot is a position
            a, b = ("position" if a == "spot" else a), ("position" if b == "spot" else b)
        known = a is not None and b is not None
        if op == "+":
            if "text" in (a, b):
                return "text"
            if known and not (a == b and a in ("number", "position")):
                self.error(f"Cannot add {_KIND_NAMES.get(a, a)} and {_KIND_NAMES.get(b, b)}.")
            return a if a == b else None
        if op == "-":
            if known and not (a == b and a in ("number", "position")):
                self.error(f"Cannot subtract {_KIND_NAMES.get(a, a)} and {_KIND_NAMES.get(b, b)}.")
            return a if a == b else None
        if op in ("*", "/", "%"):
            for k in (a, b):
                if k not in (None, "number"):
                    self.error(f"'{op}' works with numbers, not {_KIND_NAMES.get(k, k)}.")
            if op in ("/", "%") and isinstance(e.right, Const) and e.right.value == 0:
                self.error("Division by zero.")
            return "number"
        if op == "contains":
            for k in (a, b):
                if k not in (None, "text"):
                    self.error(f"'contains' works with text, not {_KIND_NAMES.get(k, k)}.")
            return "bool"
        if op in ("=", "!="):
            if b == "range" and a not in (None, "number"):
                self.error(f"'between' works with numbers, not {_KIND_NAMES.get(a, a)}.")
            return "bool"
        for k in (a, b):  # < > <= >=
            if k not in (None, "number"):
                self.error(f"'{op}' compares numbers, not {_KIND_NAMES.get(k, k)}.")
        return "bool"

    # -- commands -----------------------------------------------------------------------
    def call(self, c: Call, as_statement: bool):
        fn = self.functions.get(c.name)
        if fn is not None:
            self.called.add(c.name)
            if c.named:
                self.error(f"{fn.spelled} takes its values in order (no name=).")
            want = [sp for _n, sp in fn.params]
            if len(c.args) != len(want):
                self.error(f"{fn.spelled} needs {len(want)} value{'s' if len(want) != 1 else ''}: "
                           f"{fn.spelled}({', '.join(want)})")
            for a in c.args:
                self.expr(a, want_value=True)
            if not as_statement and not _returns_value(fn.body):
                self.error(f"{fn.spelled} does not give back a value (it has no 'return' with a value), "
                           "so it cannot be used inside another line.")
            return None
        cmd = COMMANDS.get(c.name)
        if cmd is None:
            for a in c.args:
                self.expr(a, want_value=True)
            if c.name in LATER_COMMANDS:
                name, stage = LATER_COMMANDS[c.name]
                self.error(f"{name} is coming in Stage {stage}.")
                return None
            hint = _suggest(c.name, list(COMMANDS) + list(LATER_COMMANDS))
            if hint:
                real = COMMANDS[hint].name if hint in COMMANDS else LATER_COMMANDS[hint][0]
                self.error(f"Unknown command '{c.spelled}'. Did you mean {real}?")
            else:
                self.error(f"Unknown command '{c.spelled}'.")
            return None
        if as_statement and cmd.returns and not cmd.waits:
            self.warn(f"{cmd.name} gives back a value, but it is not used. "
                      f"Example: {cmd.example}")
        if not as_statement and not cmd.returns:
            self.error(f"{cmd.name} does not give back a value, so it cannot be used inside "
                       "another line. Put it on its own line.")

        values, flags = [], []
        for a in c.args:
            if isinstance(a, Var) and a.name in cmd.flags:
                flags.append(a.name)
            else:
                values.append(a)
        if len(set(flags)) != len(flags):
            self.error(f"{cmd.name}: '{flags[0]}' is written twice.")
        if cmd.variadic:
            for a in values:
                self.expr(a, want_value=True)
            return cmd.returns

        # a misspelled named value looks like "tims = 2" (a comparison): say what it is
        params = cmd.params
        for a in values:
            if (isinstance(a, Binary) and a.op == "=" and isinstance(a.left, Var)
                    and a.left.name not in self.assigned):
                names = ", ".join(p.name for p in params) or "nothing"
                hint = _suggest(a.left.name, cmd.param_names)
                tip = f" Did you mean {hint}=?" if hint else ""
                self.error(f"{cmd.name} has no value named '{a.left.spelled}'.{tip} "
                           f"Its values are: {names}.")
                return cmd.returns

        if len(values) > len(params):
            if not params:
                self.error(f"{cmd.name} takes no values. Write {cmd.name}()")
            else:
                self.error(f"{cmd.name} takes at most {len(params)} value"
                           f"{'s' if len(params) > 1 else ''}, but got {len(values)}. "
                           f"Use: {cmd.usage()}")
            return cmd.returns
        for i, p in enumerate(params):
            given = i < len(values)
            if given and p.name.lower() in c.named:
                self.error(f"{cmd.name}: '{p.name}' is given twice (as value {i + 1} and by name).")
            src = values[i] if given else c.named.get(p.name.lower())
            if src is None:
                if p.required:
                    self.error(f"{cmd.name} needs '{p.name}' ({KIND_TEXT[p.kind]}). Use: {cmd.usage()}"
                               f"  Example: {cmd.example}")
                continue
            self._argument(cmd, p, src)
        return cmd.returns

    def _argument(self, cmd, p, src) -> None:
        if p.kind == "cond":
            self.condition(src, cmd.name)
            return
        kind = self.expr(src, want_value=True)
        value = None
        if isinstance(src, Const):
            value = src.value
        elif isinstance(src, Unary) and isinstance(src.operand, Const) and is_number(src.operand.value):
            value = -src.operand.value
        if value is not None:
            try:
                value = convert(p.kind, value, self.line, cmd.name, p.name)
            except MacroError as exc:
                self.error(exc.message)
                return
            if p.kind == "image" and self.images is not None:
                key = str(value).lower()
                if key not in self.images:
                    what = f"number {value}" if isinstance(value, int) else f'"{value}"'
                    names = [n for n in self.images if not n.isdigit()]
                    hint = _suggest(key, names)
                    tip = f' Did you mean "{hint}"?' if hint else " Add it in the Image Library (sidebar), or use Insert > Picture."
                    self.error(f"There is no picture {what} in the Image Library.{tip}")
                return
            if p.kind == "position" and isinstance(value, Position):
                w, h = self.screen
                if not (0 <= value.x < w and 0 <= value.y < h):
                    self.warn(f"{value} is outside the main screen ({w}x{h}). That is fine for a "
                              "second monitor, otherwise check the numbers.")
            return
        if p.kind in _ACCEPTS and kind is not None and kind not in _ACCEPTS[p.kind]:
            self.error(f"{cmd.name}: '{p.name}' must be {KIND_TEXT[p.kind]}, not "
                       f"{_KIND_NAMES.get(kind, kind)}.")

    def _always_tip(self, body) -> None:
        """The always parts end when the main code ends: say so if nothing keeps it going."""
        last = max((i for i, s in enumerate(body) if isinstance(s, AlwaysBlock)), default=None)
        if last is None:
            return
        rest = body[last + 1:]
        if not any(isinstance(s, (Loop, While, Repeat)) or _waits([s]) for s in rest):
            self.warn("The always parts stop when the macro reaches its last line. To keep them "
                      "working, end with: loop: Wait(1000) end (or run the macro with Loop).", body[last].line)

    # -- whole program ------------------------------------------------------------------
    def run(self) -> list:
        self.block(self.program.body, in_loop=False)
        self._always_tip(self.program.body)
        for name, line in self.assigned.items():
            if name not in self.used:
                self.warn(f"'{self.spelled[name]}' is set but never used.", line)
        order = {"error": 0, "warning": 1, "tip": 2}
        seen, out = set(), []
        for p in sorted(self.problems, key=lambda p: (p.line, order[p.level])):
            key = (p.level, p.line, p.text)
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out


def _kind(value):
    if isinstance(value, bool):
        return "bool"
    if is_number(value):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, Position):
        return "position"
    if isinstance(value, Color):
        return "color"
    return None


_NOT_YET = "?"        # _infer: no line has said anything about this variable yet


def _join(a, b):
    """The kind of a variable that gets an `a` in one line and a `b` in another (None = anything)."""
    if a == _NOT_YET:
        return b
    return a if b in (a, _NOT_YET) else None


def _quiet_kind(e, var_kinds):
    """The kind of value of an expression, without reporting anything (None = it can be anything)."""
    if isinstance(e, Const):
        return _kind(e.value)
    if isinstance(e, Var):
        return var_kinds.get(e.name)
    if isinstance(e, Call):
        cmd = COMMANDS.get(e.name)
        return cmd.returns if cmd else None
    if isinstance(e, AlwaysValue):
        cmd = COMMANDS.get(e.call.name)
        return cmd.returns if cmd else None
    if isinstance(e, Prop):
        if isinstance(e.obj, Var) and e.obj.name in BUILTINS:
            return BUILTINS[e.obj.name].get(e.name)
        return "number" if e.name in ("x", "y", "r", "g", "b") else None
    if isinstance(e, Unary):
        return _quiet_kind(e.operand, var_kinds)
    if isinstance(e, (Not, Logic, Between)):
        return "bool"
    if isinstance(e, Binary):
        if e.op in ("=", "!=", "<", ">", "<=", ">=", "contains"):
            return "bool"
        a, b = _quiet_kind(e.left, var_kinds), _quiet_kind(e.right, var_kinds)
        if e.op == "+" and "text" in (a, b):
            return "text"
        if e.op in ("*", "/", "%"):
            return "number"
        a, b = ("position" if k == "spot" else k for k in (a, b))       # Found + 20x0 is a position
        if _NOT_YET in (a, b):
            return _NOT_YET if None not in (a, b) else None
        return a if a == b else None
    return None


def _children(s) -> list:
    if isinstance(s, If):
        out = [body for _line, _c, body in s.branches]
        if s.else_body is not None:
            out.append(s.else_body)
        return out
    if isinstance(s, (Repeat, While, Loop, AlwaysBlock, Together, Lock, Function)):
        return [s.body]
    return []


def _returns_value(body) -> bool:
    for s in body:
        if isinstance(s, Return) and s.expr is not None:
            return True
        for inner in _children(s):
            if _returns_value(inner):
                return True
    return False


def _calls_in(e):
    """Every command call inside an expression."""
    if isinstance(e, Call):
        yield e
        for a in list(e.args) + list(e.named.values()):
            yield from _calls_in(a)
    elif isinstance(e, AlwaysValue):
        yield from _calls_in(e.call)
    elif isinstance(e, (Unary, Not)):
        yield from _calls_in(e.operand)
    elif isinstance(e, Prop):
        yield from _calls_in(e.obj)
    elif isinstance(e, (Binary, Logic)):
        yield from _calls_in(e.left)
        yield from _calls_in(e.right)
    elif isinstance(e, Between):
        for part in (e.value, e.low, e.high):
            yield from _calls_in(part)
    elif isinstance(e, RangeExpr):
        yield from _calls_in(e.low)
        yield from _calls_in(e.high)


def _waits(body) -> bool:
    """Does this block (or anything inside it) do something that takes time?"""
    for s in body:
        exprs = []
        if isinstance(s, Assign):
            exprs = [s.expr]
        elif isinstance(s, CallStmt):
            exprs = [s.call]
        elif isinstance(s, If):
            exprs = [c for _l, c, _b in s.branches]
        elif isinstance(s, While):
            exprs = [s.cond]
        elif isinstance(s, Repeat):
            exprs = [s.count]
        elif isinstance(s, StopStmt):
            return True  # a loop that may stop is fine
        for e in exprs:
            for c in _calls_in(e):
                cmd = COMMANDS.get(c.name)
                if cmd is None or cmd.waits:
                    return True
        for inner in _children(s):
            if _waits(inner):
                return True
    return False


def has_interrupts(body) -> bool:
    for s in body:
        if isinstance(s, AlwaysBlock) and s.interrupt:
            return True
        for inner in _children(s):
            if has_interrupts(inner):
                return True
    return False


def check(source: str, screen=(1920, 1080), images=None, tips=True) -> list:
    """All problems of a macro: a list of Problem(level, line, text), sorted by line.
    images: the Image Library's names and ids (lower case), to check picture names.
    Levels: "error" (cannot run), "warning" (probably a mistake), "tip" (could be shorter or
    clearer - only given when there are no errors)."""
    return check_program(source, screen, images, tips)[1]


def check_program(source: str, screen=(1920, 1080), images=None, tips=True):
    """(program, problems) - the parsed program too, so it is not parsed twice."""
    program = parse(source, is_param)
    checker = _Checker(program, screen, images)
    problems = checker.run()
    if tips and not any(p.level == "error" for p in problems):
        from .tips import smart_tips
        try:
            extra = smart_tips(program, source, checker.functions, checker.called)
        except Exception:      # a tip must never break the checker
            extra = []
        order = {"error": 0, "warning": 1, "tip": 2}
        seen = {(p.level, p.line, p.text) for p in problems}
        problems = sorted(problems + [t for t in extra if (t.level, t.line, t.text) not in seen],
                          key=lambda p: (p.line, order[p.level]))
    return program, problems
