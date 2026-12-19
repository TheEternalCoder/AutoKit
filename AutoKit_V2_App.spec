# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe for AutoKit_V2.x.x_App.exe (paths.SETUP_EXE), the setup of AutoKit (no console window, the AutoKit icon).
# Do not run this by hand: double-click "Build App.bat" (it also checks the result).
#
#   1. dist\AutoKit                  the app, unpacked: AutoKit.exe and its files (this is what gets installed)
#   2. ... Uninstall AutoKit.exe     the small setup program alone: it removes AutoKit (setup_app.py)
#   3. dist\AutoKit_V2.x.x_App.exe   the small setup program with all of dist\AutoKit packed at its end
import shutil
import sys
import zipfile
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.win32 import versioninfo as vi

sys.path.insert(0, SPECPATH)
from core import paths
from core.installed import MARK, UNINSTALL_EXE
from selfcheck import MODULES          # every module of the app (so none is left out)

ICON = ["webui/icon.ico"]


def details(about, file):
    """What Windows shows in the Details of the file, and in the Task Manager."""
    number = [int(x) for x in paths.VERSION.lstrip("Vv").split(".")] + [0]
    words = {"CompanyName": paths.AUTHOR, "FileDescription": about, "FileVersion": ".".join(map(str, number)), "InternalName": file,
             "LegalCopyright": f"{paths.AUTHOR} - {paths.LICENSE_NAME} (free for non-commercial use)", "OriginalFilename": file + ".exe",
             "ProductName": "AutoKit", "ProductVersion": paths.VERSION}
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=tuple(number), prodvers=tuple(number)),
        kids=[vi.StringFileInfo([vi.StringTable("040904B0", [vi.StringStruct(k, v) for k, v in words.items()])]),
              vi.VarFileInfo([vi.VarStruct("Translation", [1033, 1200])])])


# ---------------------------------------------------------------- 1. the app
def needed(entry):
    """Without the parts of the libraries that AutoKit never uses (they make it bigger, not better)."""
    name = entry[0].replace("\\", "/").lower()
    return not ("opencv_videoio_ffmpeg" in name              # video files
                or "/_avif." in name                          # one more kind of picture (7 MB)
                or name.startswith("_tcl_data/tzdata/"))      # 600 small files about time zones


a = Analysis(
    ["main_web.py"],
    pathex=[SPECPATH],
    datas=[("webui", "webui")] + collect_data_files("soundcard"),      # the page, and soundcard's .h files
    hiddenimports=MODULES + ["selfcheck", "pynput.keyboard._win32", "pynput.mouse._win32", "_cffi_backend"],
    excludes=["webview", "clr", "pythonnet", "check_webview", "selftest_web", "selftest_target", "setup_app",
              "pytest", "matplotlib", "IPython", "pandas", "scipy", "PyInstaller", "setuptools", "pip"],
)
app_exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="AutoKit", console=False, upx=False, icon=ICON,
              version=details("AutoKit", "AutoKit"))
app = COLLECT(app_exe, [b for b in a.binaries if needed(b)], [d for d in a.datas if needed(d)], upx=False, name="AutoKit")

# ---------------------------------------------------------------- 2. the small setup program
s = Analysis(
    ["setup_app.py"],
    pathex=[SPECPATH],
    datas=[("webui/icon.ico", "webui")],
    hiddenimports=["webapp.desktop"],
    excludes=["numpy", "cv2", "PIL", "tkinter", "pynput", "mss", "soundcard", "cffi", "winrt", "webview", "clr", "pythonnet", "asyncio", "unittest",
              "ssl", "_ssl", "_hashlib", "http", "urllib.request", "email", "xml", "pydoc", "multiprocessing", "PyInstaller", "setuptools", "pip"],
)
small = EXE(PYZ(s.pure), s.scripts, s.binaries, s.datas, [], name="AutoKit setup", console=False, upx=False, icon=ICON,
            version=details("AutoKit Setup", Path(paths.SETUP_EXE).stem))

# ---------------------------------------------------------------- 3. all together
folder, setup = Path(app.name), Path(DISTPATH) / paths.SETUP_EXE
shutil.copyfile(small.name, folder / UNINSTALL_EXE)
shutil.copyfile(small.name, setup)
files = sorted(f for f in folder.rglob("*") if f.is_file())
with zipfile.ZipFile(setup, "a", zipfile.ZIP_LZMA) as z:          # ("a": behind the program that is in the file already)
    z.comment = MARK + paths.VERSION.encode("ascii")
    for f in files:
        z.write(f, f.relative_to(folder).as_posix())
Path(small.name).unlink()
print(f"AutoKit {paths.VERSION}: {len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.0f} MB installed, {setup.stat().st_size / 1e6:.1f} MB to download")
