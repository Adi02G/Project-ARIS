"""ARIS Stage 1.6H — Safe Whisper Allocation Diagnostic.

Prepares and executes an isolated, safe diagnostic to isolate Faster-Whisper
mkl_malloc failure across:
1. Main thread vs background worker thread execution.
2. CTranslate2 CPU thread configuration (cpu_threads=1 vs cpu_threads=4).
3. Ollama model residency (gemma3:1b) and Windows commit charge pressure.

Safety guarantees:
- Subprocess isolation prevents inter-test memory contamination.
- Never uses keep_alive=-1.
- Pre-checks Ollama residency: never unloads user models.
- Guarantees cleanup via try-finally for diagnostic-loaded models.
- Pre-checks physical RAM and system commit charge before each test.
- Aborts if available system commit drops below 1024 MB or RAM below 512 MB.
- Does not launch agent.py, GUI, or microphone streams.
"""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import wave
from typing import Any, Dict, Optional

# Safety thresholds (in MB)
COMMIT_ABORT_THRESHOLD_MB = 1024.0  # 1.0 GB available commit minimum
RAM_ABORT_THRESHOLD_MB = 512.0      # 512 MB available physical RAM minimum
SUBPROCESS_TIMEOUT_S = 120          # 2 minute timeout per test

RESULT_START_TAG = "__DIAG_RESULT_START__"
RESULT_END_TAG = "__DIAG_RESULT_END__"


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_memory_status() -> Dict[str, float]:
    """Query Windows global memory status via Win32 API."""
    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    success = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    if not success:
        return {
            "avail_ram_mb": 0.0,
            "total_ram_mb": 0.0,
            "avail_commit_mb": 0.0,
            "total_commit_mb": 0.0,
            "memory_load_pct": 0.0,
        }
    return {
        "avail_ram_mb": round(stat.ullAvailPhys / (1024.0 * 1024.0), 2),
        "total_ram_mb": round(stat.ullTotalPhys / (1024.0 * 1024.0), 2),
        "avail_commit_mb": round(stat.ullAvailPageFile / (1024.0 * 1024.0), 2),
        "total_commit_mb": round(stat.ullTotalPageFile / (1024.0 * 1024.0), 2),
        "memory_load_pct": float(stat.dwMemoryLoad),
    }


def verify_audio_fixture(wav_path: str = "input.wav") -> Dict[str, Any]:
    """Verify existence, headers, and duration of test WAV fixture."""
    if not os.path.exists(wav_path):
        return {"valid": False, "reason": f"File '{wav_path}' does not exist"}

    try:
        with wave.open(wav_path, "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            duration = nframes / float(framerate) if framerate > 0 else 0.0

            if channels != 1:
                return {"valid": False, "reason": f"Expected 1 channel, got {channels}"}
            if sampwidth != 2:
                return {"valid": False, "reason": f"Expected 16-bit PCM (2 bytes), got {sampwidth}"}
            if duration <= 0:
                return {"valid": False, "reason": f"Invalid duration: {duration}s"}

            return {
                "valid": True,
                "path": wav_path,
                "channels": channels,
                "sampwidth": sampwidth,
                "framerate": framerate,
                "nframes": nframes,
                "duration_s": round(duration, 3),
            }
    except Exception as e:
        return {"valid": False, "reason": f"Wave parse error: {e}"}


# =============================================================================
# SUBPROCESS WORKER (Executes a single isolated test run)
# =============================================================================

def execute_subtest(mode: str, cpu_threads: int, wav_path: Optional[str]) -> None:
    """Execute model load and transcription in a single isolated subprocess."""
    mem_before = get_memory_status()
    result: Dict[str, Any] = {
        "mode": mode,
        "cpu_threads": cpu_threads,
        "wav_path": wav_path,
        "mem_before": mem_before,
        "mem_after": {},
        "init_success": False,
        "init_time_s": 0.0,
        "transcribe_success": False,
        "transcribe_time_s": 0.0,
        "transcribed_text": None,
        "error_type": None,
        "error_message": None,
        "traceback": None,
    }

    model_container = {"model": None}
    execution_error = {"err": None, "tb": None}

    def run_whisper_operations():
        try:
            from faster_whisper import WhisperModel

            # 1. Model Initialization
            t0 = time.perf_counter()
            model = WhisperModel(
                "tiny.en",
                device="cpu",
                compute_type="int8",
                cpu_threads=cpu_threads,
            )
            model_container["model"] = model
            result["init_time_s"] = round(time.perf_counter() - t0, 4)
            result["init_success"] = True

            # 2. Transcription (if fixture verified)
            if wav_path and os.path.exists(wav_path):
                t1 = time.perf_counter()
                segments, _ = model.transcribe(
                    wav_path,
                    condition_on_previous_text=False,
                    vad_filter=True,
                    vad_parameters={"threshold": 0.70},
                )
                text = " ".join(seg.text for seg in segments).strip()
                result["transcribe_time_s"] = round(time.perf_counter() - t1, 4)
                result["transcribed_text"] = text
                result["transcribe_success"] = True
        except Exception as exc:
            execution_error["err"] = exc
            execution_error["tb"] = traceback.format_exc()

    if mode == "main_thread":
        run_whisper_operations()
    elif mode == "worker_thread":
        worker = threading.Thread(target=run_whisper_operations, name="DiagnosticWorker")
        worker.start()
        worker.join(timeout=SUBPROCESS_TIMEOUT_S - 10)
        if worker.is_alive():
            execution_error["err"] = TimeoutError("Worker thread timed out executing Whisper operations")
            execution_error["tb"] = "TimeoutError"
    else:
        execution_error["err"] = ValueError(f"Unknown mode: {mode}")
        execution_error["tb"] = "ValueError"

    if execution_error["err"] is not None:
        exc = execution_error["err"]
        result["error_type"] = type(exc).__name__
        result["error_message"] = str(exc)
        result["traceback"] = execution_error["tb"]

    result["mem_after"] = get_memory_status()

    # Emit structured JSON payload between sentinel tags
    print(RESULT_START_TAG)
    print(json.dumps(result))
    print(RESULT_END_TAG)


# =============================================================================
# ORCHESTRATOR / RUNNER
# =============================================================================

def run_subprocess_subtest(mode: str, cpu_threads: int, wav_path: Optional[str]) -> Dict[str, Any]:
    """Launch a single isolated subtest in a child process."""
    cmd = [
        sys.executable,
        __file__,
        "--subtest",
        "--mode", mode,
        "--cpu-threads", str(cpu_threads),
    ]
    if wav_path:
        cmd.extend(["--wav-path", wav_path])

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT_S,
        )
        stdout = proc.stdout
        stderr = proc.stderr

        if RESULT_START_TAG in stdout and RESULT_END_TAG in stdout:
            start_idx = stdout.find(RESULT_START_TAG) + len(RESULT_START_TAG)
            end_idx = stdout.find(RESULT_END_TAG)
            json_str = stdout[start_idx:end_idx].strip()
            parsed = json.loads(json_str)
            parsed["subprocess_returncode"] = proc.returncode
            parsed["subprocess_stderr"] = stderr.strip() if stderr else None
            return parsed
        else:
            return {
                "mode": mode,
                "cpu_threads": cpu_threads,
                "init_success": False,
                "transcribe_success": False,
                "error_type": "SubprocessMalformedOutput",
                "error_message": f"Exit code {proc.returncode}. Stderr: {stderr.strip()}",
                "traceback": stderr.strip(),
                "subprocess_returncode": proc.returncode,
            }
    except subprocess.TimeoutExpired:
        return {
            "mode": mode,
            "cpu_threads": cpu_threads,
            "init_success": False,
            "transcribe_success": False,
            "error_type": "SubprocessTimeout",
            "error_message": f"Subtest exceeded {SUBPROCESS_TIMEOUT_S}s timeout",
            "traceback": None,
        }
    except Exception as e:
        return {
            "mode": mode,
            "cpu_threads": cpu_threads,
            "init_success": False,
            "transcribe_success": False,
            "error_type": type(e).__name__,
            "error_message": str(e),
            "traceback": traceback.format_exc(),
        }


def check_ollama_residency() -> Dict[str, Any]:
    """Safely query Ollama process residency without altering state."""
    try:
        import ollama
        resp = ollama.ps()
        loaded_models = []
        if hasattr(resp, "models"):
            for m in resp.models:
                name = getattr(m, "model", None) or getattr(m, "name", None) or str(m)
                loaded_models.append(name)
        return {"accessible": True, "loaded_models": loaded_models}
    except Exception as e:
        return {"accessible": False, "error": str(e), "loaded_models": []}


def run_all_diagnostics(output_json: str = "scratch/stage_1_6h_whisper_diagnostic_results.json", skip_ollama: bool = False) -> None:
    """Orchestrate the full suite of isolated Whisper allocation tests."""
    print("=" * 80)
    print("ARIS STAGE 1.6H: FASTER-WHISPER ALLOCATION DIAGNOSTIC SUITE")
    print("=" * 80)

    # 1. Environment Metadata
    import ctranslate2
    import faster_whisper
    import numpy
    print("\n[ENVIRONMENT METADATA]")
    print(f"Python:          {sys.version.splitlines()[0]}")
    print(f"Platform:        {sys.platform} ({os.cpu_count()} logical cores)")
    print(f"Faster-Whisper:  {faster_whisper.__version__}")
    print(f"CTranslate2:     {ctranslate2.__version__}")
    print(f"NumPy:           {numpy.__version__}")

    # 2. Memory Baseline & Safety Pre-check
    mem_init = get_memory_status()
    print("\n[SYSTEM MEMORY PRE-CHECK]")
    print(f"Total Physical RAM:       {mem_init['total_ram_mb']:.1f} MB")
    print(f"Available Physical RAM:   {mem_init['avail_ram_mb']:.1f} MB (Cutoff: {RAM_ABORT_THRESHOLD_MB:.1f} MB)")
    print(f"Total Commit Limit:       {mem_init['total_commit_mb']:.1f} MB")
    print(f"Available Commit Charge:  {mem_init['avail_commit_mb']:.1f} MB (Cutoff: {COMMIT_ABORT_THRESHOLD_MB:.1f} MB)")

    if mem_init["avail_commit_mb"] < COMMIT_ABORT_THRESHOLD_MB:
        print(f"\n[ABORT] Available commit ({mem_init['avail_commit_mb']:.1f} MB) is below safe cutoff ({COMMIT_ABORT_THRESHOLD_MB:.1f} MB). Aborting.")
        return
    if mem_init["avail_ram_mb"] < RAM_ABORT_THRESHOLD_MB:
        print(f"\n[ABORT] Available RAM ({mem_init['avail_ram_mb']:.1f} MB) is below safe cutoff ({RAM_ABORT_THRESHOLD_MB:.1f} MB). Aborting.")
        return

    # 3. Audio Fixture Validation
    fixture_info = verify_audio_fixture("input.wav")
    wav_path = "input.wav" if fixture_info["valid"] else None
    print("\n[AUDIO FIXTURE PRE-CHECK]")
    if fixture_info["valid"]:
        print(f"Verified 'input.wav': {fixture_info['duration_s']}s at {fixture_info['framerate']} Hz (Mono 16-bit PCM)")
    else:
        print(f"Notice: 'input.wav' invalid or missing ({fixture_info.get('reason')}). Testing model initialization only.")

    test_plan = [
        {
            "id": "TEST_1",
            "name": "Main Thread Baseline",
            "mode": "main_thread",
            "cpu_threads": 4,
            "description": "Evaluate WhisperModel loading and transcription on the main thread with default 4 threads.",
        },
        {
            "id": "TEST_2",
            "name": "Worker Thread Context",
            "mode": "worker_thread",
            "cpu_threads": 4,
            "description": "Evaluate WhisperModel loading inside a background threading.Thread matching ARIS worker architecture.",
        },
        {
            "id": "TEST_3",
            "name": "Single Core Threading (cpu_threads=1)",
            "mode": "main_thread",
            "cpu_threads": 1,
            "description": "Evaluate WhisperModel with minimal thread pool to check multi-thread memory contention.",
        },
        {
            "id": "TEST_4",
            "name": "Quad Core Threading (cpu_threads=4)",
            "mode": "main_thread",
            "cpu_threads": 4,
            "description": "Evaluate WhisperModel in fresh subprocess with 4 CPU threads for comparison against single core.",
        },
    ]

    results = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "environment": {
            "python": sys.version,
            "faster_whisper": faster_whisper.__version__,
            "ctranslate2": ctranslate2.__version__,
            "numpy": numpy.__version__,
            "cpu_count": os.cpu_count(),
        },
        "fixture": fixture_info,
        "initial_memory": mem_init,
        "tests": [],
        "ollama_test": None,
    }

    # Execute isolated subprocess tests
    for tdef in test_plan:
        print(f"\n--- Running {tdef['id']}: {tdef['name']} ---")
        print(f"Goal: {tdef['description']}")

        # Memory check before each test
        mem_now = get_memory_status()
        print(f"  Pre-test Memory: Avail Commit: {mem_now['avail_commit_mb']:.1f} MB | Avail RAM: {mem_now['avail_ram_mb']:.1f} MB")
        if mem_now["avail_commit_mb"] < COMMIT_ABORT_THRESHOLD_MB or mem_now["avail_ram_mb"] < RAM_ABORT_THRESHOLD_MB:
            print(f"[SAFETY ABORT] Commit ({mem_now['avail_commit_mb']:.1f} MB) or RAM ({mem_now['avail_ram_mb']:.1f} MB) below cutoff. Halting.")
            tdef["status"] = "SAFETY_ABORTED"
            results["tests"].append(tdef)
            break

        sub_res = run_subprocess_subtest(
            mode=tdef["mode"],
            cpu_threads=tdef["cpu_threads"],
            wav_path=wav_path,
        )
        tdef["result"] = sub_res

        if sub_res.get("init_success"):
            print(f"  Init: SUCCESS ({sub_res.get('init_time_s')}s)")
            if sub_res.get("transcribe_success"):
                print(f"  Transcribe: SUCCESS ({sub_res.get('transcribe_time_s')}s) -> '{sub_res.get('transcribed_text')}'")
            elif wav_path:
                print(f"  Transcribe: FAILED ({sub_res.get('error_type')}: {sub_res.get('error_message')})")
        else:
            print(f"  Init: FAILED ({sub_res.get('error_type')}: {sub_res.get('error_message')})")

        results["tests"].append(tdef)

    # Controlled Optional Test 5: Ollama Residency Contention
    print("\n--- Running TEST_5: Ollama Model Residency Contention ---")
    ollama_result = {"executed": False, "reason": None}

    if skip_ollama:
        ollama_result["reason"] = "Explicitly skipped via --skip-ollama option"
        print(f"  [SKIPPED] {ollama_result['reason']}")
    else:
        ollama_check = check_ollama_residency()

        if not ollama_check["accessible"]:
            ollama_result["reason"] = f"Ollama daemon not accessible: {ollama_check.get('error')}"
            print(f"  [SKIPPED] {ollama_result['reason']}")
        else:
            loaded = ollama_check["loaded_models"]
            gemma_resident_prior = any("gemma3:1b" in m for m in loaded)
            loaded_by_diagnostic = False

            # Pre-test memory check before Ollama operation
            mem_before_ollama = get_memory_status()
            print(f"  Pre-test Ollama loaded models: {loaded}")
            print(f"  Pre-test Memory: Avail Commit: {mem_before_ollama['avail_commit_mb']:.1f} MB | Avail RAM: {mem_before_ollama['avail_ram_mb']:.1f} MB")

            if mem_before_ollama["avail_commit_mb"] < COMMIT_ABORT_THRESHOLD_MB or mem_before_ollama["avail_ram_mb"] < RAM_ABORT_THRESHOLD_MB:
                ollama_result["reason"] = f"Pre-test commit ({mem_before_ollama['avail_commit_mb']:.1f} MB) or RAM ({mem_before_ollama['avail_ram_mb']:.1f} MB) below cutoff"
                print(f"  [SAFETY ABORT] {ollama_result['reason']}")
            else:
                try:
                    import ollama
                    if not gemma_resident_prior:
                        print("  Warming up 'gemma3:1b' with bounded keep_alive='3m'...")
                        ollama.generate(model="gemma3:1b", prompt="", keep_alive="3m")
                        loaded_by_diagnostic = True
                    else:
                        print("  'gemma3:1b' was already resident prior to test; preserving user state.")

                    # Memory check while Ollama is resident
                    mem_with_ollama = get_memory_status()
                    print(f"  Under Ollama load: Avail Commit: {mem_with_ollama['avail_commit_mb']:.1f} MB | Avail RAM: {mem_with_ollama['avail_ram_mb']:.1f} MB")

                    if mem_with_ollama["avail_commit_mb"] < COMMIT_ABORT_THRESHOLD_MB or mem_with_ollama["avail_ram_mb"] < RAM_ABORT_THRESHOLD_MB:
                        ollama_result["reason"] = f"Commit charge ({mem_with_ollama['avail_commit_mb']:.1f} MB) or RAM ({mem_with_ollama['avail_ram_mb']:.1f} MB) dropped below safety threshold"
                        print(f"  [SAFETY ABORT] {ollama_result['reason']}")
                    else:
                        ollama_sub_res = run_subprocess_subtest(
                            mode="main_thread",
                            cpu_threads=4,
                            wav_path=wav_path,
                        )
                        ollama_result["executed"] = True
                        ollama_result["result"] = ollama_sub_res

                        if ollama_sub_res.get("init_success"):
                            print(f"  Init under Ollama: SUCCESS ({ollama_sub_res.get('init_time_s')}s)")
                            if ollama_sub_res.get("transcribe_success"):
                                print(f"  Transcribe under Ollama: SUCCESS ({ollama_sub_res.get('transcribe_time_s')}s) -> '{ollama_sub_res.get('transcribed_text')}'")
                            elif wav_path:
                                print(f"  Transcribe under Ollama: FAILED ({ollama_sub_res.get('error_type')}: {ollama_sub_res.get('error_message')})")
                        else:
                            print(f"  Init under Ollama: FAILED ({ollama_sub_res.get('error_type')}: {ollama_sub_res.get('error_message')})")
                except Exception as oe:
                    ollama_result["reason"] = f"Ollama operation failed: {oe}"
                    print(f"  [FAILED] {ollama_result['reason']}")
                finally:
                    if loaded_by_diagnostic:
                        print("  Cleaning up diagnostic-loaded Ollama model (keep_alive=0)...")
                        try:
                            ollama.generate(model="gemma3:1b", prompt="", keep_alive=0)
                            post_cleanup = check_ollama_residency()
                            print(f"  Post-cleanup Ollama models: {post_cleanup.get('loaded_models')}")
                        except Exception as ce:
                            print(f"  [WARNING] Cleanup exception: {ce}")

    results["ollama_test"] = ollama_result

    # Save results to file
    try:
        os.makedirs(os.path.dirname(output_json), exist_ok=True)
        with open(output_json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"\n[RESULTS SAVED] Written to '{output_json}'")
    except Exception as fe:
        print(f"\n[WARNING] Could not save results to '{output_json}': {fe}")

    print("\n" + "=" * 80)
    print("DIAGNOSTIC PREPARATION AND SUITE COMPLETE")
    print("=" * 80)


def main():
    parser = argparse.ArgumentParser(description="ARIS Faster-Whisper Allocation Diagnostic")
    parser.add_argument("--subtest", action="store_true", help="Run a single isolated subtest")
    parser.add_argument("--mode", type=str, choices=["main_thread", "worker_thread"], default="main_thread")
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--wav-path", type=str, default=None)
    parser.add_argument("--skip-ollama", action="store_true", help="Skip Test 5 (Ollama model residency contention test)")
    parser.add_argument("--output", type=str, default="scratch/stage_1_6h_whisper_diagnostic_results.json")

    args = parser.parse_args()

    if args.subtest:
        execute_subtest(mode=args.mode, cpu_threads=args.cpu_threads, wav_path=args.wav_path)
    else:
        run_all_diagnostics(output_json=args.output, skip_ollama=args.skip_ollama)


if __name__ == "__main__":
    main()
