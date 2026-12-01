# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe for AutoKit_V2_App.exe: one file, no console window, the AutoKit icon.
# Do not run this by hand: double-click "Build App.bat" (it also checks the result).
import sys
from PyInstaller.utils.hooks import collect_data_files

sys.path.insert(0, SPECPATH)
from selfcheck import MODULES          # every module of the app (so none is left out)

hidden = MODULES + ["selfcheck", "pynput.keyboard._win32", "pynput.mouse._win32", "_cffi_backend"]
datas = [("webui", "webui")] + collect_data_files("soundcard")      # the page, and soundcard's .h files

a = Analysis(
    ["main_web.py"],
    pathex=[SPECPATH],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["webview", "clr", "pythonnet", "check_webview", "selftest_web", "selftest_target",
              "pytest", "matplotlib", "IPython", "pandas", "scipy"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AutoKit_V2_App",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["webui/icon.ico"],
    version="app_version_info.txt",
)
