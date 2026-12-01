"""Smart tips: not mistakes, but ways to make a macro shorter or clearer. They are shown
only when the code has no errors (one thing at a time)."""
from __future__ import annotations

import re
from collections import Counter

from .parser import (AlwaysBlock, Assign, Binary, CallStmt, Const, Function, If, Lock, Loop, Problem, Repeat,
                     Together, Var, While)
from .values import Position

_WAIT_MS = re.compile(r"\bwait\(\s*(\d{4,})\s*\)", re.I)


def _code(line: str) -> str:
    """The code part of a line (no note, no spaces around)."""
    out, in_text = [], False
    for ch in line:
        if ch == '"':
            in_text = not in_text
        if ch == "#" and not in_text:
            break
        out.append(ch)
    return "".join(out).strip()


def _children(s):
    if isinstance(s, If):
        return [b for _l, _c, b in s.branches] + ([s.else_body] if s.else_body else [])
    if isinstance(s, (Repeat, While, Loop, AlwaysBlock, Together, Lock, Function)):
        return [s.body]
    return []


def _walk(body, depth=0):
    for s in body:
        yield s, depth
        for inner in _children(s):
            yield from _walk(inner, depth + 1)


def _consts(e):
    """Every constant value inside an expression."""
    if isinstance(e, Const):
        yield e.value
    for name in ("left", "right", "operand", "value", "low", "high", "obj", "expr", "call"):
        sub = getattr(e, name, None)
        if sub is not None and not isinstance(sub, (str, int, float)):
            yield from _consts(sub)
    for a in getattr(e, "args", []) or []:
        yield from _consts(a)
    for a in (getattr(e, "named", None) or {}).values():
        yield from _consts(a)


def smart_tips(program, source: str, functions: dict, called: set) -> list:
    lines = source.split("\n")
    text = lambda n: _code(lines[n - 1]) if 0 < n <= len(lines) else ""  # noqa: E731
    tips: list = []
    tip = lambda line, msg: tips.append(Problem("tip", line, msg))  # noqa: E731

    def blocks(body):
        yield body
        for s in body:
            for inner in _children(s):
                yield from blocks(inner)

    for body in blocks(program.body):
        simple = [s for s in body]
        # the same line again and again -> repeat
        i = 0
        while i < len(simple):
            s = simple[i]
            if isinstance(s, (CallStmt, Assign)) and text(s.line):
                j = i
                while (j + 1 < len(simple) and isinstance(simple[j + 1], type(s))
                       and text(simple[j + 1].line).lower() == text(s.line).lower()):
                    j += 1
                n = j - i + 1
                if n >= 3:
                    tip(s.line, f"These {n} lines are the same. Shorter: write it once inside a repeat {n}: block.")
                    i = j + 1
                    continue
            i += 1
        # Wait(a) then Wait(b)
        for a, b in zip(simple, simple[1:]):
            if (isinstance(a, CallStmt) and isinstance(b, CallStmt) and a.call.name == b.call.name == "wait"
                    and len(a.call.args) == len(b.call.args) == 1
                    and all(isinstance(x.call.args[0], Const) and isinstance(x.call.args[0].value, (int, float))
                            and not isinstance(x.call.args[0].value, bool) for x in (a, b))):
                total = a.call.args[0].value + b.call.args[0].value
                tip(a.line, f"Two Waits one after another: Wait({total:g}) does the same.")
                break

    positions: Counter = Counter()
    first_line: dict = {}
    for s, depth in _walk(program.body):
        # if X = true / if X = false / if Found != false
        if isinstance(s, If):
            conds = [(line, c, "if") for line, c, _b in s.branches]
        elif isinstance(s, While):
            conds = [(s.line, s.cond, "while")]
        else:
            conds = []
        for line, c, word in conds:
            if (isinstance(c, Binary) and c.op in ("=", "!=") and isinstance(c.left, Var)
                    and isinstance(c.right, Const) and isinstance(c.right.value, bool)):
                truthy = (c.op == "=") == c.right.value
                better = f"{word} {c.left.spelled}:" if truthy else f"{word} not {c.left.spelled}:"
                tip(line, f"No need to compare with true or false: {better} does the same.")
        if isinstance(s, Repeat) and isinstance(s.count, Const) and s.count.value == 1:
            tip(s.line, "repeat 1: runs the lines inside once: the block is not needed.")
        if isinstance(s, CallStmt) and s.call.name == "wait" and s.call.args and isinstance(s.call.args[0], Const) \
                and s.call.args[0].value == 0:
            tip(s.line, "Wait(0) does nothing: it can go.")
        exprs = []
        if isinstance(s, Assign):
            exprs = [s.expr]
        elif isinstance(s, CallStmt):
            exprs = [s.call]
        for e in exprs:
            for v in _consts(e):
                if isinstance(v, Position):
                    positions[v] += 1
                    first_line.setdefault(v, s.line)
        m = _WAIT_MS.search(text(s.line)) if isinstance(s, CallStmt) else None
        if m and int(m.group(1)) % 1000 == 0:
            tip(s.line, f"Wait({m.group(1)}) can be written Wait({int(m.group(1)) // 1000}s): easier to read.")
    for pos, n in positions.items():
        if n >= 3:
            tip(first_line[pos], f"{pos} is used {n} times. A variable (like Place = {pos}) makes it easy to "
                                 "change in one place.")
    deep = next((s for s, d in _walk(program.body) if d >= 4), None)
    if deep is not None:
        tip(deep.line, "The code goes very deep here (blocks inside blocks). A function can make it easier to read.")
    for name, fn in functions.items():
        if name not in called:
            tip(fn.line, f"The function {fn.spelled} is never used.")
    return tips
