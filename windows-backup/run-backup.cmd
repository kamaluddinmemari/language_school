@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-backup.ps1"
if errorlevel 1 (
  echo.
  echo Operation failed. Read the error above.
  pause
)
endlocal
