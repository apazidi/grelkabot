@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
where py >nul 2>nul
if errorlevel 1 (set "RUN=python") else (set "RUN=py -3")
%RUN% -c "import sys; sys.exit(sys.version_info < (3,10))"
if errorlevel 1 (
  echo Python 3.10+ required. See https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
echo 1. Demo - offline
echo 2. Telegram - use a test bot
echo 3. Tests
choice /c 123 /n /m "Select 1, 2 or 3: "
if errorlevel 3 goto tests
if errorlevel 2 goto live
%RUN% demo.py
goto end
:live
%RUN% telegram_bot.py
goto end
:tests
%RUN% -m unittest discover -v
:end
pause
