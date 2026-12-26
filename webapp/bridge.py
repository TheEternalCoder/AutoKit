"""The connection between the page (JavaScript) and Python.

Page -> Python: the page calls `pywebview.api.<name>(...)`; pywebview runs the method of
the same name on `Api`, on one of its own threads. Every method that touches app state
hands the work to the app thread (loop.call), so nothing needs locks.

Python -> page: `Pusher.push(message)` from any thread. Messages are collected and sent
in one batch at most every 30 ms (`bat.receive([...])` in the page), so a fast macro
that logs thousands of lines cannot flood the window. When nothing happens, the
sending thread sleeps: no CPU.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

log = logging.getLogger(__name__)
BATCH_GAP = 0.03  # seconds between two sends to the page


class Pusher:
    def __init__(self, send=None):
        self._send = send          # function(js_code) - set when the window exists
        self._queue: list = []
        self._lock = threading.Lock()
        self.sleeping = False      # there is no window at all yet: nothing is kept for it
        self._wake = threading.Event()
        self._last = 0.0
        self.count = 0             # how many messages so far; each one carries its number ("_n")
        self._alive = True
        self._thread = threading.Thread(target=self._run, name="page-pusher", daemon=True)
        self._thread.start()

    def connect(self, send, raw: bool = False) -> None:
        """send(text): with raw=True it gets the JSON of the batch (the local-server mode),
        otherwise a line of JavaScript to run in the page (pywebview)."""
        self._raw = raw
        self._send = send
        self._wake.set()

    def disconnect(self) -> None:
        self._send = None

    def push(self, message: dict) -> None:
        if self.sleeping:
            return
        with self._lock:
            self.count += 1
            self._queue.append(dict(message, _n=self.count))
        self._wake.set()

    def close(self) -> None:
        self._alive = False
        self._wake.set()

    def take(self) -> list:
        with self._lock:
            batch, self._queue = self._queue, []
        return batch

    def _run(self) -> None:
        while self._alive:
            self._wake.wait()
            self._wake.clear()
            if not self._alive:
                return
            if self._send is None:
                continue  # keep the messages until the page is there (or is back)
            gap = self._last + BATCH_GAP - time.monotonic()
            if gap > 0:
                time.sleep(gap)  # more messages may arrive meanwhile: one batch
            send = self._send
            if send is None:
                continue         # the page went away in this moment: they wait for the next one
            batch = self.take()
            if not batch:
                continue
            self._last = time.monotonic()
            try:
                data = json.dumps(batch)
                send(data if getattr(self, "_raw", False) else "window.bat && bat.receive(" + data + ")")
            except Exception:
                log.exception("Could not send %d message(s) to the page", len(batch))


class Api:
    """What the page may call. Public methods only; arguments and results are JSON."""

    def __init__(self, ctl):
        self._ctl = ctl

    def _call(self, func, *args):
        return self._ctl.loop.call(func, *args)

    # -- start-up -----------------------------------------------------------------------------
    def init(self):
        return self._call(self._ctl.snapshot)

    def page_ready(self, info=None):
        if isinstance(info, dict) and info.get("ms"):
            log.info("Page ready after %.0f ms (page: %s ms)", (time.perf_counter() - self._ctl.t0) * 1000,
                     info.get("ms"))
        self._call(self._ctl.page_ready)
        return True

    # -- settings ----------------------------------------------------------------------------
    def set_setting(self, key, value):
        return self._call(self._ctl.set_setting, str(key), value)

    # -- tools ---------------------------------------------------------------------------------
    def tool_save(self, tool_id, data):
        self._call(lambda: self._ctl.tool(tool_id).save(data))
        return True

    def tool_start(self, tool_id, data=None):
        return self._call(self._ctl.page_start, tool_id, data)

    def tool_stop(self, tool_id):
        return self._call(self._ctl.set_tool_running, tool_id, False)

    def emergency_stop(self):
        self._ctl.appstate.signal_stop_all()
        self._call(self._ctl.emergency_stop)
        return True

    # -- the macro language (pure functions: no need for the app thread) ------------------------
    def macro_check(self, code):
        from core.macro.checker import check
        try:
            problems = check(str(code), self._ctl.screen, self._ctl.library.names())
        except Exception as exc:  # a bug in the checker must never break the editor
            log.exception("The macro check failed")
            return [{"level": "error", "line": 1, "text": f"The check itself failed: {exc}"}]
        return [{"level": p.level, "line": p.line, "text": p.text} for p in problems]

    # -- profiles ---------------------------------------------------------------------------------
    def profile_list(self, tool_id):
        return self._call(self._ctl.profile_list, tool_id)

    def profile_save(self, tool_id, name, data):
        return self._call(self._ctl.profile_save, tool_id, name, data)

    def profile_load(self, tool_id, name):
        return self._call(self._ctl.profile_load, tool_id, name)

    def profile_delete(self, tool_id, name):
        return self._call(self._ctl.profile_delete, tool_id, name)

    def profile_share(self, tool_id, name, data, code_only=False):
        return self._call(self._ctl.profile_share, tool_id, name, data, bool(code_only))

    def share_window(self, name, text):
        return self._ctl.share_window(str(name), str(text))      # (waits for Windows)

    def share_copy(self, name, text):
        return self._ctl.copy_file(str(name), str(text))

    def share_look(self, text, filename=""):
        return self._ctl.share_look(text, str(filename or ""))              # (only reads the text it gets)

    def share_add(self, text, filename=""):
        return self._call(self._ctl.share_add, text, str(filename or ""))

    # -- recording and the command list ------------------------------------------------------------
    # -- the Detector
    def detector_sounds(self):
        from .tools import sound_names
        return self._call(sound_names)

    def detector_record(self, name="", seconds=3):
        from .tools import record_sound
        return self._call(record_sound, self._ctl, str(name), float(seconds or 3))

    def detector_test(self, rule=None):
        return self._call(self._ctl.tools["detector"].test_rule, rule)

    def discord_set(self, link=""):
        return self._call(self._ctl.discord_set, str(link or ""))

    def discord_test(self):
        return self._call(self._ctl.discord_test)

    # (the hidden web browser: not on the app's thread)
    def web_open(self, url=""):
        return self._ctl.web_open(str(url or ""))

    def web_view(self):
        return self._ctl.web_view()

    def web_do(self, what="", value=None):
        return self._ctl.web_do(str(what or ""), value)

    # (these ask Discord: not on the app's thread)
    def discord_bot_set(self, token=""):
        return self._ctl.discord_bot_set(str(token or ""))

    def discord_bot_servers(self):
        return self._ctl.discord_bot_servers()

    def discord_bot_channels(self, server=""):
        return self._ctl.discord_bot_channels(str(server or ""))

    def discord_bot_state(self):
        return self._ctl.discord_bot_state()

    def uninstall(self):
        return self._call(self._ctl.uninstall)

    def start_with_windows(self, on=True):
        return self._call(self._ctl.start_with_windows, bool(on))

    # -- Settings > Backup (saving, choosing and unpacking take a while: not on the app thread)
    def backup_save(self):
        return self._ctl.backup_save()

    def backup_open(self):
        return self._ctl.backup_open()

    def backup_load(self, delete=False):
        return self._ctl.backup_load(bool(delete))

    def backup_undo(self):
        return self._ctl.backup_undo()

    def backup_seen(self):
        return self._ctl.backup_seen()

    def clipboard_text(self):
        """For Paste in the menu of a text box (only the window of pywebview needs it)."""
        from core import winutil
        try:
            return {"ok": True, "text": winutil.get_clipboard()}
        except OSError as exc:
            return {"ok": False, "message": str(exc)}

    def window_full(self, on=True):
        return self._call(self._ctl.window_full, bool(on))

    def windows_list(self):
        return self._ctl.windows_list()          # (asks Windows only: not on the app thread)

    # -- the Timing page
    def timing_state(self):
        return self._call(self._ctl.timing.state)

    def timing_cmd(self, op="", arg=None):
        t = self._ctl.timing
        actions = {"sw_toggle": t.sw_toggle, "sw_lap": t.sw_lap, "sw_reset": t.sw_reset,
                   "timer_toggle": t.timer_toggle, "timer_reset": t.timer_reset, "history_clear": t.history_clear}
        if op in actions:
            return self._call(actions[op])
        if op == "timer_set":
            return self._call(t.timer_set, float(arg or 0))
        if op == "history_delete":
            return self._call(t.history_delete, int(arg or 0))
        if op == "history_text":
            return self._call(t.history_text)
        if op == "overlay_move":
            return self._call(t.overlay_move, bool(arg))
        if op == "test_sound":
            return self._call(t.play, str(arg or "Chime"))
        if op == "flash":
            return self._call(t.hud_flash, str(arg or "AutoKit"))
        raise ValueError("Unknown timing command")

    def timing_hotkey(self, name="", combo=""):
        return self._call(self._ctl.timing.set_hotkey, str(name), str(combo or ""))

    # -- Settings > Configure keys
    def stats_clear(self):
        return self._call(self._ctl.stats.clear)

    def hotkeys_table(self):
        return self._call(self._ctl.hotkey_table)

    def hotkey_set(self, name="", combo=""):
        return self._call(self._ctl.hotkey_set, str(name), str(combo or ""))

    def hotkeys_reset(self):
        return self._call(self._ctl.hotkeys_reset)

    def keys_data(self):
        return self._call(self._ctl.keys.data)

    def keys_update(self, change=None):
        return self._call(self._ctl.keys.update, change if isinstance(change, dict) else {})

    def keys_watch(self, on=True):
        return self._call(self._ctl.keys.watch, bool(on))

    def keys_send_test(self, name=""):
        return self._call(self._ctl.keys.send_test, str(name))

    def macro_pause(self):
        return self._call(self._ctl.tools["macro"].pause)

    def macro_resume(self):
        return self._call(self._ctl.tools["macro"].resume)

    def macro_step(self):
        return self._call(self._ctl.tools["macro"].step)

    def macro_watch(self, on=True):
        return self._call(self._ctl.tools["macro"].watch, bool(on))

    # several macros (the tabs), and the last versions of their code
    def macro_open(self, macro_id):
        return self._call(self._ctl.shelf.open, macro_id)

    def macro_new(self, name="", code=""):
        return self._call(self._ctl.shelf.new, name, code)

    def macro_duplicate(self, macro_id):
        return self._call(self._ctl.shelf.duplicate, macro_id)

    def macro_rename(self, macro_id, name):
        return self._call(self._ctl.shelf.rename, macro_id, name)

    def macro_delete(self, macro_id):
        return self._call(self._ctl.shelf.delete, macro_id)

    def macro_run(self, macro_id):
        return self._call(self._ctl.macro_run, str(macro_id))

    def macro_code(self, macro_id):
        return self._call(self._ctl.shelf.code_of, macro_id)

    def macro_keep(self, macro_id, why="", code=None):
        return self._call(self._ctl.shelf.keep, macro_id, str(why or "Kept"), code)

    def macro_versions(self, macro_id):
        return self._call(self._ctl.shelf.version_list, macro_id)

    def macro_version(self, macro_id, n):
        return self._call(self._ctl.shelf.version_code, macro_id, int(n))

    def macro_for_ai(self, code=""):
        return self._call(self._ctl.macro_for_ai, code)

    # is there a newer AutoKit?
    def update_set(self, on=True):
        return self._call(self._ctl.updates.set_on, bool(on))

    def update_hide(self):
        return self._call(self._ctl.updates.hide)

    def update_ask(self):
        return self._call(self._ctl.updates.ask, True)

    def update_now(self):
        return self._call(self._ctl.updates.update_now)

    def update_cancel(self):
        return self._call(self._ctl.updates.cancel)

    # the games where AutoKit stays off
    def games_set(self, names):
        return self._call(self._ctl.guard.set_games, names)

    def record_start(self, data=None):
        return self._call(self._ctl.record_start, data)

    def record_stop(self):
        return self._call(self._ctl.record_stop)

    def macro_reference_text(self):
        return self._ctl.macro_reference_text()

    # -- the Image Library ---------------------------------------------------------------------------
    def library_list(self):
        return self._ctl.library_list()          # (reads files: not on the app thread)

    def library_add_file(self, name, data_url, filename=""):
        return self._call(self._ctl.library_add_file, name, data_url, filename)

    def library_rename(self, image_id, name):
        return self._call(self._ctl.library_rename, image_id, name)

    def library_delete(self, image_id):
        return self._call(self._ctl.library_delete, image_id)

    def library_capture(self, page, purpose=""):
        return self._call(self._ctl.library_capture, page, purpose)

    def library_test(self, image_id):
        return self._call(self._ctl.library_test, image_id)

    # -- pages, picking and keys ------------------------------------------------------------------
    def page_shown(self, page_id=None):
        return self._call(self._ctl.page_shown, page_id)

    def pick_start(self, page, purpose=""):
        return self._call(self._ctl.pick_start, page, purpose)

    def pick_cancel(self):
        return self._call(self._ctl.pick_cancel)

    def overlay_pick(self, page, kind, purpose=""):
        return self._call(self._ctl.overlay_pick, page, kind, purpose)

    def key_capture(self, page):
        return self._call(self._ctl.key_capture, page)

    def key_capture_cancel(self):
        return self._call(self._ctl.key_capture_cancel)

    def key_check(self, combo):
        return self._call(self._ctl.key_check, combo)

    def key_labels(self, combos):
        return self._call(self._ctl.key_labels, combos)

    def copy_text(self, text, quiet=False):
        return self._call(self._ctl.copy_text, text, bool(quiet))

    def save_file(self, name, text, about="Text file", ext=".txt"):
        """Saves a text where you choose. (Only the window of pywebview uses it: its browser part
        cannot save files itself.) It waits for you, so it never runs on the app thread."""
        from .desktop import ask_where_to_save
        try:
            path = ask_where_to_save(self._ctl.window_hwnd, name, str(about), str(ext))
            if path is None:
                return {"ok": False, "cancelled": True, "message": ""}
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(str(text))
            return {"ok": True, "name": os.path.basename(path)}
        except OSError as exc:
            return {"ok": False, "message": f"It could not be saved: {exc}"}

    def open_place(self, which):
        return self._call(self._ctl.open_place, which)

    # -- Screen Finder's image (reading a big image must not hold up the app thread) ----------------
    def finder_image_save(self, name, data):
        return self._ctl.finder_image_save(name, data)

    def finder_image_info(self, path):
        return self._ctl.finder_image_info(path)

    # -- the page reports its own problems here (they go to the app log) ---------------------------
    def page_error(self, text):
        log.error("Page: %s", str(text)[:2000])
        return True
