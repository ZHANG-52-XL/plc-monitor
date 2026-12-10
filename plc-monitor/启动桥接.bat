@echo off
title PLC Monitor Bridge
rem ---- Locate python: WorkBuddy bundled dir first, then any bundled version, then PATH ----
set "PY="
if exist "C:\Users\XZL\.workbuddy\binaries\python\versions\3.13.12\python.exe" (
    set "PY=C:\Users\XZL\.workbuddy\binaries\python\versions\3.13.12\python.exe"
) else (
    for /d %%D in ("C:\Users\XZL\.workbuddy\binaries\python\versions\*") do (
        if exist "%%D\python.exe" set "PY=%%D\python.exe"
    )
)
if not defined PY (
    where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo [error] Python not found. Start WorkBuddy once, or install Python, then retry.
    pause
    goto :eof
)
rem ---- Work dir: D drive (migrated 2026-12-05); fall back to old C path if missing ----
if exist "D:\my-fitness-app\plc-monitor\bridge\bridge.py" (
    cd /d D:\my-fitness-app\plc-monitor\bridge
) else (
    cd /d C:\Users\XZL\Desktop\my-fitness-app\plc-monitor\bridge
)
echo ================================================
echo   PLC Monitor Bridge (REAL MODE)
echo   Keep this window OPEN. Stop: close window.
echo   Crash auto-restart: ON (5s delay)
echo   NOTE: 'device read failed' warnings are NORMAL
echo         while PLC is not connected. NOT a crash.
echo ================================================
rem ---- Ensure Dify model proxy container (idempotent, non-blocking) ----
where docker >nul 2>&1
if not errorlevel 1 (
    docker start wb-proxy >nul 2>&1
    echo [info] wb-proxy ensured - Dify model channel.
)
rem ---- Dify config backup: only if last backup is older than 24 hours ----
if exist "..\tools\backup_dify.py" (
    "%PY%" "..\tools\backup_dify.py" --if-stale 24
)
"%PY%" -c "import aiohttp, snap7" >nul 2>&1
if errorlevel 1 (
    echo [first-run] Installing dependencies, please wait...
    "%PY%" -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
)
:run
"%PY%" -u bridge.py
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
