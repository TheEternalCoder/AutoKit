"""Several macros, each with its own name and hotkey, and the last versions of their code.

settings "macros":  {"current": id, "list": [{id, name, hotkey, code, repeat, count}, ...]}
The macro that is open in the editor is also kept in "tools.macro", where AutoKit always had
its one macro: an older version of the app still finds it there (and what it changes there is
taken over at the next start).

Versions: data/macro_versions/<id>.json holds the last 20 states of a macro's code. One is
kept before the code is replaced (a profile, a recording, an example ...), at each start of a
changed macro, and now and then while you write.
"""
from __future__ import annotations

import logging
import re
import time

from core import paths, storage
from core.hotkeys import normalize_combo, pretty_combo

log = logging.getLogger(__name__)

MAX_MACROS = 50
MAX_VERSIONS = 20
MAX_NAME = 40
WRITING_EVERY = 600        # seconds between two versions that are kept just because you write
FIELDS = ("code", "repeat", "count")


class MacroShelf:
    def __init__(self, ctl):
        self.ctl = ctl
        self._written: dict = {}        # id -> when the last version was kept (time.time)
        data = ctl.settings.get("macros")
        data = data if isinstance(data, dict) else {}
        self.list: list = []
        for m in data.get("list") if isinstance(data.get("list"), list) else []:
            if not isinstance(m, dict) or not isinstance(m.get("code"), str) or len(self.list) >= MAX_MACROS:
                continue
            mid = str(m.get("id") or "")
            if not re.fullmatch(r"[a-z0-9]{1,20}", mid) or self.find(mid):
                mid = self._new_id()
            hotkey = m.get("hotkey") if isinstance(m.get("hotkey"), str) else ""
            self.list.append({"id": mid, "name": self._free_name(m.get("name")), "hotkey": normalize_combo(hotkey) if hotkey else "",
                              "code": m["code"], "repeat": str(m.get("repeat") or "Once"), "count": str(m.get("count") or "10")})
        now = ctl.settings.get("tools.macro")
        now = now if isinstance(now, dict) and isinstance(now.get("code"), str) else None
        self.current = str(data.get("current") or "")
        if not self.list:
            from .controller import DEFAULT_CODE
            self.list.append(dict({"id": "m1", "name": "Macro 1", "hotkey": "", "code": DEFAULT_CODE, "repeat": "Once", "count": "10"},
                                  **self._fields(now or {})))
        if not self.find(self.current):
            self.current = self.list[0]["id"]
        open_one = self.find(self.current)
        if now is not None and now["code"] != open_one["code"]:       # an older AutoKit changed it
            self.keep(self.current, "Before an older version of AutoKit changed it")
            open_one.update(self._fields(now))
        self._store()

    # -- small helpers --------------------------------------------------------------------------------
    @staticmethod
    def _fields(data: dict) -> dict:
        return {k: str(data[k]) for k in FIELDS if isinstance(data.get(k), (str, int, float))}

    def find(self, mid):
        return next((m for m in self.list if m["id"] == mid), None)

    def _new_id(self) -> str:
        n = 1
        while self.find(f"m{n}") or (self._file(f"m{n}")).is_file():      # (never the versions of a deleted one)
            n += 1
        return f"m{n}"

    def _free_name(self, name, but=None) -> str:
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:MAX_NAME]
        taken = {m["name"].lower() for m in self.list if m["id"] != but}
        if name and name.lower() not in taken:
            return name
        base, n = name or "Macro", 2 if name else 1
        while True:
            end = f" {n}"
            one = base[:MAX_NAME - len(end)].rstrip() + end
            if one.lower() not in taken:
                return one
            n += 1

    def _store(self) -> None:
        self.ctl.settings.set("macros", {"current": self.current, "list": self.list})

    def state(self) -> dict:
        """What the page shows: the tabs (without the code of the others)."""
        return {"current": self.current, "max": MAX_MACROS,
                "list": [{"id": m["id"], "name": m["name"], "hotkey": m["hotkey"],
                          "key": pretty_combo(m["hotkey"]) if m["hotkey"] else "",
                          "lines": m["code"].count("\n") + 1 if m["code"].strip() else 0} for m in self.list]}

    def push(self) -> None:
        self.ctl.push({"t": "macros", "tool": "macro", "macros": self.state()})

    def label(self, mid) -> str:
        """The macro's name when there is more than one (else there is nothing to tell apart)."""
        m = self.find(mid)
        return m["name"] if m is not None and len(self.list) > 1 else ""

    # -- the code ----------------------------------------------------------------------------------------
    def saved(self, data: dict) -> dict:
        """The page saves what is in the editor. Returns what belongs into "tools.macro"."""
        mid = str(data.get("id") or self.current)
        rest = {k: v for k, v in data.items() if k != "id"}
        m = self.find(mid)
        if m is None:
            return rest if mid == self.current else {}
        changed = isinstance(rest.get("code"), str) and rest["code"] != m["code"]
        m.update(self._fields(rest))
        if changed:
            first = self._written.setdefault(mid, time.time())
            if time.time() - first >= WRITING_EVERY:
                self.keep(mid, "While you were writing")
        self._store()
        return rest if mid == self.current else {}

    def data(self, mid) -> dict:
        """A macro's settings the way the Macro tool uses them."""
        m = self.find(mid)
        base = self.ctl.tools["macro"].load()
        if m is None or mid == self.current:
            return base
        return dict(base, **{k: m[k] for k in FIELDS})

    def rewrite(self, change) -> None:
        """A picture got a new name or number: the code of every macro follows."""
        for m in self.list:
            m["code"] = change(m["code"])
        self._store()

    # -- the tabs -------------------------------------------------------------------------------------------
    def open(self, mid) -> dict:
        m = self.find(str(mid))
        if m is None:
            return {"ok": False, "message": "That macro is not there any more."}
        tool = self.ctl.tools["macro"]
        base = tool.load()
        self.current = m["id"]
        self._store()
        self.ctl.settings.set("tools.macro", dict(base, **{k: m[k] for k in FIELDS}))
        return {"ok": True, "macro": tool.load(), "macros": self.state()}

    def new(self, name="", code="", like=None) -> dict:
        if len(self.list) >= MAX_MACROS:
            return {"ok": False, "message": f"{MAX_MACROS} macros at most. Delete one first."}
        m = {"id": self._new_id(), "name": self._free_name(name), "hotkey": "", "code": str(code or ""), "repeat": "Once", "count": "10"}
        if like is not None:
            m.update({k: like[k] for k in FIELDS})
        place = next((i for i, x in enumerate(self.list) if x["id"] == self.current), len(self.list) - 1)
        self.list.insert(place + 1 if like is not None else len(self.list), m)
        return self.open(m["id"])

    def duplicate(self, mid) -> dict:
        m = self.find(str(mid))
        return self.new(m["name"], like=m) if m else {"ok": False, "message": "That macro is not there any more."}

    def rename(self, mid, name) -> dict:
        m = self.find(str(mid))
        name = re.sub(r"\s+", " ", str(name or "")).strip()
        if m is None or not name:
            return {"ok": False, "message": "The macro needs a name."}
        if len(name) > MAX_NAME:
            return {"ok": False, "message": f"The name is too long (at most {MAX_NAME} letters)."}
        if any(x["name"].lower() == name.lower() for x in self.list if x is not m):
            return {"ok": False, "message": f'There is already a macro called "{name}".'}
        m["name"] = name
        self._store()
        self.ctl.hotkeys_changed()
        return {"ok": True, "macros": self.state()}

    def delete(self, mid) -> dict:
        m = self.find(str(mid))
        if m is None:
            return {"ok": False, "message": "That macro is not there any more."}
        if len(self.list) == 1:
            return {"ok": False, "message": "One macro always stays. You can empty its code."}
        tool = self.ctl.tools["macro"]
        if tool.runner.running and tool.run_id == m["id"]:
            return {"ok": False, "message": f'"{m["name"]}" is running. Stop it first.'}
        self.keep(m["id"], "Deleted")                 # (the file stays: the code can still be found)
        at = self.list.index(m)
        self.ctl.hotkeys.unregister("macro:" + m["id"])
        self.list.remove(m)
        result = self.open(self.list[min(at, len(self.list) - 1)]["id"]) if self.current == m["id"] else \
            {"ok": True, "macros": self.state()}
        self._store()
        self.ctl.hotkeys_changed()
        return result

    # -- hotkeys ------------------------------------------------------------------------------------------------
    def register_hotkeys(self) -> None:
        for m in self.list:
            self.register(m)

    def register(self, m) -> None:
        name = "macro:" + m["id"]
        self.ctl.hotkeys.unregister(name)
        if m["hotkey"]:
            self.ctl.hotkeys.register(name, m["hotkey"], lambda i=m["id"]: self.ctl.bus.post("macro_hotkey", i),
                                      loose=self.ctl._loose_for(name))

    def set_hotkey(self, mid, combo: str) -> None:
        m = self.find(mid)
        if m is not None:
            m["hotkey"] = combo
            self._store()
            self.register(m)
            self.push()

    def rows(self) -> list:
        """For Settings > Hotkeys."""
        return [{"name": "macro:" + m["id"], "group": "Macros", "label": f'"{m["name"]}": start and stop',
                 "combo": m["hotkey"], "default": ""} for m in self.list]

    # -- versions -----------------------------------------------------------------------------------------------------
    @staticmethod
    def _file(mid: str):
        return paths.sub_dir("macro_versions") / f"{mid}.json"

    def versions(self, mid) -> list:
        data = storage.read_json(self._file(str(mid)), []) if re.fullmatch(r"[a-z0-9]{1,20}", str(mid)) else []
        return [v for v in data if isinstance(v, dict) and isinstance(v.get("code"), str)][:MAX_VERSIONS] if isinstance(data, list) else []

    def keep(self, mid, why: str, code=None) -> bool:
        """Keeps the macro's code as a version (unless the newest one is the same)."""
        m = self.find(str(mid))
        code = code if isinstance(code, str) else (m["code"] if m else "")
        if m is None or not code.strip():
            return False
        self._written[m["id"]] = time.time()
        old = self.versions(m["id"])
        if old and old[0]["code"] == code:
            return False
        old.insert(0, {"t": int(time.time()), "why": str(why)[:60], "code": code})
        try:
            storage.write_json_atomic(self._file(m["id"]), old[:MAX_VERSIONS])
        except OSError:
            log.exception("Could not keep a version of the macro")
            return False
        return True

    def version_list(self, mid) -> list:
        out = []
        for n, v in enumerate(self.versions(mid)):
            code = v["code"]
            first = next((line.strip() for line in code.split("\n") if line.strip()), "")
            out.append({"n": n, "t": v.get("t", 0), "why": str(v.get("why", "")), "lines": code.count("\n") + 1, "first": first[:60]})
        return out

    def code_of(self, mid) -> str:
        m = self.find(str(mid))
        return m["code"] if m is not None else ""

    def version_code(self, mid, n) -> str:
        all_ = self.versions(mid)
        return all_[int(n)]["code"] if 0 <= int(n) < len(all_) else ""


def for_ai(code: str, name: str, problems: list, last_error: str = "") -> str:
    """One text with everything an AI needs to help with a macro: the language, the code and
    what is wrong with it."""
    from core.macro.reference import reference_text
    out = ["I write a macro for AutoKit, a Windows app with its own small macro language. An AI does not know this "
           "language, so the whole language is below. Please use only what is in it.",
           "When you change my macro, answer with the whole new macro in one code block.", "",
           f"=== MY MACRO{f' ({name})' if name else ''} ===", code.rstrip() or "(it is empty: I want to write a new one)", ""]
    bad = [p for p in problems if p.level != "tip"]
    if bad or last_error:
        out.append("=== WHAT IS WRONG ===")
        out += [f"Line {p.line} ({p.level}): {p.text}" for p in bad[:30]]
        if last_error:
            out.append(f"When it ran: {last_error}")
        out.append("")
    out += ["=== THE MACRO LANGUAGE ===", reference_text(paths.VERSION).strip(), "",
            "=== MY QUESTION ===", "(write here what the macro should do, or what does not work)"]
    return "\n".join(out) + "\n"
