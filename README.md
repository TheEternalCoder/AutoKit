<p align="center">
  <img src="webui/icon.png" width="96" alt="AutoKit icon">
</p>

<h1 align="center">AutoKit</h1>

<p align="center">
  <b>A free toolkit for Windows that clicks, presses keys, watches the screen and runs macros for you.</b><br>
  For games and for any app. Every tool also has a hotkey that works from any window.
</p>

<p align="center">
  Made by <a href="https://github.com/TheEternalCoder">TheEternalCoder</a> ·
  Free for non-commercial use (<a href="LICENSE.txt">CC BY-NC-SA 4.0</a>)
</p>

<p align="center"><img src="screenshots/home.png" width="820" alt="AutoKit V2: the Home page"></p>

## Download

| | The app | The source code (Python) |
|---|---|---|
| **AutoKit V2.2.3** (the newest) | [AutoKit_V2.2.3_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.3/AutoKit_V2.2.3_App.exe) | [AutoKit_V2.2.3_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.3/AutoKit_V2.2.3_Source.zip) |
| AutoKit V2.2.2 | [AutoKit_V2.2.2_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.2/AutoKit_V2.2.2_App.exe) | [AutoKit_V2.2.2_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.2/AutoKit_V2.2.2_Source.zip) |
| AutoKit V2.2.1 | [AutoKit_V2.2.1_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.1/AutoKit_V2.2.1_App.exe) | [AutoKit_V2.2.1_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.1/AutoKit_V2.2.1_Source.zip) |
| AutoKit V2.2.0 | [AutoKit_V2.2.0_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.0/AutoKit_V2.2.0_App.exe) | [AutoKit_V2.2.0_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.2.0/AutoKit_V2.2.0_Source.zip) |
| AutoKit V2.1.0 | [AutoKit_V2.1.0_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.1.0/AutoKit_V2.1.0_App.exe) | [AutoKit_V2.1.0_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.1.0/AutoKit_V2.1.0_Source.zip) |
| AutoKit V2 (the first V2) | [AutoKit_V2_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2/AutoKit_V2_App.exe) | [AutoKit_V2_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2/AutoKit_V2_Source.zip) |
| **AutoKit V1 basic** (small and simple) | [AutoKit_V1_Basic_App.exe](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.1.0/AutoKit_V1_Basic_App.exe) | [AutoKit_V1_Basic_Source.zip](https://github.com/TheEternalCoder/AutoKit/releases/download/v2.1.0/AutoKit_V1_Basic_Source.zip) |

Needs **Windows 10 or 11**. **V2.2.0 and newer**: double-click the file and click **Install**; after a few seconds AutoKit opens. It needs no
admin rights, and it updates an older version (your settings, macros and profiles stay). You can uninstall it whenever you want, in
AutoKit's Settings or in Windows' Settings > Apps, and it leaves no files behind. The older versions and V1 basic need no
installing: double-click the file and it runs. What changed in each version: [Releases](https://github.com/TheEternalCoder/AutoKit/releases).

> **"Windows protected your PC"?** The app is not signed (signing costs money every year), so
> Windows does not know it yet. Click **More info**, then **Run anyway**. Some antivirus programs
> also warn about auto clickers, because they control the mouse and keyboard. All the code is
> here to read, and you can run AutoKit from the source code instead.

## Is it safe?

AutoKit is free, has no ads, and all of its code is here to read. Both apps were scanned by about 60 antivirus programs on VirusTotal:

| App | Result |
|---|---|
| AutoKit_V2_App.exe (the first one, V2) | [2 of 67 flagged it](https://www.virustotal.com/gui/file/12de857dabed310bfd71f795bd61a98be951a1f7b8c1afc90db99defc2f4a3e4) |
| AutoKit_V1_Basic_App.exe | [1 of 61 flagged it](https://www.virustotal.com/gui/file/3c65b28c4063d070568b59c80a9cc5dd7219b469feb789aed1bf8bcf443e8453) |

These few warnings are false alarms that are common for Python apps turned into an .exe with PyInstaller. Microsoft's warning is a machine-learning guess (its name ends in "!ml"), and it has been reported to Microsoft. AutoKit only clicks and presses keys when you start one of its tools, and it does not collect or send any of your data. It is installed for your Windows account only (in `AppData\Local\Programs\AutoKit`); your settings and macros are in `AppData\Roaming\AutoKit`. Once a day it asks GitHub if there is a newer version (you can turn that off in Settings > About). It downloads one only when you click **Update now**, and it checks the file before it uses it.

## What AutoKit V2 does

| Tool | What it does | Hotkey |
|---|---|---|
| **AutoClicker** | Left, right, middle or both buttons; single, double or triple; at the mouse, at a fixed spot or a list of points; random timing and spot; bursts; hold mode | F6 |
| **Macro** | Drag blocks like in Scratch, write the steps as simple code, or record them with the mouse and keyboard. Several macros in tabs, each with its own hotkey; 8 ready examples, a test mode, pause and step line by line | F4, record F2 |
| **AutoPress** | Presses up to 20 keys or combos in order, each with its own timing; game mode for games that ignore normal keys | F7 |
| **Screen Finder** | Finds a picture or a color on the screen, then clicks it, presses a key or moves the mouse there | F3 |
| **Screen Info** | The mouse position and the color under it, live | F9 copies |
| **Detector** | "When this happens, do that": a picture, a color, a sound, a window, a key, a time, a program, a new file, the clipboard ... Then it clicks, presses, runs a macro, sends you a Discord message ... | F11 |
| **Timing** | A stopwatch with laps, a timer, and overlays that stay on top of games | F8 |
| **Image Library** | The pictures that Screen Finder, the Detector and macros look for | |

**Esc stops everything**, from any window. Every hotkey can be changed in Settings.
Also: AFK mode (work only while your game is in front), profiles and macros as files that you can share with friends, backups
of everything in one file, updates with one click, a start with Windows (if you want), a list of games where AutoKit stays off, 6 themes and 7 accent colors, a tray icon, stats with a chart, a first-run tour, and a
self-test that checks the whole app on your own PC with the real mouse and keyboard.

**New in V2.2:** AutoKit is installed like any other app and opens in half a second (before: 3), it has its own uninstall window, your macro has
more than twice as much room (and a full-size button), Windows' own Save and Share windows, files that open with a double-click,
and a sidebar that gets small with one click (only the icons). **V2.2.2** adds Save and Load a backup, updates with one click, Start with
Windows, and what AutoKit opens comes to the front. The whole list is in [CHANGES.txt](CHANGES.txt).

<p align="center">
  <img src="screenshots/macro.png" width="49%" alt="The Macro page">
  <img src="screenshots/autoclicker.png" width="49%" alt="The AutoClicker page">
</p>
<p align="center">
  <img src="screenshots/detector.png" width="49%" alt="The Detector page">
  <img src="screenshots/settings.png" width="49%" alt="Settings: themes and hotkeys">
</p>

### Macros: blocks or code

Drag blocks, like in Scratch, or write code. It is the same macro both ways, and you can switch whenever you want.

<p align="center"><img src="screenshots/blocks.png" width="820" alt="The Macro page with blocks"></p>

The code is simple enough to read like a list of steps:

```
loop:
    Spot = WaitForImage("Play button", 10s)
    if Spot:
        MoveMouse(Spot)
        LeftClick()
    end
    Wait(Random(800, 1500))
end
```

The Macro page's **Language .txt** button saves the whole language (every command with an example, the
rules and the ready examples) as one text file. Read it yourself, or give it to an AI and tell it what you want.

## AutoKit V1 basic

The first version: AutoClicker, AutoPress, AntiKickAFK and Screen Finder, each in its own small window.
Fewer options, very simple to use. Hotkeys: F6 AutoClicker, F7 AutoPress, F8 AntiKickAFK, F3 Screen Finder,
F9 picks a spot, Esc stops everything.

## Run it from the source code

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer (tick **"Add python.exe to PATH"**).
2. Download and extract the source code, then in that folder: `pip install -r requirements.txt`
3. Double-click **Run AutoKit.bat**.

More in [Guide.txt](Guide.txt). With **Build App.bat** you can make the .exe yourself (with PyInstaller); it also checks it.
**Run SelfTest.bat** tests everything on your PC (do not touch the mouse or keyboard while it runs).

## Fair play

Many online games do not allow auto clickers and macros, and can ban an account for them. Use AutoKit where
it is allowed: single-player games, your own games, work and everyday tasks. You are responsible for how you use it.

## License and credit

AutoKit is made by **TheEternalCoder** and shared under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (see [LICENSE.txt](LICENSE.txt)).

- ✅ Use it, share it, change it, and make your own free app from it.
- ✅ Use it anywhere, even at work, and show it in videos and streams, even monetized ones.
- ✅ Your free app made from it may show ads.
- ✅ Give credit, in your app (for example on its About page) and in its description:
  **"Based on AutoKit by TheEternalCoder"** with a link to this page.
- ✅ Share your version under the same license.
- ❌ Do not sell it, or an app made from it, or put it in a paid product, without permission.
  To ask, open an [Issue](https://github.com/TheEternalCoder/AutoKit/issues).

Bugs and ideas are welcome in [Issues](https://github.com/TheEternalCoder/AutoKit/issues) too.
