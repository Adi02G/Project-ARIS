@echo off
cd /d "%~dp0"
title ARIS - Artificial Responsive Intelligence System

echo ======================================================================
echo   ARIS - Artificial Responsive Intelligence System
echo   Launching Desktop Agent...
echo ======================================================================
echo.

echo Controls:
echo   - Say "Hey Jarvis" OR press [ENTER] to start speaking (Push-to-Talk)
echo   - Press [ENTER] again to stop recording (in PTT mode)
echo   - Press [SPACE] to interrupt ARIS while speaking or thinking
echo   - Click anywhere on the face to show/hide the HUD text box
echo   - Press [F11] to toggle between Fullscreen and Windowed mode
echo   - Press [ESC] to exit cleanly
echo.

.\venv\Scripts\python.exe agent.py

if %ERRORLEVEL% neq 0 (
    echo.
    echo [!] ARIS exited with code %ERRORLEVEL%.
    pause
)
