@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open-editor.ps1"
if errorlevel 1 (
  echo See launcher.log for details.
  pause
)
endlocal
