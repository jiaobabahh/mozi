@echo off
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
  echo Missing backend\.venv - see README.md for the Windows setup steps.
  pause
  exit /b 1
)
"backend\.venv\Scripts\python.exe" "scripts\start-mozi.py" --open
if errorlevel 1 (
  pause
  exit /b 1
)
