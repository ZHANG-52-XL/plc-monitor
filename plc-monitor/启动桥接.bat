@echo off
title PLC Monitor Bridge
cd /d C:/Users/XZL/Desktop/my-fitness-app/plc-monitor/bridge
echo ================================================
echo   PLC Monitor Bridge (REAL MODE)
echo   Keep this window OPEN. Stop: close window.
echo   Crash auto-restart: ON (5s delay)
echo ================================================
python -c "import aiohttp, snap7" >nul 2>&1
if errorlevel 1 (
    echo [first-run] Installing dependencies, please wait...
    python -m pip install -r requirements.txt
)
:run
python -u bridge.py
set RC=%errorlevel%
if "%RC%"=="3" (
    echo.
    echo [exit] Port 8080 is already in use - another bridge may be running.
    echo        Close that window first, then start this one again.
    pause
    goto :eof
)
echo.
echo [%date% %time%] Bridge exited (code %RC%), restarting in 5s... close window to stop.
timeout /t 5 /nobreak >nul
goto run
