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
echo   Web UI (Browser)   : http://127.0.0.1:%ARIS_BACKEND_PORT%
echo   LAN Mode (ESP32)   : Disabled by default. To expose on LAN, set
echo                        ARIS_BACKEND_HOST=0.0.0.0, ARIS_ALLOW_LAN=true,
echo                        and a strong ARIS_API_KEY in .env or environment.
echo   Press CTRL+C to stop cleanly.
echo.

.\venv\Scripts\python.exe -m backend.server

if %ERRORLEVEL% neq 0 (
    echo.
    echo [!] ARIS backend exited with code %ERRORLEVEL%.
    pause
)
