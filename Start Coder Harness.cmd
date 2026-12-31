@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Run Setup.cmd first.
  pause
  exit /b 1
)
"%PY%" -B web.py --open
if errorlevel 1 pause
