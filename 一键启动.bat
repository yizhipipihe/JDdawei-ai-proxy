@echo off
setlocal
cd /d "%~dp0"
title JD AI Doctor - Launcher
chcp 936 >nul 2>nul

echo ==========================================================
echo   JD AI Doctor  /  Local Reverse Proxy
echo ==========================================================
echo.

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py"
)
if not defined PY (
  echo [x] Python not found.
  echo     Install Python 3 and check "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)

echo [1/3] Checking JD login state ...
echo.
%PY% autologin.py
if errorlevel 2 goto login_fail
if errorlevel 1 goto login_fail

echo.
echo [2/3] Starting proxy ...
start "JD-Proxy" /min %PY% jd_doctor_proxy.py

set /a N=0
:waitloop
if exist "%SystemRoot%\System32\timeout.exe" (
  "%SystemRoot%\System32\timeout.exe" /t 1 >nul 2>nul
) else (
  ping -n 2 127.0.0.1 >nul 2>nul
)
set /a N+=1
%PY% -c "import socket,sys;s=socket.socket();s.settimeout(0.6);sys.exit(0 if s.connect_ex(('127.0.0.1',8899))==0 else 1)"
if not errorlevel 1 goto ready
if %N% lss 15 goto waitloop

:ready
echo [3/3] Opening browser ...

%PY% -c "import json,sys;sys.exit(0 if (json.load(open('config.json',encoding='utf-8')).get('screen_record_id') or 0) else 1)"
if errorlevel 1 (
  echo            initializing session ...
  start "" http://127.0.0.1:8899/
  if exist "%SystemRoot%\System32\timeout.exe" (
    "%SystemRoot%\System32\timeout.exe" /t 7 >nul 2>nul
  ) else (
    ping -n 8 127.0.0.1 >nul 2>nul
  )
)

start "" http://127.0.0.1:8899/chat
echo.
echo ==========================================================
echo  Ready
echo    Chat UI    http://127.0.0.1:8899/chat
echo    JD page    http://127.0.0.1:8899/
echo    Config     http://127.0.0.1:8899/admin
echo    OpenAI     http://127.0.0.1:8899/v1/chat/completions
echo    Anthropic  http://127.0.0.1:8899/v1/messages
echo.
echo  Proxy runs in the minimized "JD-Proxy" window.
echo  Close that window to stop it.
echo ==========================================================
echo.
pause
exit /b 0

:login_fail
echo.
echo ----------------------------------------------------------
echo [x] Login state not acquired.
echo     1) Scan the QR code in the browser window that opened
echo     2) Then run this launcher again
echo     3) Manual fallback: http://127.0.0.1:8899/admin
echo ----------------------------------------------------------
echo.
pause
exit /b 1
