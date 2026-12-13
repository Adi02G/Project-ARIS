"""ARIS Stage 1.6L — Ollama Context Memory Benchmark.

Measures the actual Windows system commit charge attributable to loading
`gemma3:1b` with `num_ctx=2048`, and compares it with the default-context
baseline measured in Stage 1.6H.

Safety guarantees:
- Pre-checks Windows physical RAM and system commit before any model load.
- Conservatively aborts if available commit < 1200 MB or RAM < 500 MB.
- Checks Ollama residency: never unloads pre-existing user models.
- Guarantees model cleanup via try-finally using keep_alive=0 if loaded by diagnostic.
- Uses a bounded retention timeout (keep_alive="2m") during test.
- Post-load stop condition: aborts and cleans up immediately if commit < 400 MB or RAM < 250 MB.
- Does not launch ARIS, Tkinter GUI, or PortAudio microphone streams.
- Explicitly states attribution caveats regarding host background processes.
"""

import argparse
import ctypes
import json
import os
import sys
import time
import traceback
from typing import Any, Dict, Optional

# Safety thresholds (in MB)
PRE_LOAD_MIN_COMMIT_MB = 1200.0   # Minimum available commit required to start
PRE_LOAD_MIN_RAM_MB = 500.0       # Minimum available physical RAM required to start
POST_LOAD_STOP_COMMIT_MB = 400.0  # Abort cutoff if commit drops below this during test
POST_LOAD_STOP_RAM_MB = 250.0     # Abort cutoff if RAM drops below this during test

# Stage 1.6H baseline reference (measured in scratch/stage_1_6h_whisper_diagnostic_results.json)
STAGE_1_6H_BASELINE = {
    "model": "gemma3:1b",
    "num_ctx": "default (unspecified, ~4096-8192)",
    "commit_delta_mb": 2064.6,
    "ram_delta_mb": 557.3,
    "source": "scratch/stage_1_6h_whisper_diagnostic_results.json (Test 5)"
}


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
    """Query Windows global memory status via Win32 GlobalMemoryStatusEx."""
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


def check_ollama_residency() -> Dict[str, Any]:
    """Query Ollama daemon for currently loaded models."""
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


def run_context_benchmark(
    model_name: str = "gemma3:1b",
    num_ctx: int = 2048,
    num_thread: int = 4,
    keep_alive_during_test: str = "2m",
    output_json: str = "scratch/benchmark_ollama_ctx_commit_results.json"
) -> Dict[str, Any]:
    """Execute controlled benchmark of Ollama model commit footprint."""
    print("=" * 80)
    print("ARIS STAGE 1.6L: OLLAMA CONTEXT MEMORY BENCHMARK")
    print(f"Target Model: {model_name} | num_ctx: {num_ctx} | num_thread: {num_thread}")
    print("=" * 80)

    results: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target_model": model_name,
        "configuration": {
            "num_ctx": num_ctx,
            "num_thread": num_thread,
            "keep_alive_during_test": keep_alive_during_test,
        },
        "pre_test_checks": {},
        "memory_baseline": {},
        "memory_under_load": {},
        "memory_post_eval": {},
        "memory_post_cleanup": {},
        "deltas": {},
        "comparison_with_baseline": {},
        "status": "NOT_STARTED",
        "loaded_by_diagnostic": False,
        "attribution_caveat": (
            "System commit charge and physical RAM are measured globally via Windows "
            "GlobalMemoryStatusEx. Deltas reflect Ollama model allocation plus concurrent "
            "background OS and application activity during the measurement window."
        ),
        "errors": []
    }

    # 1. Baseline Memory Pre-Check
    mem_init = get_memory_status()
    results["memory_baseline"] = mem_init
    print("\n[SYSTEM MEMORY PRE-CHECK]")
    print(f"Total Physical RAM:       {mem_init['total_ram_mb']:.1f} MB")
    print(f"Available Physical RAM:   {mem_init['avail_ram_mb']:.1f} MB (Cutoff: {PRE_LOAD_MIN_RAM_MB:.1f} MB)")
    print(f"Total Commit Limit:       {mem_init['total_commit_mb']:.1f} MB")
    print(f"Available Commit Charge:  {mem_init['avail_commit_mb']:.1f} MB (Cutoff: {PRE_LOAD_MIN_COMMIT_MB:.1f} MB)")
    print(f"Current Memory Load:      {mem_init['memory_load_pct']:.1f}%")

    if mem_init["avail_commit_mb"] < PRE_LOAD_MIN_COMMIT_MB:
        msg = f"Available commit ({mem_init['avail_commit_mb']:.1f} MB) is below safe cutoff ({PRE_LOAD_MIN_COMMIT_MB:.1f} MB)."
        print(f"\n[SAFETY ABORT] {msg}")
        results["status"] = "ABORTED_PRE_CHECK_COMMIT"
        results["errors"].append(msg)
        _save_results(output_json, results)
        return results

    if mem_init["avail_ram_mb"] < PRE_LOAD_MIN_RAM_MB:
        msg = f"Available physical RAM ({mem_init['avail_ram_mb']:.1f} MB) is below safe cutoff ({PRE_LOAD_MIN_RAM_MB:.1f} MB)."
        print(f"\n[SAFETY ABORT] {msg}")
        results["status"] = "ABORTED_PRE_CHECK_RAM"
        results["errors"].append(msg)
        _save_results(output_json, results)
        return results

    # 2. Check Ollama Accessibility & Pre-existing Residency
    ollama_check = check_ollama_residency()
    results["pre_test_checks"]["ollama_accessible"] = ollama_check["accessible"]
    results["pre_test_checks"]["pre_loaded_models"] = ollama_check["loaded_models"]

    if not ollama_check["accessible"]:
        msg = f"Ollama daemon not accessible: {ollama_check.get('error')}"
        print(f"\n[ABORT] {msg}")
        results["status"] = "ABORTED_OLLAMA_UNAVAILABLE"
        results["errors"].append(msg)
        _save_results(output_json, results)
        return results

    loaded_prior = any(model_name in m for m in ollama_check["loaded_models"])
    if loaded_prior:
        print(f"\n[NOTICE] '{model_name}' was already resident prior to benchmark. User model will not be evicted.")
        results["loaded_by_diagnostic"] = False
    else:
        print(f"\n[NOTICE] '{model_name}' not resident. It will be loaded with keep_alive='{keep_alive_during_test}' and unloaded afterwards.")
        results["loaded_by_diagnostic"] = True

    # 3. Model Loading & Measurement
    loaded_by_diag = results["loaded_by_diagnostic"]
    try:
        import ollama
        print(f"\n[STEP 1] Warming up '{model_name}' with num_ctx={num_ctx}, keep_alive='{keep_alive_during_test}'...")
        t0 = time.perf_counter()

        # Warmup call with num_ctx explicitly configured in options
        ollama.generate(
            model=model_name,
            prompt="",
            keep_alive=keep_alive_during_test,
            options={"num_ctx": num_ctx, "num_thread": num_thread}
        )
        warmup_time = round(time.perf_counter() - t0, 3)
        print(f"  Warmup completed in {warmup_time}s")
        results["warmup_time_s"] = warmup_time

        # Memory check immediately after model load
        time.sleep(0.5)  # Allow Windows commit tracking to stabilize
        mem_load = get_memory_status()
        results["memory_under_load"] = mem_load

        commit_delta_load = round(mem_init["avail_commit_mb"] - mem_load["avail_commit_mb"], 2)
        ram_delta_load = round(mem_init["avail_ram_mb"] - mem_load["avail_ram_mb"], 2)
        results["deltas"]["warmup_commit_delta_mb"] = commit_delta_load
        results["deltas"]["warmup_ram_delta_mb"] = ram_delta_load

        print(f"  Available Commit after Load: {mem_load['avail_commit_mb']:.1f} MB (Delta: +{commit_delta_load:.1f} MB committed)")
        print(f"  Available RAM after Load:    {mem_load['avail_ram_mb']:.1f} MB (Delta: +{ram_delta_load:.1f} MB utilized)")

        # Mid-test Stop Condition Check
        if mem_load["avail_commit_mb"] < POST_LOAD_STOP_COMMIT_MB or mem_load["avail_ram_mb"] < POST_LOAD_STOP_RAM_MB:
            msg = f"Available commit ({mem_load['avail_commit_mb']:.1f} MB) or RAM ({mem_load['avail_ram_mb']:.1f} MB) dropped below post-load threshold. Halting."
            print(f"\n[SAFETY STOP] {msg}")
            results["status"] = "SAFETY_STOPPED_POST_LOAD"
            results["errors"].append(msg)
            return results

        # 4. Tiny Evaluation Call (To trigger and measure active KV cache commitment)
        print(f"\n[STEP 2] Running minimal completion to evaluate active KV cache allocation...")
        t1 = time.perf_counter()
        resp = ollama.generate(
            model=model_name,
            prompt="Respond with the single word 'OK'.",
            keep_alive=keep_alive_during_test,
            options={"num_ctx": num_ctx, "num_thread": num_thread}
        )
        eval_time = round(time.perf_counter() - t1, 3)
        resp_text = resp.get("response", "").strip() if isinstance(resp, dict) else getattr(resp, "response", "").strip()
        print(f"  Eval completed in {eval_time}s -> Response: '{resp_text}'")
        results["eval_time_s"] = eval_time
        results["eval_response"] = resp_text

        time.sleep(0.5)
        mem_eval = get_memory_status()
        results["memory_post_eval"] = mem_eval

        commit_delta_eval = round(mem_init["avail_commit_mb"] - mem_eval["avail_commit_mb"], 2)
        ram_delta_eval = round(mem_init["avail_ram_mb"] - mem_eval["avail_ram_mb"], 2)
        results["deltas"]["post_eval_commit_delta_mb"] = commit_delta_eval
        results["deltas"]["post_eval_ram_delta_mb"] = ram_delta_eval

        print(f"  Available Commit after Eval: {mem_eval['avail_commit_mb']:.1f} MB (Total Commit Delta: +{commit_delta_eval:.1f} MB)")
        print(f"  Available RAM after Eval:    {mem_eval['avail_ram_mb']:.1f} MB (Total RAM Delta: +{ram_delta_eval:.1f} MB)")

        # 5. Comparison against Stage 1.6H Baseline
        commit_savings = round(STAGE_1_6H_BASELINE["commit_delta_mb"] - commit_delta_eval, 2)
        ram_savings = round(STAGE_1_6H_BASELINE["ram_delta_mb"] - ram_delta_eval, 2)

        results["comparison_with_baseline"] = {
            "baseline_default_commit_mb": STAGE_1_6H_BASELINE["commit_delta_mb"],
            "measured_ctx_2048_commit_mb": commit_delta_eval,
            "commit_savings_mb": commit_savings,
            "baseline_default_ram_mb": STAGE_1_6H_BASELINE["ram_delta_mb"],
            "measured_ctx_2048_ram_mb": ram_delta_eval,
            "ram_savings_mb": ram_savings,
        }

        print("\n[COMPARISON WITH STAGE 1.6H BASELINE]")
        print(f"  Default Context Commit Delta (1.6H Baseline): {STAGE_1_6H_BASELINE['commit_delta_mb']:.1f} MB")
        print(f"  num_ctx=2048 Commit Delta (Measured):         {commit_delta_eval:.1f} MB")
        print(f"  Measured Commit Savings from num_ctx=2048:    {commit_savings:+.1f} MB")
        print(f"  Default Context RAM Delta (1.6H Baseline):    {STAGE_1_6H_BASELINE['ram_delta_mb']:.1f} MB")
        print(f"  num_ctx=2048 RAM Delta (Measured):            {ram_delta_eval:.1f} MB")
        print(f"  Measured RAM Savings:                         {ram_savings:+.1f} MB")

        results["status"] = "SUCCESS"

    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        print(f"\n[BENCHMARK ERROR] {err_msg}")
        results["status"] = "FAILED"
        results["errors"].append(err_msg)
        results["traceback"] = traceback.format_exc()

    finally:
        # 6. Guaranteed Cleanup of Diagnostic-Loaded Models
        if loaded_by_diag:
            print(f"\n[CLEANUP] Unloading diagnostic-loaded model '{model_name}' (keep_alive=0)...")
            try:
                import ollama
                ollama.generate(model=model_name, prompt="", keep_alive=0)
                time.sleep(1.0)
                post_cleanup_check = check_ollama_residency()
                mem_cleanup = get_memory_status()
                results["memory_post_cleanup"] = mem_cleanup
                results["post_cleanup_models"] = post_cleanup_check.get("loaded_models", [])

                reclaimed_commit = round(mem_cleanup["avail_commit_mb"] - mem_init["avail_commit_mb"], 2)
                print(f"  Post-cleanup Loaded Models: {post_cleanup_check.get('loaded_models')}")
                print(f"  Available Commit after Cleanup: {mem_cleanup['avail_commit_mb']:.1f} MB (Reclaimed to baseline: {reclaimed_commit:+.1f} MB)")
                print(f"  Available RAM after Cleanup:    {mem_cleanup['avail_ram_mb']:.1f} MB")
            except Exception as ce:
                clean_err = f"Cleanup warning: {ce}"
                print(f"  [CLEANUP WARNING] {clean_err}")
                results["errors"].append(clean_err)

    _save_results(output_json, results)
    print("\n" + "=" * 80)
    print(f"BENCHMARK COMPLETE (Status: {results['status']})")
    print(f"Results written to: {output_json}")
    print("=" * 80)
    return results


def _save_results(path: str, data: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"[WARNING] Could not save results to {path}: {e}")


def main():
    parser = argparse.ArgumentParser(description="ARIS Stage 1.6L Ollama Context Memory Benchmark")
    parser.add_argument("--model", type=str, default="gemma3:1b", help="Ollama model name")
    parser.add_argument("--num-ctx", type=int, default=2048, help="Context size to evaluate")
    parser.add_argument("--num-thread", type=int, default=4, help="Thread count")
    parser.add_argument("--keep-alive", type=str, default="2m", help="Bounded retention duration")
    parser.add_argument("--output", type=str, default="scratch/stage_1_6l_benchmark_results.json", help="Output JSON path")

    args = parser.parse_args()
    run_context_benchmark(
        model_name=args.model,
        num_ctx=args.num_ctx,
        num_thread=args.num_thread,
        keep_alive_during_test=args.keep_alive,
        output_json=args.output,
    )


if __name__ == "__main__":
    main()
