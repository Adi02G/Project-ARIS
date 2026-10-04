"""Complete Phase 8 Regression Suite Runner for Phase 8.10."""

import os
import subprocess
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHON_EXE = os.path.join(REPO_ROOT, "venv", "Scripts", "python.exe")

TEST_SCRIPTS = [
    # Phase 8 Core & Subsystem Suites
    "scratch/test_media_player.py",
    "scratch/test_system_media_player.py",
    "scratch/test_media_search.py",
    "scratch/test_media_agent.py",
    "scratch/test_real_media_agent.py",
    "scratch/test_media_orchestrator.py",
    "scratch/test_real_media_orchestrator.py",
    "scratch/test_voice_media_commands.py",
    "scratch/test_voice_media_real.py",
    "scratch/test_live_voice_media_cycles.py",
    "scratch/test_media_robustness.py",
    "scratch/test_media_concurrency.py",
    "scratch/test_real_media_robustness.py",
    "scratch/test_media_orchestrator_robustness.py",
    "scratch/test_media_e2e.py",
    "scratch/test_media_e2e_stress.py",
    "scratch/test_voice_media_e2e_coexistence.py",
    "scratch/test_media_performance_and_stability.py",
    # Phase 8.10 YouTube Suites
    "scratch/test_youtube_media_search.py",
    "scratch/test_real_youtube_search.py",
    # Phase 7 Vision Suites
    "scratch/test_vision_agent.py",
    "scratch/test_ocr.py",
]

print("=" * 70)
print("RUNNING ALL ARIS PHASE 8 & VISION REGRESSION TEST SUITES")
print("=" * 70)

passed = 0
failed = 0
start_time = time.time()

for script in TEST_SCRIPTS:
    full_path = os.path.join(REPO_ROOT, script)
    if not os.path.isfile(full_path):
        print(f"[SKIP] {script} (file not found)")
        continue

    t0 = time.time()
    res = subprocess.run([PYTHON_EXE, full_path], cwd=REPO_ROOT, capture_output=True, text=True)
    elapsed = time.time() - t0

    if res.returncode == 0:
        print(f"[PASS] {script:<45} ({elapsed:.2f}s)")
        passed += 1
    else:
        print(f"[FAIL] {script:<45} ({elapsed:.2f}s)")
        print("--- STDERR ---")
        print(res.stderr[:500])
        print("--- STDOUT ---")
        print(res.stdout[:500])
        failed += 1

total_elapsed = time.time() - start_time
print("=" * 70)
print(f"RESULTS: {passed} PASSED, {failed} FAILED in {total_elapsed:.2f}s")
print("=" * 70)

sys.exit(0 if failed == 0 else 1)
