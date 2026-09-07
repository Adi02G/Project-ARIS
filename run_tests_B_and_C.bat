@echo off
chcp 65001 > nul
cd /d "d:\Projects 2026\ARIS\be-more-agent"
echo ======================================================================
echo ARIS LIVE MICROPHONE TESTS: TEST B and TEST C
echo ======================================================================
.\venv\Scripts\python.exe scratch\run_live_verification.py --test BC --skip-tts
pause
