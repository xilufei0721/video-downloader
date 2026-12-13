@echo off
setlocal
cd /d "%~dp0"
if not exist "app\launcher.ps1" (
  echo [ERROR] app\launcher.ps1 is missing.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "app\launcher.ps1"
if errorlevel 1 pause
exit /b 0
