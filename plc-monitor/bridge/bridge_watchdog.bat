@echo off
title PLC Monitor Bridge - Auto Watchdog
cd /d C://Users//XZL//Desktop//my-fitness-app//plc-monitor//bridge
echo ================================================
echo   PLC Bridge Watchdog (auto-start / auto-restart)
echo   Minimized is OK. Stop: right-click here then close.
echo ================================================
:loop
netstat -ano | findstr ":8080" | findstr /i "LISTENING" >nul
if errorlevel 1 (
    echo [%date% %time%] starting bridge...
    python -u bridge.py
    echo [%date% %time%] bridge exited, will restart in 15s
)
timeout /t 15 /nobreak >nul
goto loop
