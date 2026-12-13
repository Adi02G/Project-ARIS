"""ARIS Phase 10.8 — Controlled Benchmark Harness.

Establishes reproducible Windows development performance baselines for
task planning and execution without modifying production code.

Workloads:
- BM-1: Single-step execution (fresh TaskPlan, deterministic mock handler)
- BM-2: Two-step dependency chain (fresh TaskPlan, dependent steps)
- BM-3: Three-step dependency chain (fresh TaskPlan, chain of 3 steps)
- BM-4: Plan-size scaling (1, 5, 10, 25, 50 steps; in-memory MAX_STEPS adjustment)
- BM-5: Context copying and scaling (copy counts per step, payload scaling 1KB -> 250KB)
- BM-6: Repeated execution and resource growth (500 iterations, memory drift, failure tracking)
- BM-7: Bounded worker & timeout overhead (real threads with guaranteed Event-driven cleanup)
- BM-8: Concurrent executor calls (SKIPPED per Stage 1 audit findings and prompt directive)

Zero external dependencies: uses Python standard library only.
"""

from copy import deepcopy
import gc
import json
import math
import os
import platform
import sys
import threading
import time
import tracemalloc
from typing import Any, Callable, Dict, List, Optional, Tuple

# Add repository root to path
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import task.task_models as tm
from task.task_models import TaskPlan, TaskStep, TaskState, PlanValidationError
from task.plan_executor import PlanExecutor, ExecutionResult
from task.mock_handlers import get_default_mock_handlers


def calculate_p95(sorted_values: List[float]) -> float:
    """Calculate 95th percentile using nearest-rank method on sorted ascending list.
    
    Formula: index = max(0, min(len - 1, ceil(0.95 * len) - 1))
    """
    if not sorted_values:
        return 0.0
    n = len(sorted_values)
    idx = max(0, min(n - 1, math.ceil(0.95 * n) - 1))
    return sorted_values[idx]


def make_fresh_plan(num_steps: int, task_id_prefix: str = "bm") -> TaskPlan:
    """Create a fresh sequential dependency chain plan with valid dependencies."""
    steps = []
    for i in range(1, num_steps + 1):
        deps = [i - 1] if i > 1 else []
        steps.append(
            TaskStep(
                step_id=i,
                step_type="web_search",
                parameters={"query": f"benchmark topic {i}"},
                dependencies=deps,
            )
        )
    return TaskPlan(
        task_id=f"{task_id_prefix}_{time.perf_counter_ns()}",
        original_request=f"Benchmark plan with {num_steps} steps",
        steps=steps,
    )


def make_payload_plan(num_steps: int, payload: Any, task_id_prefix: str = "bm_payload") -> TaskPlan:
    """Create a fresh plan with initial parameters containing the specified payload."""
    steps = []
    for i in range(1, num_steps + 1):
        deps = [i - 1] if i > 1 else []
        params = {"query": f"step {i}"}
        if i == 1:
            params["data"] = deepcopy(payload)
        steps.append(
            TaskStep(
                step_id=i,
                step_type="payload_step",
                parameters=params,
                dependencies=deps,
            )
        )
    return TaskPlan(
        task_id=f"{task_id_prefix}_{time.perf_counter_ns()}",
        original_request=f"Payload scaling plan with {num_steps} steps",
        steps=steps,
    )


class BenchmarkHarness:
    """Controls execution, isolation, timing, and statistics for all BM workloads."""

    def __init__(self):
        self.results: List[Dict[str, Any]] = []

    def run_bm1_single_step(self, iterations: int = 200, warm_up: int = 20) -> Dict[str, Any]:
        """BM-1: Single-step execution with fresh TaskPlan outside timed region."""
        executor = PlanExecutor()
        
        # Warm-up
        for _ in range(warm_up):
            p = make_fresh_plan(1, "warmup_bm1")
            res = executor.execute(p)
            assert res.success, f"Warmup failed: {res.error}"

        durations_ms: List[float] = []
        failures = 0
        gc.collect()

        for i in range(iterations):
            plan = make_fresh_plan(1, f"bm1_{i}")
            
            t0 = time.perf_counter_ns()
            res = executor.execute(plan)
            t1 = time.perf_counter_ns()
            
            if not res.success:
                failures += 1
            durations_ms.append((t1 - t0) / 1_000_000.0)

        durations_ms.sort()
        median = durations_ms[len(durations_ms) // 2]
        p95 = calculate_p95(durations_ms)
        min_v = durations_ms[0]
        max_v = durations_ms[-1]
        throughput = (1000.0 / median) if median > 0 else 0.0

        return {
            "benchmark": "BM-1: 1-Step Execution",
            "plan_size": "1 step",
            "payload_size": "minimal (<1 KB)",
            "copy_count_per_step": "3",
            "iterations": iterations,
            "warm_up": warm_up,
            "median_ms": median,
            "p95_ms": p95,
            "min_ms": min_v,
            "max_ms": max_v,
            "throughput_ops_sec": throughput,
            "peak_alloc_bytes": "N/A",
            "failures": failures,
            "worker_state": "N/A (sync)",
        }

    def run_bm2_two_step(self, iterations: int = 200, warm_up: int = 20) -> Dict[str, Any]:
        """BM-2: Two-step dependency chain."""
        executor = PlanExecutor()

        # Warm-up
        for _ in range(warm_up):
            p = make_fresh_plan(2, "warmup_bm2")
            res = executor.execute(p)
            assert res.success, f"Warmup failed: {res.error}"

        durations_ms: List[float] = []
        failures = 0
        gc.collect()

        for i in range(iterations):
            plan = make_fresh_plan(2, f"bm2_{i}")
            
            t0 = time.perf_counter_ns()
            res = executor.execute(plan)
            t1 = time.perf_counter_ns()

            if not res.success:
                failures += 1
            durations_ms.append((t1 - t0) / 1_000_000.0)

        durations_ms.sort()
        median = durations_ms[len(durations_ms) // 2]
        p95 = calculate_p95(durations_ms)
        min_v = durations_ms[0]
        max_v = durations_ms[-1]
        throughput = (1000.0 / median) if median > 0 else 0.0

        return {
            "benchmark": "BM-2: 2-Step Chain Execution",
            "plan_size": "2 steps",
            "payload_size": "minimal (<1 KB)",
            "copy_count_per_step": "3",
            "iterations": iterations,
            "warm_up": warm_up,
            "median_ms": median,
            "p95_ms": p95,
            "min_ms": min_v,
            "max_ms": max_v,
            "throughput_ops_sec": throughput,
            "peak_alloc_bytes": "N/A",
            "failures": failures,
            "worker_state": "N/A (sync)",
        }

    def run_bm3_three_step(self, iterations: int = 200, warm_up: int = 20) -> Dict[str, Any]:
        """BM-3: Three-step dependency chain."""
        executor = PlanExecutor()

        # Warm-up
        for _ in range(warm_up):
            p = make_fresh_plan(3, "warmup_bm3")
            res = executor.execute(p)
            assert res.success, f"Warmup failed: {res.error}"

        durations_ms: List[float] = []
        failures = 0
        gc.collect()

        for i in range(iterations):
            plan = make_fresh_plan(3, f"bm3_{i}")
            
            t0 = time.perf_counter_ns()
            res = executor.execute(plan)
            t1 = time.perf_counter_ns()

            if not res.success:
                failures += 1
            durations_ms.append((t1 - t0) / 1_000_000.0)

        durations_ms.sort()
        median = durations_ms[len(durations_ms) // 2]
        p95 = calculate_p95(durations_ms)
        min_v = durations_ms[0]
        max_v = durations_ms[-1]
        throughput = (1000.0 / median) if median > 0 else 0.0

        return {
            "benchmark": "BM-3: 3-Step Chain Execution",
            "plan_size": "3 steps",
            "payload_size": "minimal (<1 KB)",
            "copy_count_per_step": "3",
            "iterations": iterations,
            "warm_up": warm_up,
            "median_ms": median,
            "p95_ms": p95,
            "min_ms": min_v,
            "max_ms": max_v,
            "throughput_ops_sec": throughput,
            "peak_alloc_bytes": "N/A",
            "failures": failures,
            "worker_state": "N/A (sync)",
        }

    def run_bm4_plan_scaling(self, sizes: List[int] = [1, 5, 10, 25, 50], iterations: int = 200, warm_up: int = 15) -> List[Dict[str, Any]]:
        """BM-4: Plan-size scaling across 1, 5, 10, 25, 50 steps.
        
        Note: Production task_models.py defines MAX_STEPS = 4. To benchmark scaling to 50
        steps without modifying files on disk, task.task_models.MAX_STEPS is adjusted in-memory.
        """
        orig_max = tm.MAX_STEPS
        results = []
        executor = PlanExecutor()

        try:
            tm.MAX_STEPS = max(sizes) + 5

            for size in sizes:
                # Warm-up
                for _ in range(warm_up):
                    p = make_fresh_plan(size, f"warmup_bm4_{size}")
                    res = executor.execute(p)
                    assert res.success, f"Warmup failed for size {size}: {res.error}"

                durations_ms: List[float] = []
                failures = 0
                gc.collect()

                for i in range(iterations):
                    plan = make_fresh_plan(size, f"bm4_{size}_{i}")
                    t0 = time.perf_counter_ns()
                    res = executor.execute(plan)
                    t1 = time.perf_counter_ns()

                    if not res.success:
                        failures += 1
                    durations_ms.append((t1 - t0) / 1_000_000.0)

                durations_ms.sort()
                median = durations_ms[len(durations_ms) // 2]
                p95 = calculate_p95(durations_ms)
                min_v = durations_ms[0]
                max_v = durations_ms[-1]
                throughput = (1000.0 / median) if median > 0 else 0.0

                results.append({
                    "benchmark": f"BM-4: Plan Scaling ({size} steps)",
                    "plan_size": f"{size} steps",
                    "payload_size": "minimal (<1 KB)",
                    "copy_count_per_step": "3",
                    "iterations": iterations,
                    "warm_up": warm_up,
                    "median_ms": median,
                    "p95_ms": p95,
                    "min_ms": min_v,
                    "max_ms": max_v,
                    "throughput_ops_sec": throughput,
                    "peak_alloc_bytes": "N/A",
                    "failures": failures,
                    "worker_state": "N/A (sync)",
                })
        finally:
            tm.MAX_STEPS = orig_max

        return results

    def run_bm5_context_copying(self, payload_sizes_kb: List[int] = [1, 10, 50, 100, 250], iterations: int = 200, warm_up: int = 15) -> List[Dict[str, Any]]:
        """BM-5: Context copying and scaling with payload sizes up to 250 KB."""
        results = []

        def echo_handler(params: Dict[str, Any], ctx: Dict[int, Any]) -> Any:
            # Echoes input data into result to simulate real handler passing result downstream
            return {"echo": params.get("data", "ok"), "length": len(str(params.get("data", "")))}

        executor = PlanExecutor(handlers={"payload_step": echo_handler})

        for size_kb in payload_sizes_kb:
            # Generate deterministic payload of exact byte length
            raw_text = "x" * (size_kb * 1024)
            payload_data = {"chunk": raw_text, "size_bytes": len(raw_text)}
            serialized_len = len(json.dumps(payload_data))

            # Warm-up (2-step chain passing payload)
            for _ in range(warm_up):
                p = make_payload_plan(2, payload_data, f"warmup_bm5_{size_kb}")
                res = executor.execute(p)
                assert res.success, f"Warmup failed for payload {size_kb}KB: {res.error}"

            durations_ms: List[float] = []
            failures = 0
            gc.collect()

            tracemalloc.start()
            for i in range(iterations):
                plan = make_payload_plan(2, payload_data, f"bm5_{size_kb}_{i}")
                t0 = time.perf_counter_ns()
                res = executor.execute(plan)
                t1 = time.perf_counter_ns()

                if not res.success:
                    failures += 1
                durations_ms.append((t1 - t0) / 1_000_000.0)

            current_alloc, peak_alloc = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            durations_ms.sort()
            median = durations_ms[len(durations_ms) // 2]
            p95 = calculate_p95(durations_ms)
            min_v = durations_ms[0]
            max_v = durations_ms[-1]
            throughput = (1000.0 / median) if median > 0 else 0.0

            results.append({
                "benchmark": f"BM-5: Context Scaling ({size_kb} KB)",
                "plan_size": "2 steps",
                "payload_size": f"{size_kb} KB ({serialized_len:,} B)",
                "copy_count_per_step": "3",
                "iterations": iterations,
                "warm_up": warm_up,
                "median_ms": median,
                "p95_ms": p95,
                "min_ms": min_v,
                "max_ms": max_v,
                "throughput_ops_sec": throughput,
                "peak_alloc_bytes": f"{peak_alloc:,}",
                "failures": failures,
                "worker_state": "N/A (sync)",
            })

        return results

    def run_bm6_repeated_execution(self, iterations: int = 500, warm_up: int = 25) -> Dict[str, Any]:
        """BM-6: Repeated execution and resource growth monitoring."""
        executor = PlanExecutor()

        # Warm-up
        for _ in range(warm_up):
            p = make_fresh_plan(2, "warmup_bm6")
            res = executor.execute(p)
            assert res.success

        gc.collect()
        tracemalloc.start()
        start_threads = threading.active_count()
        start_alloc, _ = tracemalloc.get_traced_memory()

        durations_ms: List[float] = []
        failures = 0

        for i in range(iterations):
            plan = make_fresh_plan(2, f"bm6_{i}")
            t0 = time.perf_counter_ns()
            res = executor.execute(plan)
            t1 = time.perf_counter_ns()

            if not res.success:
                failures += 1
            durations_ms.append((t1 - t0) / 1_000_000.0)

        end_threads = threading.active_count()
        end_alloc, peak_alloc = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        net_alloc_delta = end_alloc - start_alloc

        durations_ms.sort()
        median = durations_ms[len(durations_ms) // 2]
        p95 = calculate_p95(durations_ms)
        min_v = durations_ms[0]
        max_v = durations_ms[-1]
        throughput = (1000.0 / median) if median > 0 else 0.0

        thread_info = f"threads: {start_threads}->{end_threads} (delta={end_threads - start_threads}, net_mem={net_alloc_delta:+,}B)"

        return {
            "benchmark": "BM-6: Repeated Execution (500x)",
            "plan_size": "2 steps",
            "payload_size": "minimal (<1 KB)",
            "copy_count_per_step": "3",
            "iterations": iterations,
            "warm_up": warm_up,
            "median_ms": median,
            "p95_ms": p95,
            "min_ms": min_v,
            "max_ms": max_v,
            "throughput_ops_sec": throughput,
            "peak_alloc_bytes": f"{peak_alloc:,}",
            "failures": failures,
            "worker_state": thread_info,
        }

    def run_bm7_bounded_workers_and_timeouts(self, iterations: int = 25, warm_up: int = 5) -> List[Dict[str, Any]]:
        """BM-7: Bounded worker and timeout overhead with guaranteed Event-driven cleanup."""
        results = []

        # -------------------------------------------------------------
        # Part A: Timed Execution (Completes before timeout, tests thread spawn overhead)
        # -------------------------------------------------------------
        def fast_worker_handler(params: Dict[str, Any], ctx: Dict[int, Any]) -> str:
            # Minimal simulated work with 1ms sleep
            time.sleep(0.001)
            return "timed_fast_success"

        executor_fast = PlanExecutor(
            handlers={"timed_step": fast_worker_handler},
            default_step_timeout=1.0,
        )

        # Record initial worker state
        start_active = executor_fast.active_worker_count
        start_abandoned = executor_fast.abandoned_worker_count
        start_tracked = executor_fast.total_tracked_workers
        start_threads = threading.active_count()

        # Warm-up
        for _ in range(warm_up):
            step = TaskStep(step_id=1, step_type="timed_step")
            p = TaskPlan(task_id=f"warmup_bm7a_{time.perf_counter_ns()}", original_request="warmup", steps=[step])
            res = executor_fast.execute(p, step_timeout=1.0)
            assert res.success

        durations_fast_ms: List[float] = []
        failures_fast = 0

        for i in range(iterations):
            step = TaskStep(step_id=1, step_type="timed_step")
            plan = TaskPlan(task_id=f"bm7a_{i}_{time.perf_counter_ns()}", original_request="timed_fast", steps=[step])
            
            t0 = time.perf_counter_ns()
            res = executor_fast.execute(plan, step_timeout=1.0)
            t1 = time.perf_counter_ns()

            if not res.success:
                failures_fast += 1
            durations_fast_ms.append((t1 - t0) / 1_000_000.0)

        end_active = executor_fast.active_worker_count
        end_abandoned = executor_fast.abandoned_worker_count
        end_tracked = executor_fast.total_tracked_workers
        end_threads = threading.active_count()

        durations_fast_ms.sort()
        results.append({
            "benchmark": "BM-7a: Timed Worker Normal (1ms work)",
            "plan_size": "1 step",
            "payload_size": "minimal (<1 KB)",
            "copy_count_per_step": "3",
            "iterations": iterations,
            "warm_up": warm_up,
            "median_ms": durations_fast_ms[len(durations_fast_ms) // 2],
            "p95_ms": calculate_p95(durations_fast_ms),
            "min_ms": durations_fast_ms[0],
            "max_ms": durations_fast_ms[-1],
            "throughput_ops_sec": (1000.0 / durations_fast_ms[len(durations_fast_ms) // 2]),
            "peak_alloc_bytes": "N/A",
            "failures": failures_fast,
            "worker_state": f"active: {start_active}->{end_active}, aband: {start_abandoned}->{end_abandoned}, threads: {start_threads}->{end_threads}",
        })

        # -------------------------------------------------------------
        # Part B: Controlled Timeout with Guaranteed Event Release
        # -------------------------------------------------------------
        gate_event = threading.Event()

        def blocking_handler(params: Dict[str, Any], ctx: Dict[int, Any]) -> str:
            # Blocks until released by gate_event or bounded 5s safety backstop
            gate_event.wait(timeout=5.0)
            return "released"

        executor_timeout = PlanExecutor(
            handlers={"blocking_step": blocking_handler},
            default_step_timeout=0.02, # 20ms timeout
            abandoned_worker_cap=50,
        )

        b7b_start_active = executor_timeout.active_worker_count
        b7b_start_abandoned = executor_timeout.abandoned_worker_count
        b7b_start_tracked = executor_timeout.total_tracked_workers
        b7b_start_threads = threading.active_count()

        durations_timeout_ms: List[float] = []
        failures_timeout = 0 # In timeout benchmark, a timed-out step produces success=False (expected)

        for i in range(iterations):
            gate_event.clear()
            step = TaskStep(step_id=1, step_type="blocking_step")
            plan = TaskPlan(task_id=f"bm7b_{i}_{time.perf_counter_ns()}", original_request="timeout_test", steps=[step])

            try:
                t0 = time.perf_counter_ns()
                res = executor_timeout.execute(plan, step_timeout=0.02)
                t1 = time.perf_counter_ns()

                # Timeout should return success=False with state=FAILED
                if res.success or res.state != TaskState.FAILED:
                    failures_timeout += 1

                durations_timeout_ms.append((t1 - t0) / 1_000_000.0)

            finally:
                # STRICT REQUIREMENT: Release blocked worker immediately in finally block
                gate_event.set()
                # Give worker thread a moment to unblock and terminate cleanly
                time.sleep(0.005)
                # Prune finished workers
                executor_timeout._prune_abandoned_workers()

        b7b_end_active = executor_timeout.active_worker_count
        b7b_end_abandoned = executor_timeout.abandoned_worker_count
        b7b_end_tracked = executor_timeout.total_tracked_workers
        b7b_end_threads = threading.active_count()

        durations_timeout_ms.sort()
        results.append({
            "benchmark": "BM-7b: Controlled Timeout (20ms) + Event Release",
            "plan_size": "1 step",
            "payload_size": "minimal (<1 KB)",
            "copy_count_per_step": "3",
            "iterations": iterations,
            "warm_up": 0,
            "median_ms": durations_timeout_ms[len(durations_timeout_ms) // 2],
            "p95_ms": calculate_p95(durations_timeout_ms),
            "min_ms": durations_timeout_ms[0],
            "max_ms": durations_timeout_ms[-1],
            "throughput_ops_sec": (1000.0 / durations_timeout_ms[len(durations_timeout_ms) // 2]),
            "peak_alloc_bytes": "N/A",
            "failures": failures_timeout,
            "worker_state": f"active: {b7b_start_active}->{b7b_end_active}, aband: {b7b_start_abandoned}->{b7b_end_abandoned}, threads: {b7b_start_threads}->{b7b_end_threads}",
        })

        return results

    def run_all(self):
        """Execute all benchmarks and output formatted consolidated table."""
        print("=" * 115)
        print("ARIS PHASE 10.8 — CONTROLLED BENCHMARK HARNESS (STAGE 2)")
        print(f"Platform: {platform.system()} {platform.release()} ({platform.machine()}) | Python {platform.python_version()}")
        print(f"Timestamp: {time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
        print("=" * 115)
        print("Executing BM-1 through BM-7 (BM-8 skipped per directive)...")

        all_rows: List[Dict[str, Any]] = []

        # BM-1
        all_rows.append(self.run_bm1_single_step(iterations=200, warm_up=20))
        # BM-2
        all_rows.append(self.run_bm2_two_step(iterations=200, warm_up=20))
        # BM-3
        all_rows.append(self.run_bm3_three_step(iterations=200, warm_up=20))
        # BM-4
        all_rows.extend(self.run_bm4_plan_scaling(sizes=[1, 5, 10, 25, 50], iterations=200, warm_up=15))
        # BM-5
        all_rows.extend(self.run_bm5_context_copying(payload_sizes_kb=[1, 10, 50, 100, 250], iterations=200, warm_up=15))
        # BM-6
        all_rows.append(self.run_bm6_repeated_execution(iterations=500, warm_up=25))
        # BM-7
        all_rows.extend(self.run_bm7_bounded_workers_and_timeouts(iterations=25, warm_up=5))
        # BM-8 (Documented skipped)
        all_rows.append({
            "benchmark": "BM-8: Concurrent Executor Calls",
            "plan_size": "N/A",
            "payload_size": "N/A",
            "copy_count_per_step": "N/A",
            "iterations": 0,
            "warm_up": 0,
            "median_ms": 0.0,
            "p95_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
            "throughput_ops_sec": 0.0,
            "peak_alloc_bytes": "N/A",
            "failures": 0,
            "worker_state": "SKIPPED (un-guarded concurrent execute() unsafe)",
        })

        self.print_consolidated_table(all_rows)

    def print_consolidated_table(self, rows: List[Dict[str, Any]]):
        """Print the required consolidated results table to stdout."""
        print("\n" + "=" * 165)
        print(f"{'Benchmark':<42} | {'Plan Size':<10} | {'Payload Size':<18} | {'Copies':<6} | {'Iters':<5} | {'Median (ms)':<11} | {'p95 (ms)':<9} | {'Min (ms)':<9} | {'Max (ms)':<9} | {'Throughput (ops/s)':<18} | {'Peak Traced (B)':<15} | {'Failures':<8} | {'Worker / Thread State'}")
        print("-" * 165)
        for r in rows:
            med_str = f"{r['median_ms']:.4f}" if r['iterations'] > 0 else "N/A"
            p95_str = f"{r['p95_ms']:.4f}" if r['iterations'] > 0 else "N/A"
            min_str = f"{r['min_ms']:.4f}" if r['iterations'] > 0 else "N/A"
            max_str = f"{r['max_ms']:.4f}" if r['iterations'] > 0 else "N/A"
            tp_str = f"{r['throughput_ops_sec']:,.1f}" if r['throughput_ops_sec'] > 0 else "N/A"
            
            print(f"{r['benchmark']:<42} | {r['plan_size']:<10} | {r['payload_size']:<18} | {r['copy_count_per_step']:<6} | {r['iterations']:<5} | {med_str:<11} | {p95_str:<9} | {min_str:<9} | {max_str:<9} | {tp_str:<18} | {r['peak_alloc_bytes']:<15} | {r['failures']:<8} | {r['worker_state']}")
        print("=" * 165)
        print("Percentile calculation method: nearest-rank on sorted values (index = ceil(0.95 * N) - 1).")
        print("All timing metrics derived via time.perf_counter_ns() outside printing/reporting regions.")
        print("=" * 165 + "\n")


if __name__ == "__main__":
    harness = BenchmarkHarness()
    harness.run_all()
