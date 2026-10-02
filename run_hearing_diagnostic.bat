@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo ======================================================================
echo ARIS PHASE 6.1 — AUDIO HEARING QUALITY DIAGNOSTIC
echo DIAGNOSTIC ONLY — NO PRODUCTION AUDIO CODE MODIFIED
echo ======================================================================
echo.
echo Select diagnostic mode:
echo [1] Run Complete Suite (Tests A, B, C, D, E)
echo [2] Run Test A only (Silence - 5s)
echo [3] Run Test B only (Voice Only - 10s)
echo [4] Run Test C only (Background Noise Only - 10s)
echo [5] Run Test D only (Voice + Background Noise - 12s)
echo [6] Run Test E only (Continuous Background + Speech - 15s)
echo [7] Run Test F only (Background Speech with 2nd person - 12s)
echo [8] Exit
echo.
set /p opt="Enter choice [1-8]: "

if "%opt%"=="1" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test ALL
) else if "%opt%"=="2" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test A
) else if "%opt%"=="3" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test B
) else if "%opt%"=="4" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test C
) else if "%opt%"=="5" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test D
) else if "%opt%"=="6" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test E
) else if "%opt%"=="7" (
    .\venv\Scripts\python.exe tools\audio_hearing_diagnostic.py --test F
) else (
    echo Exiting.
    exit /b 0
)

echo.
echo ======================================================================
echo Diagnostic execution finished.
echo Results stored in scratch\audio_diagnostic\diagnostic_results.json
echo ======================================================================
pause
