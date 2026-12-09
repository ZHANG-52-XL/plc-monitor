@echo off
title Dify Desktop Wrapper
cd /d "%~dp0"

rem ---- 查找 Python（WorkBuddy 内置优先）----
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
  echo [错误] 未找到 Python。请先启动一次 WorkBuddy，或安装 Python。
  pause
  goto :eof
)

rem ---- 检查 8082 端口是否已有服务 ----
curl -s -o nul -w "%%{http_code}" http://127.0.0.1:8082/ >nul 2>&1
netstat -an | findstr /C:"127.0.0.1:8082" | findstr LISTENING >nul
if %errorlevel%==0 (
  echo 服务已在运行，直接打开窗口...
) else (
  echo 启动本地服务...
  start "" /min "%PY%" -m http.server 8082 --bind 127.0.0.1
  timeout /t 2 /nobreak >nul
)

rem ---- 打开应用 ----
start "" "http://127.0.0.1:8082/"
echo.
echo 已在浏览器打开。若已安装 PWA，将自动以独立窗口启动。
echo 安装方法：Edge 地址栏右侧"安装此站点为应用"图标，或 设置→应用→安装此站点。
echo.
timeout /t 5 /nobreak >nul
