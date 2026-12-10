@echo off
setlocal
powershell.exe -NoLogo -NoProfile -File "%~dp0Launch-Companion.ps1"
if errorlevel 1 (
  echo Companion could not start. See "%~dp0launcher-logs\launch.log".
  pause
  exit /b 1
)
