"""ARIS Phase 8.13 Sequential Regression Runner with Timeout Protection."""

import subprocess
import sys
import time

TESTS = [
    # New Phase 8.13 tests
    ("scratch/test_media_network_resilience.py", 30),
    ("scratch/test_media_resolver_resilience.py", 30),
    ("scratch/test_real_network_resilience.py", 30),
    ("scratch/test_real_network_recovery.py", 45),
    ("scratch/test_voice_network_resilience.py", 30),
    # Phase 8.12 tests
    ("scratch/test_online_media_integration.py", 30),
    ("scratch/test_real_online_media_integration.py", 45),
    ("scratch/test_voice_online_media_e2e.py", 30),
    # Core Phase 8 tests
    ("scratch/test_media_search.py", 30),
    ("scratch/test_media_player.py", 30),
    ("scratch/test_system_media_player.py", 30),
    ("scratch/test_media_agent.py", 30),
    ("scratch/test_real_media_agent.py", 30),
    ("scratch/test_media_orchestrator.py", 30),
    ("scratch/test_real_media_orchestrator.py", 30),
    ("scratch/test_voice_media_commands.py", 30),
    ("scratch/test_voice_media_real.py", 45),
    ("scratch/test_live_voice_media_cycles.py", 45),
    ("scratch/test_media_robustness.py", 30),
    ("scratch/test_media_concurrency.py", 30),
    ("scratch/test_real_media_robustness.py", 30),
    ("scratch/test_media_orchestrator_robustness.py", 30),
    ("scratch/test_media_e2e.py", 30),
    ("scratch/test_media_e2e_stress.py", 45),
    ("scratch/test_voice_media_e2e_coexistence.py", 30),
    ("scratch/test_media_performance_and_stability.py", 30),
    ("scratch/test_media_resolver.py", 30),
    ("scratch/test_real_youtube_resolver.py", 45),
    # Phase 8.14 Dedicated E2E
    ("scratch/test_phase_8_14_voice_online_e2e.py", 120),
    # Phase 7 isolation
    ("scratch/test_ocr.py", 30),
]


def main():
    print(f"Starting sequential regression suite ({len(TESTS)} suites)...")
    results = []
    total_start = time.perf_counter()

    for idx, (test_file, timeout_sec) in enumerate(TESTS, 1):
        print(f"\n[{idx}/{len(TESTS)}] Running {test_file} (timeout={timeout_sec}s)...")
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                [sys.executable, test_file],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            elapsed = time.perf_counter() - t0
            passed = (proc.returncode == 0)
            status_str = "PASS" if passed else f"FAIL (code={proc.returncode})"
            results.append((test_file, passed, elapsed, proc.stdout, proc.stderr))
            print(f"  -> {status_str} in {elapsed:.2f}s")
            if not passed:
                print(f"--- RETURN CODE: {proc.returncode} ---")
                print("--- STDOUT ---")
                print(proc.stdout[-1500:] if len(proc.stdout) > 1500 else proc.stdout)
                print("--- STDERR ---")
                print(proc.stderr[-1500:] if len(proc.stderr) > 1500 else proc.stderr)
                break
        except subprocess.TimeoutExpired as e:
            elapsed = time.perf_counter() - t0
            print(f"  -> TIMEOUT after {elapsed:.2f}s!")
            results.append((test_file, False, elapsed, str(e.stdout or ""), "Subprocess timed out"))
            break

    total_elapsed = time.perf_counter() - total_start
    print("\n" + "=" * 70)
    print("REGRESSION SUMMARY")
    print("=" * 70)
    all_passed = True
    for test_file, passed, elapsed, _, _ in results:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_passed = False
        print(f"{test_file:<50} : {status} ({elapsed:.2f}s)")

    print(f"\nTotal elapsed: {total_elapsed:.2f}s")
    if all_passed and len(results) == len(TESTS):
        print("ALL TESTS PASSED SUCCESSFULLY!")
        sys.exit(0)
    else:
        print("SOME TESTS FAILED OR WERE ABORTED!")
        sys.exit(1)


if __name__ == "__main__":
    main()
