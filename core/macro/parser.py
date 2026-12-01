"""Turns macro text into statements (a tree), collecting every problem it finds.

One line = one statement. A line that opens a block ends with ':'; `end` closes the
latest open block. Indentation is ignored.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .lexer import Token, tokenize_line
from .values import MacroError

LATER: dict = {}  # keywords of later stages: a clear message instead of a confusing syntax error


# ----------------------------------------------------------------------------- the tree
@dataclass
class Problem:
    level: str   # "error", "warning" or "tip"
    line: int
    text: str


@dataclass
class Expr:
    col: int


@dataclass
class Const(Expr):
    value: object


@dataclass
class Var(Expr):
    name: str      # lower case
    spelled: str   # as written


@dataclass
class Prop(Expr):
    obj: Expr
    name: str
    spelled: str


@dataclass
class Call(Expr):
    name: str
    spelled: str
    args: list
    named: dict          # lower-case name -> Expr
    named_spelled: dict  # lower-case name -> as written


@dataclass
class Unary(Expr):
    op: str
    operand: Expr


@dataclass
class Binary(Expr):
    op: str     # + - * / %  = != < > <= >=  contains
    left: Expr
    right: Expr


@dataclass
class Between(Expr):
    value: Expr
    low: Expr
    high: Expr


@dataclass
class RangeExpr(Expr):
    low: Expr
    high: Expr


@dataclass
class Logic(Expr):
    op: str     # and / or
    left: Expr
    right: Expr


@dataclass
class Not(Expr):
    operand: Expr


@dataclass
class AlwaysValue(Expr):
    """X = Always(200).SearchForImage("Enemy"): kept up to date in the background."""
    interval: Expr
    call: "Call"


@dataclass
class Stmt:
    line: int


@dataclass
class Assign(Stmt):
    name: str
    spelled: str
    expr: Expr


@dataclass
class CallStmt(Stmt):
    call: Call


@dataclass
class If(Stmt):
    branches: list = field(default_factory=list)  # [(line, condition, body)]
    else_body: list = None
    else_line: int = 0


@dataclass
class Repeat(Stmt):
    count: Expr = None
    body: list = field(default_factory=list)


@dataclass
class While(Stmt):
    cond: Expr = None
    body: list = field(default_factory=list)


@dataclass
class Loop(Stmt):
    body: list = field(default_factory=list)


@dataclass
class AlwaysBlock(Stmt):
    """always(50).if Cond: ... end  (cond None: always(50): ... end)"""
    interval: Expr = None
    cond: Expr = None
    once: bool = False
    interrupt: bool = False
    body: list = field(default_factory=list)


@dataclass
class Together(Stmt):
    body: list = field(default_factory=list)


@dataclass
class Lock(Stmt):
    body: list = field(default_factory=list)


@dataclass
class Function(Stmt):
    """function Name(a, b): ... end"""
    name: str = ""
    spelled: str = ""
    params: list = field(default_factory=list)       # [(name, spelled)]
    body: list = field(default_factory=list)


@dataclass
class Return(Stmt):
    expr: Expr = None


@dataclass
class Break(Stmt):
    pass


@dataclass
class Continue(Stmt):
    pass


@dataclass
class StopStmt(Stmt):
    pass


@dataclass
class Program:
    body: list
    problems: list
    lines: int

    @property
    def errors(self) -> list:
        return [p for p in self.problems if p.level == "error"]


# ----------------------------------------------------------------------------- expressions
class _Line:
    """Parses the tokens of one line."""

    def __init__(self, tokens, line: int, is_param):
        self.t = tokens
        self.i = 0
        self.line = line
        self.is_param = is_param  # (command, name) -> True if `name=` is that command's parameter

    # helpers
    @property
    def cur(self) -> Token:
        return self.t[self.i]

    def peek(self, k: int = 1) -> Token:
        return self.t[min(self.i + k, len(self.t) - 1)]

    def is_op(self, value, tok=None) -> bool:
        tok = tok or self.cur
        return tok.kind == "OP" and tok.value == value

    def is_kw(self, value, tok=None) -> bool:
        tok = tok or self.cur
        return tok.kind == "KW" and tok.value == value

    def take(self) -> Token:
        tok = self.cur
        self.i += 1
        return tok

    def fail(self, message: str):
        raise MacroError(self.line, message)

    def expect_op(self, value, what: str):
        if not self.is_op(value):
            self.fail(what)
        return self.take()

    def at_end(self) -> bool:
        return self.cur.kind == "END"

    def describe(self, tok=None) -> str:
        tok = tok or self.cur
        if tok.kind == "END":
            return "the end of the line"
        return f"'{tok.text or tok.value}'"

    # grammar (lowest to highest priority)
    def expr(self) -> Expr:
        return self.or_expr()

    def _comma_then(self, word) -> bool:
        """`if A = 1, and B = 2:` - a comma before and/or is allowed and ignored."""
        return self.is_op(",") and self.is_kw(word, self.peek())

    def or_expr(self) -> Expr:
        left = self.and_expr()
        while self.is_kw("or") or self._comma_then("or"):
            col = self.cur.col
            if self.is_op(","):
                self.take()
            self.take()
            left = Logic(col, "or", left, self.and_expr())
        return left

    def and_expr(self) -> Expr:
        left = self.not_expr()
        while self.is_kw("and") or self._comma_then("and"):
            col = self.cur.col
            if self.is_op(","):
                self.take()
            self.take()
            left = Logic(col, "and", left, self.not_expr())
        return left

    def not_expr(self) -> Expr:
        if self.is_kw("not"):
            col = self.take().col
            return Not(col, self.not_expr())
        return self.compare()

    def compare(self) -> Expr:
        left = self.additive()
        tok = self.cur
        if self.is_kw("between"):
            self.take()
            low = self.additive()
            if not self.is_kw("and"):
                self.fail("'between' needs two numbers: x between 700 and 800")
            self.take()
            return Between(tok.col, left, low, self.additive())
        if self.is_kw("contains"):
            self.take()
            return Binary(tok.col, "contains", left, self.additive())
        if tok.kind == "OP" and tok.value in ("=", "!=", "<", ">", "<=", ">="):
            self.take()
            right = self.additive()
            nxt = self.cur
            if nxt.kind == "OP" and nxt.value in ("=", "!=", "<", ">", "<=", ">="):
                self.fail("Compare two things at a time, like: if X > 5 and X < 10:")
            return Binary(tok.col, tok.value, left, right)
        return left

    def additive(self) -> Expr:
        left = self.term()
        while self.cur.kind == "OP" and self.cur.value in ("+", "-"):
            tok = self.take()
            left = Binary(tok.col, tok.value, left, self.term())
        return left

    def term(self) -> Expr:
        left = self.unary()
        while self.cur.kind == "OP" and self.cur.value in ("*", "/", "%"):
            tok = self.take()
            left = Binary(tok.col, tok.value, left, self.unary())
        return left

    def unary(self) -> Expr:
        if self.is_op("-"):
            col = self.take().col
            return Unary(col, "-", self.unary())
        return self.postfix()

    def postfix(self) -> Expr:
        node = self.primary()
        while self.is_op("."):
            self.take()
            tok = self.cur
            if tok.kind not in ("NAME", "KW"):
                self.fail(f"After '.' write a property name, like Mouse.X (found {self.describe()}).")
            self.take()
            if self.is_op("("):
                self.fail(f"'{tok.text}(...)' after a dot only works after Always(...), like: "
                          "X = Always(200).SearchForImage(\"Enemy\")")
            node = Prop(tok.col, node, tok.value, tok.text)
        return node

    def primary(self) -> Expr:
        tok = self.cur
        if tok.kind in ("NUM", "STR", "POS", "COLOR"):
            self.take()
            return Const(tok.col, tok.value)
        if tok.kind == "KW":
            if tok.value in ("true", "false"):
                self.take()
                return Const(tok.col, tok.value == "true")
            if tok.value == "always":
                return self.always_value()
            if tok.value == "between":
                self.take()
                low = self.additive()
                if not self.is_kw("and"):
                    self.fail("'between' needs two numbers: (between 700 and 800)")
                self.take()
                return RangeExpr(tok.col, low, self.additive())
            if tok.value in LATER:
                self.fail(LATER[tok.value])
            self.fail(f"'{tok.text}' cannot be used here.")
        if tok.kind == "NAME":
            self.take()
            if self.is_op("("):
                return self.call(tok)
            return Var(tok.col, tok.value, tok.text)
        if self.is_op("("):
            self.take()
            if self.is_kw("between"):
                inner = self.primary()
            else:
                inner = self.expr()
            self.expect_op(")", "A '(' was opened but not closed with ')'.")
            return inner
        self.fail(f"Expected a value here, but found {self.describe()}.")

    def always_header(self):
        """always(200) / always(50, once, interrupt) / always -> (interval, once, interrupt)"""
        tok = self.take()
        interval, once, interrupt = Const(tok.col, ALWAYS_DEFAULT_MS), False, False
        if self.is_op("("):
            self.take()
            if self.is_op(")"):
                self.fail("Write how often to check, in ms: always(100)")
            interval = self.expr()
            while self.is_op(","):
                self.take()
                word = self.cur
                if word.kind == "NAME" and word.value in ("once", "interrupt"):
                    self.take()
                    if word.value == "once":
                        once = True
                    else:
                        interrupt = True
                else:
                    self.fail(f"After the time, always(...) takes only the words once and interrupt "
                              f"(found {self.describe()}). Example: always(100, once)")
            self.expect_op(")", "always( ... ) is missing its closing ')'.")
        return interval, once, interrupt

    def always_value(self) -> Expr:
        col = self.cur.col
        interval, once, interrupt = self.always_header()
        if once or interrupt:
            self.fail("once and interrupt are for always blocks (always(100, once).if ...:), "
                      "not for a value that is kept up to date.")
        if not self.is_op("."):
            self.fail("Write what to keep up to date after it: X = Always(200).SearchForImage(\"Enemy\")")
        self.take()
        name = self.cur
        if name.kind != "NAME" or not self.is_op("(", self.peek()):
            self.fail("After Always(...). write a command, like: X = Always(200).SearchForImage(\"Enemy\")")
        self.take()
        return AlwaysValue(col, interval, self.call(name))

    def call(self, name_tok: Token) -> Call:
        self.take()  # (
        args, named, named_spelled = [], {}, {}
        if not self.is_op(")"):
            while True:
                tok = self.cur
                if tok.kind == "NAME" and self.is_op("=", self.peek()) and self.is_param(name_tok.value, tok.value):
                    self.take()
                    self.take()
                    if tok.value in named:
                        self.fail(f"'{tok.text}' is given twice.")
                    named[tok.value] = self.expr()
                    named_spelled[tok.value] = tok.text
                else:
                    if named:
                        self.fail(f"Write the plain values first and the named ones (like {next(iter(named_spelled.values()))}=...) "
                                  "at the end.")
                    args.append(self.expr())
                if self.is_op(","):
                    self.take()
                    continue
                break
        if not self.is_op(")"):
            self.fail(f"'{name_tok.text}(' is missing its closing ')' (found {self.describe()}).")
        self.take()
        return Call(name_tok.col, name_tok.value, name_tok.text, args, named, named_spelled)


# ----------------------------------------------------------------------------- statements
_OPENERS = ("if", "repeat", "while", "loop", "always", "together", "lock", "function") + tuple(LATER)
ALWAYS_DEFAULT_MS = 100


def _statement(p: _Line):
    """One line -> ("open", node, kind) | ("else", ...) | ("end",) | ("stmt", node)."""
    tok = p.cur
    line = p.line

    def colon(what: str):
        if not p.is_op(":"):
            if p.at_end():
                p.fail(f"{what} must end with ':'")
            p.fail(f"Unexpected {p.describe()} in {what}.")
        p.take()
        if not p.at_end():
            p.fail(f"Nothing may follow the ':' (found {p.describe()}). Put it on the next line.")

    def done():
        if not p.at_end():
            p.fail(f"Unexpected {p.describe()} at the end of the line.")

    if tok.kind == "KW":
        word = tok.value
        if word == "if":
            p.take()
            cond = p.expr()
            colon("An 'if' line")
            return ("open", If(line, [(line, cond, [])]), "if")
        if word == "else":
            p.take()
            if p.is_kw("if"):
                p.take()
                cond = p.expr()
                colon("An 'else if' line")
                return ("elseif", cond)
            colon("An 'else' line")
            return ("else",)
        if word == "end":
            p.take()
            done()
            return ("end",)
        if word == "repeat":
            p.take()
            count = p.expr()
            colon("A 'repeat' line")
            return ("open", Repeat(line, count, []), "repeat")
        if word == "while":
            p.take()
            cond = p.expr()
            colon("A 'while' line")
            return ("open", While(line, cond, []), "while")
        if word == "loop":
            p.take()
            colon("A 'loop' line")
            return ("open", Loop(line, []), "loop")
        if word == "always":
            interval, once, interrupt = p.always_header()
            cond = None
            if p.is_op("."):
                p.take()
                if not p.is_kw("if"):
                    p.fail("After always(...). write if and a condition: always(100).if Found:")
                p.take()
                cond = p.expr()
            colon("An 'always' line")
            return ("open", AlwaysBlock(line, interval=interval, cond=cond, once=once, interrupt=interrupt, body=[]), "always")
        if word == "function":
            p.take()
            name = p.cur
            if name.kind != "NAME":
                p.fail("Write the function's name after 'function', like: function ClickTwice(Spot):")
            p.take()
            params = []
            if p.is_op("("):
                p.take()
                while not p.is_op(")"):
                    if p.cur.kind != "NAME":
                        p.fail(f"A function's values are names, like: function Click(Spot, Times): (found {p.describe()})")
                    params.append((p.cur.value, p.cur.text or p.cur.value))
                    p.take()
                    if p.is_op(","):
                        p.take()
                    elif not p.is_op(")"):
                        p.fail(f"Expected ',' or ')' in the function's values (found {p.describe()}).")
                p.take()
            colon("A 'function' line")
            return ("open", Function(line, name=name.value, spelled=name.text or name.value, params=params, body=[]), "function")
        if word == "return":
            p.take()
            expr = None if p.at_end() else p.expr()
            done()
            return ("stmt", Return(line, expr))
        if word in ("together", "lock"):
            p.take()
            colon(f"A '{word}' line")
            return ("open", (Together if word == "together" else Lock)(line, body=[]), word)
        if word in ("break", "continue", "stop"):
            p.take()
            done()
            return ("stmt", {"break": Break, "continue": Continue, "stop": StopStmt}[word](line))
        if word in LATER:
            p.fail(LATER[word])
        p.fail(f"A line cannot start with '{tok.text}'.")
    if tok.kind == "NAME" and p.is_op("=", p.peek()):
        p.take()
        p.take()
        if p.at_end():
            p.fail(f"Write a value after '{tok.text} ='. Example: {tok.text} = 5")
        expr = p.expr()
        done()
        return ("stmt", Assign(line, tok.value, tok.text, expr))
    expr = p.expr()
    done()
    if isinstance(expr, Call):
        return ("stmt", CallStmt(line, expr))
    p.fail("This line does nothing. Use a command like LeftClick(), or set a variable like Count = 5.")


def parse(source: str, is_param=lambda command, name: False) -> Program:
    problems: list = []
    root: list = []
    stack: list = []  # (kind, node, body list to add to, line it was opened on)

    def body() -> list:
        return stack[-1][2] if stack else root

    lines = source.split("\n")
    for number, text in enumerate(lines, start=1):
        try:
            tokens = tokenize_line(text, number)
        except MacroError as exc:
            problems.append(Problem("error", number, exc.message))
            continue
        if tokens[0].kind == "END":
            continue
        try:
            result = _statement(_Line(tokens, number, is_param))
        except MacroError as exc:
            problems.append(Problem("error", number, exc.message))
            # keep the block structure intact, so one mistake does not cause many
            # (a block line with a mistake - even a missing ':' - still opens its block)
            first = tokens[0]
            if first.kind == "KW" and first.value in _OPENERS:
                stack.append((first.value, None, [], number))
            elif first.kind == "KW" and first.value == "end" and stack:
                stack.pop()
            continue
        kind = result[0]
        if kind == "stmt":
            body().append(result[1])
        elif kind == "open":
            node, block = result[1], result[2]
            if block == "if":
                inner = node.branches[0][2]
            else:
                inner = node.body
            body().append(node)
            stack.append((block, node, inner, number))
        elif kind in ("elseif", "else"):
            if not stack or stack[-1][0] not in ("if", "else"):
                problems.append(Problem("error", number,
                                        "'else' without an 'if' before it." if kind == "else"
                                        else "'else if' without an 'if' before it."))
                continue
            block, node, _, opened = stack.pop()
            if block == "else":
                problems.append(Problem("error", number, "Nothing can follow 'else:' in the same 'if' "
                                                         "(write 'end' first)."))
                stack.append((block, node, [], opened))
                continue
            if node is None:  # the 'if' line itself had a mistake
                stack.append(("if", None, [], opened))
                continue
            if kind == "elseif":
                inner: list = []
                node.branches.append((number, result[1], inner))
                stack.append(("if", node, inner, opened))
            else:
                node.else_body = []
                node.else_line = number
                stack.append(("else", node, node.else_body, opened))
        elif kind == "end":
            if not stack:
                problems.append(Problem("error", number, "This 'end' has no block to close "
                                                         "(there is one 'end' too many)."))
                continue
            stack.pop()
    for block, node, _, opened in stack:
        if node is None:
            continue  # its first line already has an error
        name = "if" if block == "else" else block
        problems.append(Problem("error", opened,
                                f"This '{name}' block is never closed. Add 'end' after its last line."))
    return Program(root, problems, len(lines))
