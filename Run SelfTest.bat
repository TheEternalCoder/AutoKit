@echo off
cd /d "%~dp0"
echo The window will open and test itself and every tool for about five minutes.
echo A small blue "self-test target" window appears: the tools click and type into it.
echo It also records and plays back, looks for pictures, and uses the clipboard.
echo Please close games first: the test presses real keys and moves the real mouse.
echo Do not touch the mouse or keyboard until it closes.
python selftest_web.py
pause
