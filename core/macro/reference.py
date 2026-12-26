"""The macro language reference: the data for the editor's Insert menu and autocomplete,
and the readable text file ("Export command list...") for people and for AI assistants.

Everything comes from the command table (commands.py), so the menu, the file, the
checker and the runtime always agree.
"""
from __future__ import annotations

import re

from .commands import _COMMANDS, BUILTINS, KIND_TEXT, LATER_COMMANDS, _show_default, default_text

GROUP_ORDER = ("Mouse", "Keyboard", "Time", "Screen", "Windows", "Timing", "Detector", "Tools", "Discord", "Web", "Values", "Other")

# "|" marks where the cursor goes after inserting
BLOCKS = [
    {"name": "if", "insert": "if Mouse.X > 500:\n    |\nend", "help": "Run the lines inside only when the condition is true."},
    {"name": "if / else", "insert": "if Count < 10:\n    |\nelse:\n    \nend",
     "help": "One part when the condition is true, the other part when it is not."},
    {"name": "else if", "insert": "else if Count = 5:\n    |",
     "help": "Another condition inside an if block (after its first part, before else)."},
    {"name": "repeat", "insert": "repeat 10:\n    |\nend", "help": "Run the lines inside a number of times."},
    {"name": "while", "insert": "while Count < 10:\n    |\nend", "help": "Run the lines inside again and again while the condition is true."},
    {"name": "loop", "insert": "loop:\n    |\n    Wait(100)\nend",
     "help": "Run the lines inside forever, until the macro is stopped (or break)."},
    {"name": "break", "insert": "break", "help": "Leave the repeat / while / loop block you are in."},
    {"name": "continue", "insert": "continue", "help": "Skip to the next round of the repeat / while / loop block."},
    {"name": "stop", "insert": "stop", "help": "Stop the whole macro here."},
    {"name": "always (background check)", "insert": 'always(100).if |CheckPixel(960x540, #FF0000):\n    LeftClick()\nend',
     "help": "Checked in the background every 100 ms while the rest of the macro runs. When it is true, the lines "
             "inside run. always(100, once) runs them only the first time; always(100, interrupt) makes the main "
             "code wait while they run."},
    {"name": "always value (kept up to date)", "insert": 'Enemy = Always(200).SearchForImage("|Enemy")',
     "help": "The variable is updated in the background every 200 ms, so the rest of the macro can read it at "
             "any time."},
    {"name": "together (at the same time)", "insert": 'together:\n    Press("W", 2000)|\n    MoveMouse(800x400, 300)\nend',
     "help": "Every line inside starts at the same time. The block ends when all of them have ended."},
    {"name": "lock (no interruptions)", "insert": "lock:\n    |\nend",
     "help": "While the lines inside run, the always parts wait (nothing gets in between)."},
    {"name": "find a picture and click it", "insert": 'Found = WaitForImage("|Picture name", 5000)\nif Found:\n    MoveMouse(Found)\n    LeftClick()\nend',
     "help": "Wait up to 5 seconds for a picture from the Image Library, then click its middle."},
    {"name": "function", "insert": "function ClickAt(Spot):\n    MoveMouse(Spot)|\n    LeftClick()\nend",
     "help": "Give a name to some lines, then use them anywhere: ClickAt(750x550). The values in () are the "
             "function's own; they do not change the variables outside."},
    {"name": "function that gives back a value", "insert": "function Double(N):\n    return N * 2|\nend",
     "help": "return gives a value back to the line that used the function: X = Double(21) makes X 42."},
    {"name": "return", "insert": "return |", "help": "Leave the function here (and give back a value, if one is written)."},
    {"name": "variable", "insert": "Count = |0", "help": "Keep a value under a name, to use and change later."},
    {"name": "note", "insert": "# |", "help": "A note for people: the rest of the line is ignored."},
]

KEYS_TEXT = ('letters and digits ("W", "5"), F1 to F24, Enter, Space, Tab, Backspace, Delete, Esc, Up, Down, '
             "Left, Right, Home, End, Page Up, Page Down, Insert, Shift, Ctrl, Alt, Windows, Num 0 to Num 9, "
             "Num Enter, Volume Up, Play / Pause, Print Screen and every other key (see KEY NAMES at the end), "
             'and combos joined with + like "Ctrl+Shift+S". Upper/lower case, spaces and _ do not matter.')


def _key_names(w) -> None:
    """Every key name, by group, with the user's own names and combos."""
    from ..keys import REGISTRY
    w("KEY NAMES")
    w("---------")
    w('Write a key the way it is shown here, inside quotes: Press("Page Up"). Settings > Configure keys')
    w("shows them all, renames them, adds keys the app does not know, and makes combos.")
    groups: dict = {}
    for info, _label in REGISTRY.all_keys():
        groups.setdefault(info.group, []).append(REGISTRY.code_name(info.name))
    for group, labels in groups.items():
        w(f"{group}: " + ", ".join(labels))
    combos = REGISTRY.config()["combos"]
    if combos:
        w("Your combos: " + ", ".join(f'{c["label"]} ({c["combo"]})' for c in combos))
    w("")


def _call_part(example: str, name: str) -> str:
    """'Wait(Random(100, 300))', 'Random' -> 'Random(100, 300)'"""
    m = re.search(re.escape(name) + r"\(", example, re.I)
    if not m:
        return name + "()"
    depth, i = 0, m.end() - 1
    in_text = False
    while i < len(example):
        ch = example[i]
        if ch == '"':
            in_text = not in_text
        elif not in_text and ch == "(":
            depth += 1
        elif not in_text and ch == ")":
            depth -= 1
            if depth == 0:
                return example[m.start():i + 1]
        i += 1
    return example[m.start():]


def command_data(c) -> dict:
    call = _call_part(c.example, c.name)
    inside = call[len(c.name) + 1:-1]
    return {
        "name": c.name, "group": c.group, "usage": c.usage(), "help": c.help, "example": c.example,
        "insert": f"{c.name}(|{inside})" if inside else f"{c.name}(|)",
        "returns": c.returns, "variadic": c.variadic, "flags": list(c.flags),
        "params": [{"name": p.name, "kind": p.kind, "text": KIND_TEXT.get(p.kind, p.kind) + ("" if p.required else f" (default {default_text(p.default)})"),
                    "default": None if p.required else _show_default(p.default)} for p in c.params],
    }


def reference_data() -> dict:
    groups = []
    for g in GROUP_ORDER:
        groups.append({"name": g, "items": [command_data(c) for c in _COMMANDS if c.group == g]})
    return {
        "groups": groups,
        "blocks": BLOCKS,
        "builtins": [f"{obj.capitalize()}.{prop.capitalize()}" for obj, props in BUILTINS.items() for prop in props],
        "later": sorted(v[0] for v in LATER_COMMANDS.values()),
    }


def reference_text(version: str = "") -> str:
    out: list = []
    w = out.append
    w("AutoKit macro language - command reference")
    w("=" * 50)
    if version:
        w(f"App version: {version}")
    w("")
    w("This file lists everything an AutoKit macro can do. It is written to be read by")
    w("people and by AI assistants: give it to an AI together with what you want the macro to")
    w("do, and ask it to write the macro code. Paste the code into the Macro page (sidebar ->")
    w("Macro). The editor checks it while you type.")
    w("")
    w("THE BASICS")
    w("----------")
    for line in (
        "One command or statement per line. Names and keywords are not case-sensitive",
        "  (leftclick = LeftClick = LEFTCLICK).",
        "# starts a note (a comment): the rest of the line is ignored.",
        "Numbers: 5, 2.5, -3. Times are milliseconds: Wait(500). 2s, 1.5m, 1h and 300ms also work.",
        "Screen positions: 750x550 = 750 pixels from the left edge, 550 from the top (real pixels).",
        "  Offsets for MoveMouseBy: 50x-20 = 50 to the right, 20 up.",
        "Colors: #FF8800 or RGB(255, 136, 0).",
        'Text goes in double quotes: "hello". Inside text: \\" is a quote, \\\\ a backslash,',
        "  \\n a new line, \\t a tab.",
        "Variables: Count = 0, later Count = Count + 1. A name starts with a letter or _ and may",
        "  contain letters, digits and _.",
        'Math: + - * / %. Text + anything joins them: "Count: " + Count. Positions can be added',
        "  and subtracted: Mouse.Position + 10x0.",
        "Compare: = (or ==), !=, <, >, <=, >=, X between 700 and 800, Title contains \"Roblox\".",
        "  Combine with and, or, not. The values true and false.",
        "Always there: " + ", ".join(f"{o.capitalize()}.{p.capitalize()}" for o, ps in BUILTINS.items() for p in ps) + ".",
        "  A position has .X and .Y, a color has .R, .G and .B.",
        "Commands that give back a value can be used inside other values: Wait(Random(100, 300)).",
        "Values can be given by name at the end: LeftClick(2, delay=100).",
        "Pictures: the searches use pictures from the Image Library (sidebar), by name in quotes",
        '  ("Play button") or by number. Add them there with "Take from the screen".',
        "A search gives back a found spot (a position, the middle of what was found) or false:",
        '  Found = SearchForImage("Play button"), then: if Found: ... MoveMouse(Found) ... end.',
        "  Found + 20x0 is 20 pixels to the right of it; Found.X and Found.Y are its numbers.",
        "Keys are written as text: " + KEYS_TEXT,
    ):
        w(("  " if line.startswith("  ") else "- ") + line.strip())
    w("")
    w("BLOCKS")
    w("------")
    w("A line that opens a block ends with ':'. The word end closes the last open block.")
    w("Indenting the lines inside (4 spaces) is not required, but makes the code easy to read.")
    w("")
    for b in BLOCKS:
        if b["name"] in ("variable", "note"):
            continue
        w(f"{b['name']}")
        w(f"    {b['help']}")
        for line in b["insert"].replace("|", "...").split("\n"):
            w("        " + line)
        w("")
    w("RUNNING A MACRO")
    w("---------------")
    w("- The Run card: Once, a number of Times, or Loop until stopped.")
    w("- F4 starts and stops the macro. Esc stops everything at once.")
    w("- Keys and mouse buttons the macro still holds are let go when it ends.")
    w("- A loop without any Wait gets a warning (it would use a whole CPU core).")
    w("- F2 records the mouse and keyboard and writes the code for you.")
    w("")
    w("COMMANDS")
    w("--------")
    w("name(value, value=default, ...): values with '=' have a default and can be left out.")
    w("")
    for g in GROUP_ORDER:
        w(f"== {g} ==")
        w("")
        for c in _COMMANDS:
            if c.group != g:
                continue
            w(c.usage() + (f"   -> gives back {c.returns}" if c.returns else ""))
            w(f"    {c.help}")
            for p in c.params:
                default = "" if p.required else f" (default {default_text(p.default)})"
                w(f"    {p.name}: {KIND_TEXT.get(p.kind, p.kind)}{default}")
            for f in c.flags:
                w(f"    {f}: an optional word at the end")
            if c.variadic:
                w("    any number of values, separated by commas")
            w(f"    Example: {c.example}")
            w("")
    w("BACKGROUND PARTS: always, together, lock")
    w("----------------------------------------")
    for line in (
        "always(100).if Condition:   checked every 100 ms while the rest of the macro runs; when the",
        "                            condition is true, the lines inside run (alongside the main code).",
        "always(100):                runs the lines inside every 100 ms.",
        "always(100, once).if ...:   only the first time the condition is true.",
        "always(100, interrupt).if ...:  the main code waits (at its next line, or in a Wait) while the",
        "                            lines inside run, then goes on where it was.",
        "Enemy = Always(200).SearchForImage(\"Enemy\")   a value kept up to date every 200 ms.",
        "together: ... end           every line inside starts at the same time; it ends when all ended.",
        "lock: ... end               while these lines run, no always part starts (nothing in between).",
        "The always parts start when the macro reaches their line, and stop when the macro ends.",
        "Without a time, always means every 100 ms. The fastest is always(10).",
    ):
        w("    " + line)
    w("")
    w("FUNCTIONS")
    w("---------")
    for line in (
        "function ClickAt(Spot):     a function: a name for some lines. Use it like a command:",
        "    MoveMouse(Spot)             ClickAt(750x550)",
        "    LeftClick()",
        "end",
        "function Double(N):         return gives a value back: X = Double(21) makes X 42.",
        "    return N * 2",
        "end",
        "- Functions are written at the top level (not inside another block), anywhere in the code:",
        "  a function can be used above the line that defines it.",
        "- The values in () belong to the function. Other variables are shared with the macro.",
        "- A function can use itself (at most 200 at once).",
    ):
        w("    " + line)
    w("")
    w("HELP WHILE IT RUNS")
    w("------------------")
    for line in (
        "- Pause (F10 or the button) stops the macro before its next line; Next line runs one line;",
        "  Continue goes on. The Variables tab shows every variable and its value, live.",
        "- Test mode (in the Run card): the macro runs, but nothing is really clicked, pressed or",
        "  typed - every action is written in the Log instead. Reading the screen is real.",
        "- Tips (💡) in the Problems tab: not mistakes, ways to make the code shorter or clearer.",
    ):
        w(line)
    w("")
    later = sorted(v[0] for v in LATER_COMMANDS.values())
    if later:
        w("NOT AVAILABLE YET (coming in later versions)")
        w("--------------------------------------------")
        w("Commands: " + ", ".join(later) + ".")
        w("Do not use these yet: the editor marks them as errors.")
        w("")
    w("A COMPLETE EXAMPLE")
    w("------------------")
    for line in (
        "# Click a spot 5 times with a little randomness, then report.",
        "Count = 0",
        "repeat 5:",
        "    MoveMouse(Jitter(750x550, 3), 900)   # move there at 900 pixels per second",
        "    LeftClick()",
        "    Count = Count + 1",
        "    Wait(Random(200, 400))               # wait 200-400 ms",
        "end",
        "if Mouse.X between 700 and 800:",
        '    Log("Still near the spot after", Count, "clicks")',
        "else:",
        '    Notify("The mouse moved away")',
        "end",
    ):
        w("    " + line)
    w("")
    from .examples import EXAMPLES
    w("MORE EXAMPLES (Macro page > Examples)")
    w("-------------------------------------")
    for ex in EXAMPLES:
        w(f"== {ex['name']} ==")
        w(ex["about"])
        w("")
        for line in ex["code"].rstrip("\n").split("\n"):
            w("    " + line)
        w("")
    _key_names(w)
    return "\n".join(out)


EXAMPLE_IN_TEXT = (
    "Count = 0\nrepeat 5:\n    MoveMouse(Jitter(750x550, 3), 900)\n    LeftClick()\n    Count = Count + 1\n"
    "    Wait(Random(200, 400))\nend\nif Mouse.X between 700 and 800:\n"
    '    Log("Still near the spot after", Count, "clicks")\nelse:\n    Notify("The mouse moved away")\nend\n'
)
