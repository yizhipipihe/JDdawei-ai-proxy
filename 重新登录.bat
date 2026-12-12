@echo off
setlocal
cd /d "%~dp0"
title JD AI Doctor - Re-Login
chcp 936 >nul 2>nul

echo ==========================================================
echo   Force refresh JD login state
echo   A browser window will open - scan the QR code
echo ==========================================================
echo.

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py"
)
if not defined PY (
  echo [x] Python not found.
  echo.
  pause
  exit /b 1
)

%PY% autologin.py --force
if errorlevel 1 goto fail

echo.
echo [ok] Login state updated. Restart the proxy to apply.
echo.
pause
exit /b 0

:fail
echo.
echo [x] Failed. Manual fallback: http://127.0.0.1:8899/admin
echo.
pause
exit /b 1
