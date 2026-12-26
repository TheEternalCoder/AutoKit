"""Why does pywebview not start? Collects the facts (run: python check_webview.py)."""
import importlib.metadata as md
import os
import sys
import traceback


def collect() -> str:
    out = [f"Python {sys.version}"]
    for name in ("pywebview", "pythonnet", "clr_loader", "cffi"):
        try:
            out.append(f"{name} {md.version(name)}")
        except md.PackageNotFoundError:
            out.append(f"{name}: not installed")
    out.append(f"PYTHONNET_RUNTIME={os.environ.get('PYTHONNET_RUNTIME')!r}")
    if sys.platform == "win32":
        import winreg
        def reg(path, value):
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for flag in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                    try:
                        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | flag) as k:
                            return winreg.QueryValueEx(k, value)[0]
                    except OSError:
                        pass
            return None
        net = reg("SOFTWARE\\Microsoft\\NET Framework Setup\\NDP\\v4\\Full", "Release")
        wv2 = reg("SOFTWARE\\Microsoft\\EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "pv")
        out.append(f".NET Framework release: {net}  (528040 or more = 4.8)")
        out.append(f"WebView2 runtime: {wv2}")
    steps = [
        ("import clr", "import clr; print('clr from', clr.__file__)"),
        ("runtime info", "import pythonnet; print(pythonnet.get_runtime_info())"),
        ("AddReference", "import clr; print(clr.AddReference('System.Windows.Forms'))"),
        ("import System", "import System; print('System from', System)"),
        ("import System.Windows.Forms", "import System.Windows.Forms as F; print('ok', F)"),
        ("import System.Windows", "import System.Windows as W; print('ok', W)"),
        ("from System.Windows import Forms", "import clr; clr.AddReference('System.Windows.Forms'); from System.Windows import Forms; print('ok', Forms)"),
        ("System.Windows.Forms by attribute", "import clr, System; clr.AddReference('System.Windows.Forms'); print('ok', System.Windows.Forms.Form)"),
        ("System.Windows has a package path", "import System, System.Windows as W; print(getattr(System, '__path__', None), getattr(W, '__path__', 'none'), getattr(W, '__spec__', None))"),
        ("import hooks", "import sys; print([type(f).__name__ for f in sys.meta_path])"),
    ]
    import contextlib
    import io
    for title, code in steps:
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                exec(code, {})
            out.append(f"OK   {title}: {buf.getvalue().strip()}")
        except Exception:
            out.append(f"FAIL {title}: " + traceback.format_exc().strip().splitlines()[-1])
    return "\n".join(out)


if __name__ == "__main__":
    text = collect()
    print(text)
    try:
        from core import paths
        (paths.data_dir() / "webview_check.txt").write_text(text, encoding="utf-8")
        print("\nSaved in data/webview_check.txt")
    except Exception:
        pass
