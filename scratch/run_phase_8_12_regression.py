import subprocess
import sys
import time

TESTS = [
    "scratch/test_media_search.py",
    "scratch/test_media_player.py",
    "scratch/test_system_media_player.py",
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
    "scratch/test_vision_agent.py",
    "scratch/test_ocr.py",
    "scratch/test_media_resolver.py",
    "scratch/test_real_youtube_resolver.py",
    "scratch/test_online_media_integration.py",
    "scratch/test_real_online_media_integration.py",
    "scratch/test_voice_online_media_e2e.py"
]

def main():
    print(f"Starting sequential regression suite ({len(TESTS)} tests)...")
    results = []
    total_start = time.perf_counter()
    
    for idx, test_file in enumerate(TESTS, 1):
        print(f"\n[{idx}/{len(TESTS)}] Running {test_file}...")
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, test_file],
            capture_output=True,
            text=True
        )
        elapsed = time.perf_counter() - t0
        passed = (proc.returncode == 0)
        results.append((test_file, passed, elapsed, proc.stdout, proc.stderr))
        status_str = "PASS" if passed else "FAIL"
        print(f"  -> {status_str} in {elapsed:.2f}s")
        if not passed:
            print("--- STDOUT ---")
            print(proc.stdout[-1000:] if len(proc.stdout) > 1000 else proc.stdout)
            print("--- STDERR ---")
            print(proc.stderr[-1000:] if len(proc.stderr) > 1000 else proc.stderr)
            break
            
    total_elapsed = time.perf_counter() - total_start
    print("\n" + "="*70)
    print("REGRESSION SUMMARY")
    print("="*70)
    all_passed = True
    for test_file, passed, elapsed, _, _ in results:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_passed = False
        print(f"{test_file:<48} : {status} ({elapsed:.2f}s)")
        
    print(f"\nTotal elapsed: {total_elapsed:.2f}s")
    if all_passed and len(results) == len(TESTS):
        print("ALL TESTS PASSED SUCCESSFULLY!")
        sys.exit(0)
    else:
        print("SOME TESTS FAILED OR WERE ABORTED!")
        sys.exit(1)

if __name__ == "__main__":
    main()
