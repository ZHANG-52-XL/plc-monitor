@echo off
title PLC Monitor Bridge
cd /d C://Users//XZL//Desktop//my-fitness-app//plc-monitor//bridge
echo ================================================
echo   PLC Monitor Bridge (REAL MODE)
echo   Keep this window OPEN. Stop: close window or Ctrl+C
echo ================================================
python -c "import snap7" >nul 2>&1
if errorlevel 1 (
    echo [first-run] Installing dependencies, please wait...
    python -m pip install -r requirements.txt
)
echo [start] Bridge running at http://localhost:8080
echo.
python bridge.py
echo.
echo [exit] Service stopped or error occurred.
pause
