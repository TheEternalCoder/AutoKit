"""The list of tools. Sidebar, Home cards and placeholder pages all read this."""
from __future__ import annotations

from dataclasses import dataclass

# Stages that are finished. A tool is available when its stage is <= this.
CURRENT_STAGE = 11


@dataclass(frozen=True)
class ToolInfo:
    id: str
    name: str
    icon: str
    stage: int
    summary: str
    features: tuple
    runnable: bool = True      # has a Start/Stop switch
    home: bool = True          # gets a card on the Home page
    hotkey: str | None = None  # default hotkey


TOOLS = (
    ToolInfo(
        "autoclicker", "AutoClicker", "\u25c9", 2,
        "Click on a timer, at the cursor or at fixed points.",
        ("Interval from milliseconds to hours, with random variation",
         "Left, right and middle button; single, double and triple click",
         "Repeat a number of times or until stopped",
         "Click at the cursor, at one position or along a list of points",
         "Hold mode, burst mode and a live click counter"),
        hotkey="f6"),
    ToolInfo(
        "macro", "Macro", "\u25b6", 4,
        "Build the steps as blocks or as simple code (clicks, keys, waits, loops, checks) and run them with one key.",
        ("Record and Stop button that writes the code for you",
         "Blocks to drag and drop, or a code editor: the same macro both ways",
         "Code editor with live error checks and smart tips",
         "Image and pixel color search, and checks that run in the background",
         "Move the mouse by pixels until it touches a target"),
        hotkey="f4"),
    ToolInfo(
        "autopress", "AutoPress", "\u2328", 2,
        "Press or hold keys automatically.",
        ("Key press and hold with exact timing",
         "Toggle mode or hold-to-run mode",
         "Several keys in a sequence",
         "Saved profiles"),
        hotkey="f7"),
    ToolInfo(
        "screenfinder", "Screen Finder", "\u25ce", 3,
        "Find an image, a pixel color or a text on the screen and react to it.",
        ("Image search with tolerance, size and rotation",
         "Pixel check and color search, with a screen eyedropper",
         "Text search with Windows' own text reader",
         "Click, press a key or play a sound when something is found",
         "Move the mouse by pixels until it touches the target"),
        hotkey="f3"),
    ToolInfo(
        "screeninfo", "Screen Info", "\u2316", 3,
        "See the mouse position, pixel color and screen size live.",
        ("Live X/Y position and pixel color",
         "Pick a position or an area with the mouse",
         "Copy values straight into macro code"),
        runnable=False),
    ToolInfo(
        "detector", "Detector", "\U0001f441", 10,
        "When something happens on the screen, in a sound or on the computer: do something.",
        ("Pictures, colors and changes on the screen; sounds; windows; keys; times",
         "Programs, files, the clipboard, the internet, the CPU, the battery",
         "Then: a message, a sound, a key, a click, a tool, the stopwatch, macro code"),
        hotkey="f11"),
    ToolInfo(
        "timing", "Timing", "\u23f1", 10,
        "Stopwatch, timer and your own overlays on top of any game.",
        ("Stopwatch with laps and a saved history (F8)",
         "Timer that beeps, flashes or starts a tool when it ends",
         "Overlays on top of the screen: time, clock, tools, macro values, your text"),
        runnable=False),
    ToolInfo(
        "web", "Web", "\U0001f310", 11,
        "A hidden web browser: open websites and check them, without touching your mouse or keyboard.",
        ("Open a website and see a small live picture of it",
         "Click and type in it, inside the hidden page only",
         "Macros: WebOpen, WebHas, WaitForWebText, WebClick, WebType ...",
         "Detector: a website shows a text (or changes)"),
        runnable=False),
    ToolInfo(
        "imagelibrary", "Image Library", "\u25a3", 6,
        "Keep the pictures your macros look for on the screen.",
        ("Capture a picture from the screen",
         "Give pictures names instead of numbers",
         "Pictures are saved together with the macro"),
        runnable=False, home=False),
)

_BY_ID = {t.id: t for t in TOOLS}


def get(tool_id: str) -> ToolInfo:
    return _BY_ID[tool_id]


def available(tool: ToolInfo) -> bool:
    return tool.stage <= CURRENT_STAGE
