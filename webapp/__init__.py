"""The new window (Stage 4.4+): the screen is HTML/CSS shown by WebView2, the same
Chromium engine as Microsoft Edge and Google Chrome. Python keeps doing all the work.

    webui/       what you see: index.html, app.css, *.js (no build step, no internet)
    webapp/      the Python side of the window
      loop.py        one "app thread" that runs the app logic (instead of Tk's main loop)
      controller.py  settings, hotkeys, tools, profiles; talks to the page
      bridge.py      the functions the page may call, and the events sent to the page
"""
