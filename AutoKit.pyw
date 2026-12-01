"""AutoKit - double-click this file to start the app with no terminal window.
(The same as "Run AutoKit.bat"; .pyw files run with pythonw, Python without a console.)"""
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
import main_web  # noqa: E402

sys.exit(main_web.run())
