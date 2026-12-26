"""V2.4.0: the macro commands for the hidden web browser (core/hiddenweb.py): open a website, read
it, wait for a text, click and type in it, find a picture in it, take a picture of it.

The hidden browser never touches your mouse, keyboard or windows: everything happens inside the
hidden page. The Web page shows the same page, so you can watch what a macro does there.
In test mode, what changes something in the website (WebClick, WebType, WebPress, WebClickAt,
WebScroll, WebScript) is only written in the Log; opening and reading websites is done.
"""
from __future__ import annotations

from ..validation import number_in
from .appcmds import _app
from .values import MacroError, Position, Spot

WEB_W, WEB_H = 1280, 800              # the hidden page's size (core/hiddenweb.py)


def _web(rt, cmd: str, fn):
    """Runs fn() (it can take a while: a website loads) and waits for it, so that Stop still works.
    The hidden browser's problems become the macro's error, with the command's name."""
    import threading
    from ..hiddenweb import WebError
    box: dict = {}
    done = threading.Event()

    def work():
        try:
            box["value"] = fn()
        except BaseException as exc:          # (given to the macro below)
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=work, name="macro-web", daemon=True).start()
    while not done.wait(0.05):
        rt.check_stop()
    exc = box.get("error")
    if isinstance(exc, WebError):
        raise MacroError(rt.line, f"{cmd}: {exc}") from None
    if exc is not None:
        raise exc
    return box.get("value")


def _tab(rt, cmd: str):
    """The hidden browser's page "main" (it starts the browser when it is not running)."""
    app = _app(rt, cmd)
    try:
        get = app.web_tab
    except AttributeError:
        raise MacroError(rt.line, f"{cmd} works in the app's window only (not here).") from None
    return _web(rt, cmd, get)


def _testing(rt, cmd: str, what: str) -> bool:
    """Test mode: the action is only written in the Log."""
    app = _app(rt, cmd)
    if getattr(app, "testing", False):
        app._write(what)
        return True
    return False


def _open(rt, a):
    cmd = "WebOpen"
    timeout = a["timeout"] / 1000.0
    if not 1 <= timeout <= 300:
        raise MacroError(rt.line, f"{cmd}: the timeout is from 1 second (1s) to 5 minutes (5m).")
    tab = _tab(rt, cmd)
    _web(rt, cmd, lambda: tab.open(a["url"], timeout))
    return True


def _text(rt, a):
    tab = _tab(rt, "WebText")
    return _web(rt, "WebText", lambda: tab.text(str(a["css"]).strip()))


def _has(rt, a):
    want = " ".join(str(a["text"]).split()).lower()
    if not want:
        raise MacroError(rt.line, "WebHas: write the text to look for.")
    tab = _tab(rt, "WebHas")
    return want in " ".join(_web(rt, "WebHas", tab.text).split()).lower()


def _wait_text(rt, a):
    cmd = "WaitForWebText"
    want = " ".join(str(a["text"]).split()).lower()
    if not want:
        raise MacroError(rt.line, f"{cmd}: write the text to wait for.")
    every = a["reload"] / 1000.0
    if every and every < 5:
        raise MacroError(rt.line, f"{cmd}: load it again at most every 5 seconds (5s): websites do not like more.")
    timeout = a["timeout"] / 1000.0
    tab = _tab(rt, cmd)
    started = last = rt.now()
    while True:
        if want in " ".join(_web(rt, cmd, tab.text).split()).lower():
            return True
        now = rt.now()
        if timeout and now - started >= timeout:
            return False
        if every and now - last >= every:
            _web(rt, cmd, tab.reload)
            last = rt.now()
            continue
        rt.wait(500 if not timeout else max(1.0, min(500.0, (started + timeout - now) * 1000)))


def _click(rt, a):
    what = str(a["what"]).strip()
    if not what:
        raise MacroError(rt.line, "WebClick: write the text of the button or link (or a CSS selector, like #buy).")
    if _testing(rt, "WebClick", f'Click "{what}" in the website'):
        return True
    tab = _tab(rt, "WebClick")
    return _web(rt, "WebClick", lambda: tab.click(what)) is not None


def _type(rt, a):
    text, into = str(a["text"]), str(a["into"]).strip()
    if _testing(rt, "WebType", f'Type "{text}" in the website' + (f' (into "{into}")' if into else "")):
        return True
    tab = _tab(rt, "WebType")
    return bool(_web(rt, "WebType", lambda: tab.type(text, into)))


def _press(rt, a):
    key = str(a["key"]).strip()
    if _testing(rt, "WebPress", f"Press {key} in the website"):
        return
    tab = _tab(rt, "WebPress")
    _web(rt, "WebPress", lambda: tab.press(key))


def _scroll(rt, a):
    amount = a["amount"]
    if not -20000 <= amount <= 20000:
        raise MacroError(rt.line, "WebScroll: the amount is from -20000 to 20000 pixels (negative: up).")
    if _testing(rt, "WebScroll", f"Scroll the website {'down' if amount >= 0 else 'up'} {abs(amount):g} pixels"):
        return
    tab = _tab(rt, "WebScroll")
    _web(rt, "WebScroll", lambda: tab.scroll(amount))


def _click_at(rt, a):
    p = a["position"]
    if not (0 <= p.x <= 1280 and 0 <= p.y <= 800):
        raise MacroError(rt.line, "WebClickAt: the position is in the website's picture: 0x0 to 1280x800.")
    if _testing(rt, "WebClickAt", f"Click the website at {p.x}x{p.y}"):
        return
    tab = _tab(rt, "WebClickAt")
    _web(rt, "WebClickAt", lambda: tab.click_at(p.x, p.y))


def _script(rt, a):
    code = str(a["code"])
    if not code.strip():
        raise MacroError(rt.line, "WebScript: write the JavaScript to run.")
    if _testing(rt, "WebScript", f"Run JavaScript in the website: {code[:60]}"):
        return ""
    tab = _tab(rt, "WebScript")
    got = _web(rt, "WebScript", lambda: tab.js(code))
    if isinstance(got, bool):
        return "true" if got else "false"
    if got is None:
        return ""
    if isinstance(got, float) and got.is_integer():
        got = int(got)
    if isinstance(got, (list, dict)):
        import json
        return json.dumps(got, ensure_ascii=False)
    return str(got)


def _number(rt, a):
    cmd = "WebNumber"
    css = str(a["css"]).strip()
    tab = _tab(rt, cmd)
    text = _web(rt, cmd, lambda: tab.text(css))
    value = number_in(text)
    if value is None:
        where = f'"{css}"' if css else "the website"
        raise MacroError(rt.line, f"{cmd}: there is no number in {where} (its text: \"{' '.join(text.split())[:60]}\").")
    return value


def _shot(rt, cmd):
    import cv2
    import numpy as np
    tab = _tab(rt, cmd)
    png = _web(rt, cmd, lambda: tab.picture("png"))
    return png, cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)


def _look_image(rt, a, cmd):
    from .. import vision
    from . import screen as scr
    _pic, variants = scr._picture(rt, a["image"], cmd)
    _png, page = _shot(rt, cmd)
    hit = vision.find_image(page, variants, scr._accuracy(rt, a["accuracy"], cmd), rt.stop)
    if hit is None:
        return False
    return Spot(int(hit[0]), int(hit[1]), round(float(hit[2]), 3))


def _find_image(rt, a):
    return _look_image(rt, a, "WebFindImage")


def _wait_image(rt, a):
    timeout = a["timeout"] / 1000.0
    started = rt.now()
    while True:
        found = _look_image(rt, a, "WebWaitForImage")
        if found is not False:
            return found
        if timeout and rt.now() - started >= timeout:
            return False
        rt.wait(500)


def _part(rt, a, cmd, page):
    """The part of the website's picture between from and to (V2.5.0)."""
    f, t = a["from"], a["to"]
    x1, y1 = max(0, min(f.x, t.x)), max(0, min(f.y, t.y))
    x2, y2 = min(page.shape[1], max(f.x, t.x)), min(page.shape[0], max(f.y, t.y))
    if x2 - x1 < 2 or y2 - y1 < 2:
        raise MacroError(rt.line, f"{cmd}: the area is too small (the website's picture is 0x0 to 1280x800).")
    return page[y1:y2, x1:x2].copy()


def _screenshot(rt, a):
    import cv2
    _png, page = _shot(rt, "WebScreenshot")
    ok, data = cv2.imencode(".png", _part(rt, a, "WebScreenshot", page))
    try:
        return _app(rt, "WebScreenshot").web_screenshot(data.tobytes())
    except OSError as exc:
        raise MacroError(rt.line, f"WebScreenshot: {exc}") from None


def _take_picture(rt, a):
    cmd = "WebTakePicture"
    _png, page = _shot(rt, cmd)
    part = _part(rt, a, cmd, page)
    if getattr(_app(rt, cmd), "testing", False):
        _app(rt, cmd)._write(f'Save a picture of the website in the Image Library as "{str(a["name"]).strip()}"')
        return str(a["name"]).strip()
    try:
        item = _app(rt, cmd).take_picture(str(a["name"]).strip(), part)
    except Exception as exc:          # a wrong name, a full disk ...
        raise MacroError(rt.line, f"{cmd}: {exc}") from None
    if rt.images is not None and item.get("path"):    # usable at once in this macro
        rt.images[item["name"].lower()] = (item["name"], item["path"])
        rt.images[str(item["id"])] = (item["name"], item["path"])
    return item["name"]


def _select(rt, a):
    option, into = str(a["option"]).strip(), str(a["into"]).strip()
    if not option:
        raise MacroError(rt.line, 'WebSelect: write the option to choose, like WebSelect("Large").')
    if _testing(rt, "WebSelect", f'Choose "{option}" in the website' + (f' (in "{into}")' if into else "")):
        return True
    tab = _tab(rt, "WebSelect")
    return bool(_web(rt, "WebSelect", lambda: tab.select(option, into)))


def _count(rt, a):
    css = str(a["css"]).strip()
    if not css:
        raise MacroError(rt.line, 'WebCount: write a CSS selector, like WebCount(".item").')
    tab = _tab(rt, "WebCount")
    return _web(rt, "WebCount", lambda: tab.count(css))


def commands(Command, P):
    g = "Web"
    return [
        Command("WebOpen", [P("url", "text"), P("timeout", "time", 30000)],
                "Open a website in AutoKit's hidden browser (no window: your mouse and keyboard are not touched; the Web page "
                "shows it). It waits until the website is loaded. If it cannot be opened, the macro stops with the reason.",
                'WebOpen("https://www.example.com")', _open, g, waits=True),
        Command("WebText", [P("css", "text", "")],
                "Gives back all the text of the website (or of one part of it: a CSS selector, like #price).",
                'Price = WebText("#price")', _text, g, returns="text"),
        Command("WebNumber", [P("css", "text", "")],
                "Gives back the first number in the text of a part of the website (a CSS selector, like #price), or of all "
                'of it: "Price: 1,299.50 coins" gives 1299.5. If there is no number, the macro stops with the reason.',
                'if WebNumber("#price") < 20:\n    Notify("Cheap now!")\nend', _number, g, returns="number"),
        Command("WebHas", [P("text", "text")], "Does the website show this text? (Upper and lower case do not matter.)",
                'InStock = WebHas("In stock")', _has, g, returns="bool"),
        Command("WaitForWebText", [P("text", "text"), P("timeout", "time", 0), P("reload", "time", 0)],
                "Wait until the website shows a text. reload: load the website again every so often (5 seconds or more; "
                "0 = never). Gives back true, or false if the timeout passed. Timeout 0 = no limit.",
                'WaitForWebText("In stock", 1h, 1m)', _wait_text, g, returns="bool", waits=True),
        Command("WebClick", [P("what", "text")],
                "Click a button or a link of the website, by its text (or a CSS selector, like #buy). Only in the hidden page. "
                "Gives back false if there is no such thing.", 'WebClick("Accept all")', _click, g, returns="bool", waits=True),
        Command("WebType", [P("text", "text"), P("into", "text", "")],
                "Type into a box of the website: into = the box's label, placeholder or name (empty: the box with the cursor). "
                "What was in the box is replaced. Gives back false if there is no such box.",
                'WebType("gaming mouse", "Search")\nWebPress("Enter")', _type, g, returns="bool"),
        Command("WebPress", [P("key", "text")],
                'Press a key in the website: "Enter", "Tab", "Escape", "Backspace", "Delete", "Space", "Up", "Down", "Left", '
                '"Right", "PageUp", "PageDown", "Home" or "End".', 'WebPress("Enter")', _press, g, waits=True),
        Command("WebScroll", [P("amount", "number", 600)], "Scroll the website down by some pixels (negative: up).",
                "WebScroll(1200)", _scroll, g),
        Command("WebBack", [], "Go back to the page before. Gives back false if there is none.", "WebBack()",
                lambda rt, a: _web(rt, "WebBack", _tab(rt, "WebBack").back), g, returns="bool", waits=True),
        Command("WebReload", [], "Load the website again (to see what is new on it). It waits until it is loaded.", "WebReload()",
                lambda rt, a: _web(rt, "WebReload", _tab(rt, "WebReload").reload), g, waits=True),
        Command("WebURL", [], "Gives back the website's address (after links, it can be another one).", "Log(WebURL())",
                lambda rt, a: _web(rt, "WebURL", _tab(rt, "WebURL").where)[0], g, returns="text"),
        Command("WebTitle", [], "Gives back the website's title.", "Log(WebTitle())",
                lambda rt, a: _web(rt, "WebTitle", _tab(rt, "WebTitle").where)[1], g, returns="text"),
        Command("WebFindImage", [P("image", "image"), P("accuracy", "number", 85)],
                "Look for a picture of the Image Library in the website (its picture is 1280 x 800). Gives back where it is "
                "(in the website), or false. Click there with WebClickAt.", 'Spot = WebFindImage("Play button")\nif Spot:\n'
                "    WebClickAt(Spot)\nend", _find_image, g, returns="spot"),
        Command("WebClickAt", [P("position", "position")],
                "Click the website at a position of its picture (0x0 to 1280x800), like one from WebFindImage.",
                "WebClickAt(640x400)", _click_at, g, waits=True),
        Command("WebScript", [P("code", "text")],
                "Run JavaScript in the website and give back its answer as text (a number becomes text too: for a number "
                "of the website, use WebNumber).",
                'Count = WebScript("document.querySelectorAll(\'.item\').length")', _script, g, returns="text"),
        Command("WebScreenshot", [P("from", "position", Position(0, 0)), P("to", "position", Position(WEB_W, WEB_H))],
                "Save a picture of the website (or of a part of it: from and to, in the website's 1280 x 800 picture) in the "
                "folder \"screenshots\" of AutoKit's data folder. Gives back the file's path (DiscordSend can send it).",
                'File = WebScreenshot()\nDiscordSend("The website now", File)', _screenshot, g, returns="text"),
        Command("WebTakePicture", [P("name", "text"), P("from", "position", Position(0, 0)), P("to", "position", Position(WEB_W, WEB_H))],
                "Save a picture of the website (or of a part of it) in the Image Library, with this name (if it is taken: "
                "Name 2 ...). It can be used at once. Gives back its name.", 'WebTakePicture("Shop button", 100x200, 300x260)',
                _take_picture, g, returns="text"),
        Command("WebWaitForImage", [P("image", "image"), P("timeout", "time", 0), P("accuracy", "number", 85)],
                "Wait until a picture of the Image Library shows up in the website. Gives back where it is (in the website), "
                "or false if the timeout passed first (0 = no limit).", 'Spot = WebWaitForImage("Play button", 30s)\nif Spot:\n'
                "    WebClickAt(Spot)\nend", _wait_image, g, returns="spot", waits=True),
        Command("WebSelect", [P("option", "text"), P("into", "text", "")],
                "Choose an option of a list box in the website, by its text. into: the list's label or name (empty: the list "
                "with the cursor, or the only list). Gives back false if there is no such list or option.",
                'WebSelect("Large", "Size")', _select, g, returns="bool"),
        Command("WebCount", [P("css", "text")], "How many parts of the website fit a CSS selector (like .item or img).",
                'Items = WebCount(".product")', _count, g, returns="number"),
        Command("WebClose", [], "Close the website, and the hidden browser if no detector uses it: then it forgets "
                "everything (it starts again, empty, with the next WebOpen). It also closes by itself after 5 minutes "
                "without use.", "WebClose()",
                lambda rt, a: _app(rt, "WebClose").web_close(), g),
    ]

