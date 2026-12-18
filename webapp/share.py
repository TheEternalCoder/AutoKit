"""Share and Import: a profile as one file (Name.autokit), for a friend or another PC.

Share packs the settings together with everything they use: the pictures of the Image Library,
the recorded sounds and your own keys. Private things stay out: the Discord link is never part
of it, and your user folder is written as ~.
Import first says what is in the file and what it can do. It is added to the profiles only when
you say so, and nothing in it starts by itself.

The same packing is used for your own profiles, so a profile still works after its pictures
were deleted from the library.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import zlib
from pathlib import Path

from core import keys, paths, profiles
from core.imagelib import LibraryError, check_name, name_code, rename_code

FORMAT = 1
EXT = ".autokit"
TOOLS = {"macro": "Macro", "detector": "Detector", "autoclicker": "AutoClicker", "autopress": "AutoPress",
         "screenfinder": "Screen Finder"}
MAX_TEXT = 20 * 1024 * 1024       # (a call from the page can be 24 MB)
MAX_SOUND = 11 * 32000            # samples: a recorded sound is at most 10 seconds
PICTURE_REFS = re.compile(r'(?:SearchForImage|WaitForImage|MoveUntilTouch)\(\s*("(?:[^"\\]|\\.)*"|\d+)', re.I)
_PICTURE_BY_NAME = re.compile(r"(?:SearchForImage|WaitForImage|MoveUntilTouch)\(\s*[A-Za-z_]", re.I)
_SOUND_REFS = re.compile(r'WaitForRecordedSound\(\s*"((?:[^"\\]|\\.)*)"', re.I)
_TEXTS = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_DISCORD = re.compile(r"https?://(?:\w+\.)*discord(?:app)?\.com/api/(?:v\d+/)?webhooks/[^\s\"'\\]*", re.I)


class ShareError(ValueError):
    """Something the user should read (shown as it is)."""


# ------------------------------------------------------------------------------ looking inside
def _rules(data) -> list:
    rules = data.get("rules") if isinstance(data, dict) else None
    return [r for r in rules if isinstance(r, dict)] if isinstance(rules, list) else []


def _trigger(rule) -> dict:
    return rule["trigger"] if isinstance(rule.get("trigger"), dict) else {}


def _actions(rule) -> list:
    actions = rule.get("actions")
    return [a for a in actions if isinstance(a, dict)] if isinstance(actions, list) else []


def _code_places(tool_id: str, data: dict) -> list:
    """Every dict in `data` whose "code" is macro code."""
    if tool_id == "macro":
        places = [data]
    else:
        places = [a for r in _rules(data) for a in _actions(r) if a.get("type") == "macro"]
    return [p for p in places if isinstance(p.get("code"), str)]


def _picture_keys(tool_id: str, data: dict, library) -> list:
    """The names of the library pictures that are used here (each one once)."""
    found = [t["image"] for t in map(_trigger, _rules(data)) if t.get("type") == "image" and t.get("image")]
    names = {i["name"].lower() for i in library.items()}
    for place in _code_places(tool_id, data):
        code = _strip_notes(place["code"])
        found += [k.strip('"') if k.startswith('"') else int(k) for k in PICTURE_REFS.findall(code)]
        if _PICTURE_BY_NAME.search(code):            # SearchForImage(Pic): the name is somewhere else in the code
            found += [t for t in _TEXTS.findall(code) if t.lower() in names]
    out: dict = {}
    for key in found:
        item = library.resolve(key)
        if item is not None:
            out[item["name"]] = True
    return list(out)


def _sound_keys(tool_id: str, data: dict) -> list:
    found = [str(t.get("sound") or "") for t in map(_trigger, _rules(data)) if t.get("type") == "sound_match"]
    for place in _code_places(tool_id, data):
        found += _SOUND_REFS.findall(_strip_notes(place["code"]))
    return [s for s in dict.fromkeys(s.strip() for s in found) if s]


def _sound_path(name: str) -> Path | None:
    """The file of a recorded sound (None for a name that is no file name)."""
    name = str(name).strip()
    if not name or name in (".", "..") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        return None
    return paths.sub_dir("sounds") / f"{name}.npy"


def _walk(value, change):
    """The same data with every text changed by `change`."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_walk(v, change) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v, change) for k, v in value.items()}
    return value


# ------------------------------------------------------------------------------ packing
def complete(ctl, tool_id: str, data: dict) -> dict:
    """A copy of a tool's settings together with everything they use. The pictures are
    written by name: a number is only right in the library of this moment."""
    data = copy.deepcopy(data)
    for extra in ("id", "pictures", "sounds", "own_keys"):      # (id: the macro tab it came from)
        data.pop(extra, None)
    own_keys = ctl.keys.export_for(data)
    if tool_id in ("macro", "detector"):
        names = {str(i["id"]): i["name"] for i in ctl.library.items()}
        for place in _code_places(tool_id, data):
            place["code"] = name_code(place["code"], names)
        for t in map(_trigger, _rules(data)):
            if t.get("type") == "image":
                t["image"] = names.get(str(t.get("image")), t.get("image"))
        pictures = ctl.library.export(_picture_keys(tool_id, data, ctl.library))
        if pictures:
            data["pictures"] = pictures
        sounds = [s for s in map(_pack_sound, _sound_keys(tool_id, data)) if s]
        if sounds:
            data["sounds"] = sounds
    if own_keys:
        data["own_keys"] = own_keys
    return data


def _pack_sound(name: str):
    path = _sound_path(name)
    try:
        import numpy as np
        clip = np.load(path)
        raw = (np.clip(np.asarray(clip, np.float32).ravel()[:MAX_SOUND], -1, 1) * 32767).astype("<i2").tobytes()
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        return None
    return {"name": name, "data": base64.b64encode(zlib.compress(raw, 6)).decode("ascii")}


def _unpack_sound(entry):
    """(name, samples) of a sound in a file, or None. (Plain numbers: nothing in it can run.)"""
    try:
        import numpy as np
        name = str(entry["name"]).strip()[:30]
        if _sound_path(name) is None:
            return None
        raw = zlib.decompressobj().decompress(base64.b64decode(entry["data"]), MAX_SOUND * 2)
        clip = np.frombuffer(raw[:len(raw) // 2 * 2], "<i2").astype(np.float32) / 32767
    except (ImportError, KeyError, TypeError, ValueError, zlib.error):
        return None
    return (name, clip) if len(clip) else None


def _home_fix():
    """Your user folder -> ~ (it has your Windows name in it, and another PC does not have it)."""
    home = str(Path.home())
    if len(home) < 6:
        return lambda text: text
    parts = [re.escape(p) for p in re.split(r"[\\/]+", home) if p]
    lead = r"(?<![\w])" if re.match(r"[A-Za-z]:", home) else r"(?<![\w.])/"
    pattern = re.compile(lead + r"[\\/]+".join(parts) + r"(?![\w.-])", re.I)
    return lambda text: pattern.sub("~", text)


def pack(ctl, tool_id: str, name: str, data: dict) -> dict:
    """What the Share button needs: {"text": the file, "filename", "name", "inside": [lines], "notes": [lines]}."""
    if tool_id not in TOOLS or not isinstance(data, dict):
        raise ShareError("These settings cannot be shared.")
    name = profiles.good_name(name)
    data = complete(ctl, tool_id, data)
    notes = []
    if tool_id == "screenfinder":
        _pack_finder_picture(data, notes)
    links = []
    cleaned = _walk(data, lambda t: _DISCORD.sub(lambda m: links.append(1) or "(a Discord link was here)", t)
                    if "discord" in t.lower() else t)
    home = _home_fix()
    data = _walk(cleaned, home)
    if links:
        notes.append("A Discord link was taken out of it: a link like that is only for you.")
    if data != cleaned:
        notes.append("Your user folder is written as ~ in it (so your Windows name is not in the file).")
    notes.append("Not in the file: your Discord link, your other settings and your other profiles.")
    text = json.dumps({"autokit": FORMAT, "made_with": paths.VERSION, "tool": tool_id, "name": name, "data": data},
                      ensure_ascii=False, indent=1)
    if len(text.encode("utf-8")) > MAX_TEXT:
        raise ShareError("This is too big to share: the pictures in it are more than 20 MB together.")
    return {"text": text, "filename": name + EXT, "name": name, "notes": notes, "inside": inside(tool_id, data)}


def _pack_finder_picture(data: dict, notes: list) -> None:
    path = data.pop("image", "")
    if data.get("mode") == "A pixel color" or not isinstance(path, str) or not path:
        data["image"] = ""
        return
    p = Path(path)
    data["image"] = ""
    try:
        raw = p.read_bytes()
    except OSError:
        notes.append("Its picture is missing on this PC, so it is not in the file.")
        return
    if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp") and len(raw) <= 15 * 1024 * 1024:
        data["picture_file"] = {"name": p.name, "data": base64.b64encode(raw).decode("ascii")}


# ------------------------------------------------------------------------------ reading a file
def unpack(text) -> dict:
    """The content of a shared file, checked: {"tool", "name", "made_with", "data"}."""
    wrong = "This is not an AutoKit file. Choose a file that was made with Share (its name ends with .autokit)."
    if not isinstance(text, str) or not text.strip():
        raise ShareError(wrong)
    if len(text) > MAX_TEXT:
        raise ShareError("This file is too big.")
    try:
        obj = json.loads(text.lstrip("﻿"))
    except (ValueError, RecursionError):
        raise ShareError(wrong) from None
    if not isinstance(obj, dict) or isinstance(obj.get("autokit"), bool) or not isinstance(obj.get("autokit"), int):
        raise ShareError(wrong)
    made_with = re.sub(r"[^\w. +-]", "", str(obj.get("made_with") or ""))[:20]
    if obj["autokit"] > FORMAT:
        raise ShareError(f"This file was made with a newer AutoKit{f' ({made_with})' if made_with else ''}. Update AutoKit to open it.")
    tool_id, data = obj.get("tool"), obj.get("data")
    if tool_id not in TOOLS or not isinstance(data, dict):
        raise ShareError("This file is damaged, or it is for a tool that this AutoKit does not have.")
    data = {str(k): v for k, v in data.items() if k != "id"}
    data["own_keys"] = _clean_keys(data.get("own_keys"))
    for what in ("pictures", "sounds"):
        data[what] = [p for p in data.get(what) or [] if isinstance(p, dict)] if isinstance(data.get(what), list) else []
    for extra in ("own_keys", "pictures", "sounds"):
        if not data[extra]:
            del data[extra]
    if tool_id == "macro" and not isinstance(data.get("code"), str):
        raise ShareError("This file is damaged: there is no macro in it.")
    if tool_id == "detector":
        data["rules"] = _clean_rules(data.get("rules"))
        if not data["rules"]:
            raise ShareError("This file is damaged: there is no detector in it.")
    name = profiles.clean_name(obj["name"].lstrip("./\\ ") if isinstance(obj.get("name"), str) else "") or f"Shared {TOOLS[tool_id]}"
    return {"tool": tool_id, "name": name, "made_with": made_with, "data": data}


def _clean_rules(rules) -> list:
    """The detectors of a file in the right form, with only what this AutoKit knows."""
    from core.engines.detector import ACTIONS, MAX_RULES, TRIGGERS
    out = []
    for r in rules if isinstance(rules, list) else []:
        if isinstance(r, dict) and isinstance(_trigger(r).get("type"), str) and _trigger(r)["type"] in TRIGGERS:
            actions = [a for a in _actions(r) if isinstance(a.get("type"), str) and a["type"] in ACTIONS]
            out.append(dict(r, name=str(r.get("name") or "Detector")[:40], actions=actions[:10]))
    return out[:MAX_RULES]


def _clean_keys(part) -> dict:
    """Only well-formed keys, names and combos (the rest is left out)."""
    if not isinstance(part, dict):
        return {}

    def rows(name, *need):
        value = part.get(name)
        out = []
        for c in value if isinstance(value, list) else []:
            if isinstance(c, dict) and isinstance(c.get("label"), str) and 0 < len(c["label"]) <= 40 \
                    and all(isinstance(c.get(k), t) for k, t in need):
                out.append(c)
        return out[:100]
    custom = [{"name": keys.norm(c["label"]), "label": c["label"], "vk": c["vk"] & 0xFF, "scan": c["scan"] & 0xFFFF, "ext": bool(c.get("ext"))}
              for c in rows("custom", ("vk", int), ("scan", int))]
    combos = [{"label": c["label"], "combo": c["combo"][:80]} for c in rows("combos", ("combo", str))]
    labels = part.get("labels")
    labels = {k[:40]: v for k, v in list(labels.items())[:200] if isinstance(k, str) and isinstance(v, str) and 0 < len(v) <= 40} \
        if isinstance(labels, dict) else {}
    out = {"custom": custom, "labels": labels, "combos": combos}
    return out if any(out.values()) else {}


# ------------------------------------------------------------------------------ in words
def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _names(names, most: int = 5) -> str:
    names = [str(n)[:40] for n in names]
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def inside(tool_id: str, data: dict) -> list:
    """What is in it, one line each."""
    out = []
    if tool_id == "macro":
        out.append(f"The macro code: {_n(len(str(data.get('code', '')).rstrip().splitlines()) or 1, 'line')}")
    elif tool_id == "detector":
        rules = _rules(data)
        out.append(f"{_n(len(rules), 'detector')}: {_names(r.get('name') or 'Detector' for r in rules)}")
    else:
        out.append(f"The settings of {TOOLS[tool_id]}")
    if data.get("picture_file"):
        out.append("The picture it looks for")
    pictures = [p for p in data.get("pictures") or [] if isinstance(p, dict)]
    if pictures:
        out.append(f"{_n(len(pictures), 'picture')}: {_names(p.get('name', '?') for p in pictures)}")
    sounds = [s for s in data.get("sounds") or [] if isinstance(s, dict)]
    if sounds:
        out.append(f"{_n(len(sounds), 'recorded sound')}: {_names(s.get('name', '?') for s in sounds)}")
    own = data.get("own_keys") or {}
    labels = [c["label"] for c in own.get("custom", [])] + [c["label"] for c in own.get("combos", [])] + list(own.get("labels", {}).values())
    if labels:
        out.append(f"Names of keys and combos: {_names(labels)}")
    return out


_DOES = (       # (what it does, the commands that do it)
    ("clicks", "leftclick rightclick middleclick mousedown mouseup drag"),
    ("moves the mouse", "movemouse movemouseby jitter movemouseuntiltouch moveuntiltouch drag"),
    ("presses keys", "press keydown keyup hotkey"),
    ("types text", "type"),
    ("looks at the screen", "searchforimage waitforimage searchforcolor waitforcolor getpixelcolor checkpixel moveuntiltouch waitforchange"),
    ("reads what you copied (the clipboard)", "getclipboard"),
    ("changes what you copied (the clipboard)", "setclipboard"),
    ("brings windows to the front", "focuswindow"),
    ("sees some of the keys you press", "waitforkey iskeydown"),
    ("looks for files in a folder", "waitforfile"),
    ("starts your Detector", "detectorstart detectoron"),
)
_WINDOWS_KEY = re.compile(r"(?<![\w])(?:win|windows|cmd|super|meta|lwin|rwin|left_?\s?win(?:dows)?|right_?\s?win(?:dows)?|win_r|cmd_[lr]|vk5[bc]|vk9[12]|start)(?![\w])", re.I)


def _strip_notes(code: str) -> str:
    """The code without its notes (# ...): a word in a note does nothing."""
    out = []
    for line in code.splitlines():
        in_text, k = False, 0
        while k < len(line):
            ch = line[k]
            if ch == "\\" and in_text:
                k += 1
            elif ch == '"':
                in_text = not in_text
            elif ch == "#" and not in_text and not re.match(r"#[0-9a-fA-F]{3,8}\b", line[k:]):
                break
            k += 1
        out.append(line[:k])
    return "\n".join(out)


def does(tool_id: str, data: dict) -> dict:
    """{"does": [what it can do], "warn": [what to look at first]} - shown before an import."""
    can: dict = {}
    typed: list = []
    win_key = False
    combos = [c["combo"] for c in (data.get("own_keys") or {}).get("combos", [])]
    win_keys = {c["label"].lower() for c in (data.get("own_keys") or {}).get("custom", []) if c["vk"] in (0x5B, 0x5C) or c["scan"] in (0x5B, 0x5C)}
    for combo in combos:
        win_key = win_key or _is_windows(combo)

    def of_code(code: str) -> None:
        nonlocal win_key
        code = _strip_notes(code)
        words = {w.lower() for w in re.findall(r"([A-Za-z]+)\s*\(", code)}
        for text, commands in _DOES:
            if words & set(commands.split()):
                can[text] = True
        if words & {"press", "keydown", "hotkey"} and (_WINDOWS_KEY.search(code) or any(k in code.lower() for k in win_keys)):
            win_key = True
        typed.extend(re.findall(r'\bType\s*\(\s*"((?:[^"\\\n]|\\.)*)"', code, re.I))
        typed.extend(re.findall(r'\bSetClipboard\s*\(\s*"((?:[^"\\\n]|\\.)*)"', code, re.I))

    if tool_id == "macro":
        of_code(data["code"])
    elif tool_id == "autoclicker":
        can["clicks"] = True
        if str(data.get("where", "")).lower().startswith("fixed") or data.get("points"):
            can["moves the mouse"] = True
    elif tool_id == "autopress":
        can["presses keys"] = True
        win_key = win_key or _is_windows(json.dumps(data.get("keys"), ensure_ascii=False).replace('"', " "))
    elif tool_id == "screenfinder":
        can["looks at the screen"] = True
        actions = data.get("actions") if isinstance(data.get("actions"), list) else []
        for a in (a for a in actions if isinstance(a, dict)):
            kind, value = str(a.get("kind", "")).lower(), str(a.get("value", ""))
            for word, text in (("click", "clicks"), ("move", "moves the mouse"), ("press key", "presses keys"), ("type", "types text")):
                if word in kind:
                    can[text] = True
            if kind == "type text":
                typed.append(value)
            elif kind == "press key":
                win_key = win_key or _is_windows(value)
    for r in _rules(data) if tool_id == "detector" else []:
        kind = _trigger(r).get("type")
        text = {"image": "looks at the screen", "pixel": "looks at the screen", "color": "looks at the screen", "change": "looks at the screen",
                "mic": "listens to your microphone (only how loud it is)", "loud": "listens to the sound of this PC",
                "sound_match": "listens to the sound of this PC", "key": "sees some of the keys you press",
                "clipboard": "reads what you copied (the clipboard)", "file": "looks for files in a folder"}.get(kind)
        if text:
            can[text] = True
        for a in _actions(r):
            kind = a.get("type")
            text = {"click": "clicks", "key": "presses keys", "type": "types text", "tool": "starts or stops your other tools",
                    "screenshot": "saves pictures of the screen on this PC", "discord": "sends messages to your Discord (with your own link)"}.get(kind)
            if text:
                can[text] = True
            if kind == "type":
                typed.append(str(a.get("text", "")))
            elif kind == "key":
                win_key = win_key or _is_windows(str(a.get("key", "")))
            elif kind == "macro":
                of_code(str(a.get("code", "")))
    warn = []
    if win_key:
        warn.append("It can press the Windows key, and with it open programs. Look at it closely before you start it.")
    typed = [t for t in dict.fromkeys(t.strip() for t in typed) if t]
    if typed:
        warn.append("It types: " + ", ".join(f'"{t[:60]}{"..." if len(t) > 60 else ""}"' for t in typed[:4])
                    + (f" and {len(typed) - 4} more" if len(typed) > 4 else ""))
    return {"does": list(can), "warn": warn}


def _is_windows(combo: str) -> bool:
    if _WINDOWS_KEY.search(combo):
        return True
    for part in keys.split_combo(combo):
        try:
            if keys.canonical_part(part) in ("win", "win_r"):
                return True
        except (ValueError, TypeError):
            pass
    return False


def look(text) -> dict:
    """For the question before an import: what is in the file and what it can do."""
    f = unpack(text)
    tool_id, data = f["tool"], f["data"]
    code = data["code"] if tool_id == "macro" else "\n\n".join(
        f"# {r.get('name') or 'Detector'}\n{a['code']}" for r in _rules(data) for a in _actions(r)
        if a.get("type") == "macro" and isinstance(a.get("code"), str)) if tool_id == "detector" else ""
    return {"tool": tool_id, "tool_name": TOOLS[tool_id], "name": f["name"], "made_with": f["made_with"],
            "inside": inside(tool_id, data), "code": code[:200_000], **does(tool_id, data)}


# ------------------------------------------------------------------------------ taking it in
def adopt(ctl, tool_id: str, data: dict, problems: list) -> dict:
    """The pictures and sounds of a file go into your library. When you already have another
    picture with that name, the new one gets a free name, and the file's code follows."""
    data = copy.deepcopy(data)
    new_names: dict = {}
    kept = []
    mine = {ctl.library.digest(i): i for i in ctl.library.items()}
    for p in data.get("pictures") or []:
        try:
            name = check_name(p["name"])
            raw = base64.b64decode(p["data"])
            item = mine.get(hashlib.sha1(raw).hexdigest())           # the same picture is here already
            have = ctl.library.resolve(name)
            if have is not None and ctl.library.digest(have) == hashlib.sha1(raw).hexdigest():
                item = have
            item = item or ctl.library.add_bytes(name, raw, str(p.get("ext") or ".png"))
            if item["name"].lower() != name.lower():
                new_names[name] = item["name"]
            kept.append(dict(p, name=item["name"]))
        except (KeyError, TypeError, ValueError, LibraryError):
            problems.append(f'The picture "{str(p.get("name", "?"))[:40]}" in the file cannot be used.')
    if "pictures" in data:
        data["pictures"] = kept
    for old, new in new_names.items():
        for place in _code_places(tool_id, data):
            place["code"] = rename_code(place["code"], old, new)
        for t in map(_trigger, _rules(data)):
            if t.get("type") == "image" and str(t.get("image", "")).lower() == old.lower():
                t["image"] = new
    for old, new in add_sounds(data.get("sounds"), problems).items():
        for place in _code_places(tool_id, data):
            place["code"] = rename_code(place["code"], old, new)
        for t in map(_trigger, _rules(data)):
            if t.get("type") == "sound_match" and str(t.get("sound", "")).strip().lower() == old.lower():
                t["sound"] = new
        for s in data.get("sounds") or []:
            if str(s.get("name", "")).strip().lower() == old.lower():
                s["name"] = new
    if tool_id == "screenfinder":
        picture = data.pop("picture_file", None)
        data["image"] = ""                    # (never a path from somebody else's file)
        if isinstance(picture, dict):
            r = ctl.tools["screenfinder"].save_image(str(picture.get("name") or "picture.png"), str(picture.get("data") or ""))
            if r.get("ok"):
                data["image"] = r["path"]
            else:
                problems.append("The picture in the file cannot be used.")
    return data


def add_sounds(sounds, problems=None, only_missing: bool = False) -> dict:
    """Adds recorded sounds. Returns {name in the file: its new name} where a name was taken
    (with `only_missing` a sound you already have by that name is left as it is)."""
    renamed = {}
    for entry in sounds if isinstance(sounds, list) else []:
        got = _unpack_sound(entry) if isinstance(entry, dict) else None
        if got is None:
            if problems is not None:
                problems.append("A recorded sound in the file cannot be used.")
            continue
        import numpy as np
        name, clip = got
        path, n = _sound_path(name), 2
        while path.exists():
            if only_missing or _same_sound(path, clip):
                break
            path, n = _sound_path(f"{name[:26]} {n}"), n + 1
        else:
            try:
                np.save(path, clip)
            except OSError:
                if problems is not None:
                    problems.append(f'The sound "{name}" could not be saved.')
                continue
        if path.stem != name:
            renamed[name] = path.stem
    return renamed


def _same_sound(path: Path, clip) -> bool:
    import numpy as np
    try:
        mine = np.load(path).ravel()
        return len(mine) == len(clip) and float(np.abs(mine - clip).max()) < 2e-3
    except (OSError, ValueError, TypeError):
        return False


def add(ctl, text) -> dict:
    """Import: puts it into the profiles (under a free name)."""
    f = unpack(text)
    problems: list = []
    data = adopt(ctl, f["tool"], f["data"], problems)
    taken = {n.lower() for n in profiles.list_profiles(f["tool"])}
    name, n = f["name"], 2
    while name.lower() in taken:
        name, n = f"{f['name'][:54]} ({n})", n + 1
    name = profiles.save_profile(f["tool"], name, data)
    return {"tool": f["tool"], "tool_name": TOOLS[f["tool"]], "name": name, "problems": problems}
