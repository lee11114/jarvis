@echo off
setlocal enabledelayedexpansion
REM Windows launcher: sets everything up on first run, then starts Jarvis.
cd /d "%~dp0"

REM Windows ships a fake "python.exe" that only opens the Microsoft Store; it shows up to
REM "where python" as if Python were installed, so we actually try to run each candidate
REM instead of just checking whether a file with that name exists.
set PYEXE=
for %%P in (python py python3) do (
  if not defined PYEXE (
    %%P -c "import sys" >nul 2>&1
    if not errorlevel 1 set PYEXE=%%P
  )
)
if not defined PYEXE (
  echo Jarvis needs Python, and this computer doesn't have it yet. Easiest way:
  echo   1. Click Start, search for "Python 3.12", and install it from the Microsoft Store.
  echo      ^(Windows may already be offering you exactly this - just say yes.^)
  echo   2. Once it finishes, run this file again.
  echo.
  echo If the Store is blocked on this computer, install Python instead from
  echo https://python.org/downloads ^(tick "Add Python to PATH" on the first screen^), then
  echo run this file again.
  pause
  exit /b 1
)

"%PYEXE%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
  for /f "delims=" %%v in ('"%PYEXE%" --version 2^>^&1') do set PYVER=%%v
  echo Jarvis needs Python 3.10 or newer. This computer has: !PYVER!
  echo Install a newer version from https://python.org/downloads, then run this again.
  pause
  exit /b 1
)

if not exist .venv "%PYEXE%" -m venv .venv
call .venv\Scripts\activate
echo Setting up ^(first run only; this can take a minute^)...
pip install -q --upgrade pip
pip install -q -r requirements.txt
if errorlevel 1 (
  echo Setup failed while installing the required packages ^(see above^). Check your internet connection and try again.
  pause
  exit /b 1
)
pip install -q -r requirements-optional.txt 2>nul
if errorlevel 1 echo (Jarvis's own window could not be set up; it will open in your browser instead. Jarvis still works the same either way.)

if not exist .env (
  copy .env.example .env >nul
  echo.
  echo This is Jarvis's first run, so it created a .env file next to this script.
  echo Open .env in any text editor, add a free AI key ^(Groq and Gemini each take about a minute
  echo to sign up for, links are in that file^), and run this script again.
  echo ^(You can also skip this and paste a key into Jarvis's own Settings window once it opens.^)
  pause
  exit /b
)
python -m jarvis
