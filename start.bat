@echo off
REM Start Watchtower on Windows. Double-click this file or run: start.bat
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && (set "PY=py -3")
if not defined PY (where python >nul 2>nul && (set "PY=python"))
if not defined PY (
  echo Python 3.9 or newer is required. Install it from https://www.python.org/downloads/
  echo During install, tick "Add python.exe to PATH".
  pause
  exit /b 1
)

if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example. Add your keys there. Demo mode works without them.
)

REM Optional: install the Claude SDK. Watchtower still runs if this fails.
%PY% -c "import anthropic" >nul 2>nul || %PY% -m pip install --quiet -r requirements.txt || echo Could not install the anthropic SDK; using the built-in HTTPS fallback.

%PY% server.py %*
pause
