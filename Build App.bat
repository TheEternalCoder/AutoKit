@echo off
rem Builds the setup of AutoKit (like AutoKit_V2.2.0_App.exe) from these source files, then checks it.
rem The finished .exe is put next to this file. "Build App.bat nopause" = no "press a key" at the end.
cd /d "%~dp0"
title Building AutoKit V2 App
echo.
set NAME=
for /f "delims=" %%n in ('python -B -c "from core import paths; print(paths.SETUP_EXE[:-4])"') do set NAME=%%n
if "%NAME%"=="" goto pipfail
echo  Building %NAME%.exe - this takes about 3 to 6 minutes.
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
if exist "dist\%NAME%.exe" del /q "dist\%NAME%.exe"
python -m PyInstaller --noconfirm --clean --log-level WARN "AutoKit_V2_App.spec"
if errorlevel 1 goto buildfail
if not exist "dist\%NAME%.exe" goto buildfail
echo.
echo  [3/3] Checking the .exe (it installs nothing and opens no window)...
if exist "dist\%NAME% check.txt" del /q "dist\%NAME% check.txt"
start "" /wait "dist\%NAME%.exe" --check
set CHECK=%errorlevel%
echo.
if exist "dist\%NAME% check.txt" (type "dist\%NAME% check.txt") else (echo  The check wrote no report.)
copy /y "dist\%NAME%.exe" "%NAME%.exe" >nul
if exist "dist\%NAME% check.txt" copy /y "dist\%NAME% check.txt" "%NAME% check.txt" >nul
echo.
if "%CHECK%"=="0" (echo  DONE: %NAME%.exe is ready, next to this file. A double-click installs AutoKit.) else (echo  The .exe was built, but its check found a problem - send "%NAME% check.txt".)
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
