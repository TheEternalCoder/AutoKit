@echo off
rem Builds AutoKit_V2_App.exe from these source files (with PyInstaller), then checks it.
rem The finished .exe is put next to this file. "Build App.bat nopause" = no "press a key" at the end.
cd /d "%~dp0"
title Building AutoKit V2 App
echo.
echo  Building AutoKit_V2_App.exe - this takes about 2 to 5 minutes.
echo  (The first time it downloads PyInstaller, so the internet is needed.)
echo.
echo  [1/3] Getting PyInstaller and the libraries...
python -m pip install --upgrade --quiet pyinstaller
if errorlevel 1 goto pipfail
rem (the app's own libraries: only the missing ones are installed - the ones you have stay as they are)
python -m pip install --quiet -r requirements.txt
if errorlevel 1 goto pipfail
echo.
echo  [2/3] Building the .exe...
if exist "dist\AutoKit_V2_App.exe" del /q "dist\AutoKit_V2_App.exe"
python -m PyInstaller --noconfirm --clean --log-level WARN "AutoKit_V2_App.spec"
if errorlevel 1 goto buildfail
if not exist "dist\AutoKit_V2_App.exe" goto buildfail
echo.
echo  [3/3] Checking the .exe (it does not open the window)...
if exist "dist\AutoKit_V2_App check.txt" del /q "dist\AutoKit_V2_App check.txt"
start "" /wait "dist\AutoKit_V2_App.exe" --check
set CHECK=%errorlevel%
echo.
if exist "dist\AutoKit_V2_App check.txt" (type "dist\AutoKit_V2_App check.txt") else (echo  The check wrote no report.)
copy /y "dist\AutoKit_V2_App.exe" "AutoKit_V2_App.exe" >nul
if exist "dist\AutoKit_V2_App check.txt" copy /y "dist\AutoKit_V2_App check.txt" "AutoKit_V2_App check.txt" >nul
echo.
if "%CHECK%"=="0" (echo  DONE: AutoKit_V2_App.exe is ready, next to this file.) else (echo  The .exe was built, but its check found a problem - send "AutoKit_V2_App check.txt".)
goto end
:pipfail
echo.
echo  Could not get PyInstaller or the libraries. Is the internet on? Is Python installed (python --version)?
set CHECK=2
goto end
:buildfail
echo.
echo  The build failed. Please copy the text above (or take a screenshot) and send it.
set CHECK=3
:end
echo.
if /i not "%~1"=="nopause" pause
exit /b %CHECK%
