@echo off
cd /d "%~dp0"
title ARIS - Web UI & Backend Server

if "%ARIS_BACKEND_HOST%"=="" set ARIS_BACKEND_HOST=127.0.0.1
if "%ARIS_BACKEND_PORT%"=="" set ARIS_BACKEND_PORT=8000
if "%ARIS_ALLOW_LAN%"=="" set ARIS_ALLOW_LAN=false

echo ======================================================================
echo   ARIS - Artificial Responsive Intelligence System
echo   Starting FastAPI + WebSocket Backend ^& Web UI...
echo ======================================================================
echo.
echo   Bind Host          : %ARIS_BACKEND_HOST%
echo   Web UI (Browser)   : http://127.0.0.1:%ARIS_BACKEND_PORT% (or https:// when TLS is enabled in .env)
echo   LAN Mode (ESP32)   : Disabled by default. To expose on LAN, set
echo                        ARIS_BACKEND_HOST=0.0.0.0, ARIS_ALLOW_LAN=true,
echo                        a strong ARIS_API_KEY / ARIS_DEVICE_KEYS, and
echo                        HTTPS/WSS TLS (ARIS_SSL_CERTFILE + ARIS_SSL_KEYFILE
echo                        or ARIS_BEHIND_TLS_PROXY=true + ARIS_REQUIRE_TLS_ON_LAN=true).
echo   Press CTRL+C to stop cleanly.
echo.

.\venv\Scripts\python.exe -m backend.server

if %ERRORLEVEL% neq 0 (
    echo.
    echo [!] ARIS backend exited with code %ERRORLEVEL%.
    pause
)
