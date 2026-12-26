"""Turns macro text into tokens. Case does not matter for names and keywords."""
from __future__ import annotations

from dataclasses import dataclass

from .values import Color, MacroError, Position

KEYWORDS = {"if", "else", "end", "repeat", "while", "loop", "break", "continue", "stop",
            "and", "or", "not", "between", "contains", "true", "false",
            "together", "lock", "always", "function", "return"}
TIME_UNITS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000}
TWO_CHAR = {"!=", "<=", ">=", "=="}
ONE_CHAR = set("+-*/%()=<>,.:")


@dataclass
class Token:
    kind: str      # NUM, STR, POS, COLOR, NAME, KW, OP, END (end of line)
    value: object  # number, text, Position, Color, lower-case name, operator
    col: int       # 1-based column, for messages
    text: str = ""  # the original spelling (names keep their case for messages)
    note: int = -1  # only the END token: where the line's note starts (or the length of the line)


def _is_value_end(tok) -> bool:
    """Can this token end a value? Then a following '-' is a minus, not a sign."""
    if tok is None:
        return False
    if tok.kind in ("NUM", "STR", "POS", "COLOR", "NAME"):
        return True
    if tok.kind == "KW" and tok.value in ("true", "false"):
        return True
    return tok.kind == "OP" and tok.value == ")"


def _ends_here(tok) -> bool:
    """No value can follow this token, so a "#" after it starts a note."""
    return _is_value_end(tok) or (tok.kind == "OP" and tok.value == ":") or (
        tok.kind == "KW" and tok.value in ("end", "stop", "break", "continue", "else", "loop", "lock", "together"))


def _read_number(text: str, i: int):
    """Digits with an optional decimal part. Returns (number text, next index)."""
    j = i
    n = len(text)
    while j < n and text[j].isdecimal():
        j += 1
    if j < n - 1 and text[j] == "." and text[j + 1].isdecimal():
        j += 1
        while j < n and text[j].isdecimal():
            j += 1
    return text[i:j], j


def _num(s: str):
    return float(s) if "." in s else int(s)


def tokenize_line(text: str, line: int) -> list:
    tokens: list = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r":
            i += 1
            continue
        col = i + 1
        if ch == "#":
            # #FF8800 is a color where a value can stand: after "(", ",", "=", "if" ... Anywhere
            # else it starts a note, even when it looks like a color: X = 5  #decade
            hexpart = text[i + 1:i + 7]
            after = text[i + 7:i + 8]
            if tokens and not _ends_here(tokens[-1]) and len(hexpart) == 6 and all(c in "0123456789abcdefABCDEF" for c in hexpart) \
                    and not (after.isalnum() or after == "_"):
                tokens.append(Token("COLOR", Color(int(hexpart[0:2], 16), int(hexpart[2:4], 16),
                                                   int(hexpart[4:6], 16)), col, text[i:i + 7]))
                i += 7
                continue
            break  # a comment: ignore the rest of the line
        if ch == '"':
            j, out = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, "\\" + nxt))
                    j += 2
                    continue
                out.append(text[j])
                j += 1
            if j >= n:
                raise MacroError(line, 'This text has no closing quote ("). Example: Type("hello")')
            tokens.append(Token("STR", "".join(out), col, text[i:j + 1]))
            i = j + 1
            continue
        # a number, maybe a position (750x550, 50x-20) or a time (2s, 1.5m, 300ms)
        sign_start = ch == "-" and i + 1 < n and text[i + 1].isdecimal() and not _is_value_end(
            tokens[-1] if tokens else None)
        if ch.isdecimal() or sign_start:
            start = i
            if sign_start:
                i += 1
            first, i = _read_number(text, i)
            sx = "-" + first if sign_start else first
            # position: <num>x<num>, the second number may be negative
            if i < n and text[i] in "xX":
                k = i + 1
                neg = k < n and text[k] == "-"
                if neg:
                    k += 1
                if k < n and text[k].isdecimal():
                    second, k2 = _read_number(text, k)
                    if not (k2 < n and (text[k2].isalnum() or text[k2] == "_")):
                        if "." in first or "." in second:
                            raise MacroError(line, f"A position uses whole pixels, like 750x550 (column {col}).")
                        tokens.append(Token("POS", Position(int(sx), -int(second) if neg else int(second)),
                                            col, text[start:k2]))
                        i = k2
                        continue
            # time: number directly followed by ms / s / m / h
            for unit in ("ms", "s", "m", "h"):
                if text[i:i + len(unit)].lower() == unit and not (
                        i + len(unit) < n and (text[i + len(unit)].isalnum() or text[i + len(unit)] == "_")):
                    value = _num(sx) * TIME_UNITS[unit]
                    if isinstance(value, float) and value.is_integer():
                        value = int(value)
                    tokens.append(Token("NUM", value, col, text[start:i + len(unit)]))
                    i += len(unit)
                    break
            else:
                if i < n and (text[i].isalpha() or text[i] == "_"):
                    j = i
                    while j < n and (text[j].isalnum() or text[j] == "_"):
                        j += 1
                    raise MacroError(line, f"'{text[start:j]}' is not a number or a name. Names cannot "
                                           "start with a digit.")
                tokens.append(Token("NUM", _num(sx), col, text[start:i]))
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            word = text[i:j]
            low = word.lower()
            tokens.append(Token("KW" if low in KEYWORDS else "NAME", low, col, word))
            i = j
            continue
        two = text[i:i + 2]
        if two in TWO_CHAR:
            tokens.append(Token("OP", "=" if two == "==" else two, col, two))
            i += 2
            continue
        if ch in ONE_CHAR:
            tokens.append(Token("OP", ch, col, ch))
            i += 1
            continue
        raise MacroError(line, f"Unexpected character '{ch}' (column {col}).")
    tokens.append(Token("END", None, n + 1, note=i))
    return tokens


def code_part(text: str) -> str:
    """The code of a line without its note ("# ..."), and no spaces around it."""
    try:
        return text[:tokenize_line(text, 0)[-1].note].strip()
    except MacroError:
        return text.strip()
