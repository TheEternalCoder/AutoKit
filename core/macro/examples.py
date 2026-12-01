"""Example macros (Macro page > Examples): ready to use, and a way to learn the language.
Every example passes the checker with no errors (tests make sure)."""

EXAMPLES = [
    {"name": "Anti-AFK", "about": "Keeps a game from kicking you for being away: now and then it walks a step, "
     "jumps and turns a little, at random times.", "code": '''# Anti-AFK: keeps a game from kicking you for being away.
# Click into the game, press F4 to start. Esc (or F4) stops it.
loop:
    Wait(Random(60000, 150000))          # every 1 to 2.5 minutes
    Step = Random(1, 4)
    if Step = 1:
        Press("W", Random(150, 400))
    else if Step = 2:
        Press("S", Random(150, 400))
    else if Step = 3:
        Press("A", Random(150, 400))
    else:
        Press("D", Random(150, 400))
    end
    Wait(Random(200, 600))
    Press("Space")                       # a jump
    MoveMouseBy(Position(Random(-80, 80), 0), 600, raw)   # turn a little (raw: games see it)
end
'''},
    {"name": "Clicker with a human rhythm", "about": "Clicks where the mouse is, with small random pauses, "
     "so it does not look like a robot.", "code": '''# Clicks where the mouse is, 8 to 12 times a second, with a short break now and then.
loop:
    repeat Random(20, 40):
        LeftClick(1, Random(20, 40))
        Wait(Random(60, 110))
    end
    Wait(Random(300, 900))               # a short break
end
'''},
    {"name": "Click when a color appears", "about": "Waits for a color (a button that lights up ...) and clicks "
     "it, again and again.", "code": '''# Waits for a color on the screen and clicks it. Change the color to yours:
# Screen Info (sidebar) shows the color under the mouse.
loop:
    Found = WaitForColor(#22C55E)
    MoveMouse(Found)
    LeftClick()
    Wait(1s)                             # give it time to go away
end
'''},
    {"name": "Fishing with a recorded sound", "about": "Clicks when the bite sound plays, then casts again. "
     "Record the sound first (Detector page).", "code": '''# Fishing: record the bite sound first on the Detector page (add a detector
# "A sound you recorded plays again", then Record, and name it Fish bite).
# Needs: pip install soundcard
Caught = 0
loop:
    RightClick()                         # cast
    Wait(1500)
    Bite = WaitForRecordedSound("Fish bite", 75, 60s)
    if Bite:
        RightClick()                     # reel in
        Caught = Caught + 1
        Log("Caught:", Caught)
    end
    Wait(Random(800, 1500))
end
'''},
    {"name": "Break reminder", "about": "Every 45 minutes of work it shows a big message, unless you are "
     "already away.", "code": '''# A big message on the screen every 45 minutes (not while you are away).
loop:
    TimerStart(45m)
    WaitForTimer()
    if IdleTime() < 2m:
        Flash("Time for a short break!", 5000)
        PlaySound("ding")
    end
end
'''},
    {"name": "Speedrun splits", "about": "F12 starts the stopwatch and writes a split each time; Shift+F12 "
     "stops and shows the time.", "code": '''# Speedrun splits: F12 = start, then a split (a lap) each time. Shift+F12 = done.
StopwatchReset()
WaitForKey("F12")
StopwatchStart()
Flash("GO!", 800)
loop:
    WaitForKey("F12")
    if IsKeyDown("Shift"):
        break
    end
    StopwatchLap()
    Log("Split at", StopwatchTime(), "ms")
end
StopwatchPause()
Flash("Done: " + StopwatchTime() / 1000 + " s", 4000)
'''},
    {"name": "When the download finishes", "about": "Waits for a new file in your Downloads folder, then "
     "tells you (or shuts the game, or ...).", "code": '''# Waits for a finished download (.zip) and tells you.
# ~ is your own user folder, so "~/Downloads" is your Downloads folder.
Name = WaitForFile("~/Downloads", "*.zip")
Flash("Downloaded: " + Name, 4000)
PlaySound("ding")
'''},
    {"name": "Hold to auto-click", "about": "Clicks fast only while you hold a key (X here), in any window.",
     "code": '''# Clicks fast only while you hold X. Press F4 once to start watching, Esc stops.
loop:
    if IsKeyDown("X"):
        LeftClick()
        Wait(40)
    else:
        Wait(10)
    end
end
'''},
]
