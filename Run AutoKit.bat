@echo off
rem Starts AutoKit without a black terminal window (pythonw = Python without a console).
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw main_web.py
    exit /b
)
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw main_web.py
    exit /b
)
start "" /min python main_web.py
