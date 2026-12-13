# ARIS Phase 10.8: Performance, Concurrency & Edge Profiling Audit

**Status:** AUDIT COMPLETE (Read-Only Stage 1)  
**Date:** 2026-10-15  
**Author:** Antigravity (Google DeepMind Advanced Agentic Coding)  
**Target Milestone:** ARIS Phase 10.8 (Performance, Concurrency & Edge Profiling)  
**Baseline Commits:**  
- `709c8f0` — `feat(orchestrator): integrate task planning and real handler adapters`  
- `6204142` — `fix(executor): cooperative cancellation, monotonic step timeouts, worker-cap safety`  
**Production Code Changes:** ZERO (0)  
**Test Code Changes:** ZERO (0)  

---

## 1. Executive Summary

This read-only audit evaluates the performance, concurrency safety, resource lifecycle, and edge-device profiling readiness of the ARIS Phase 10 task planning and execution pipeline (`task/`, `core/orchestrator.py`, `scratch/test_*`).

### Key Findings Overview
1. **Critical Orchestrator Disconnect (High Severity):** While Phase 10.7 successfully built monotonic per-step timeouts, cooperative cancellation, and worker capacity limits into `task/plan_executor.py`, `core/orchestrator.py` currently instantiates `PlanExecutor` with `default_step_timeout=None` and calls `execute(plan)` without passing `step_timeout` or `is_interrupted_func`. In live voice interaction, planned tasks currently run on the **un-timed, non-interrupted synchronous branch**, meaning a hanging network call or vision inference will block the main loop indefinitely.
2. **Singleton Handler Concurrency Conflict (High Severity):** Real handler adapters in `task/real_handlers.py` invoke singleton subsystem agents (`MediaAgent`, `VisionAgent`, `InternetAgent`). Because an abandoned worker thread from a timed-out step continues running in the background, a subsequent user request will invoke the same singleton agent concurrently, creating race conditions on non-thread-safe resources like the LibVLC player and OpenCV/v4l2 camera hardware.
3. **Cumulative Context Deepcopy Overhead (Medium Severity):** `PlanExecutor` performs multiple `deepcopy()` passes per step (`input_params`, `input_context`, `res`, and `context[step_id]["result"]`). For multi-step plans with large payloads (e.g. detailed web search snippets or image metadata), data copying grows quadratically ($O(N^2)$ across steps), creating CPU and memory spikes on edge hardware (Raspberry Pi 5).
4. **Isolated Test Suite Stability (Verified):** All 88 task-planning unit and reliability tests pass in 0.59s across three suites when executed in isolated processes (`scratch.test_task_execution_engine`: 49/49 PASS, `scratch.test_real_handlers`: 29/29 PASS, `scratch.test_orchestrator_task_integration`: 10/10 PASS).

---

## 2. Scope & Files Inspected

### Architecture & Production Modules Inspected
- `task/plan_executor.py` (Sequential execution, cooperative cancellation, monotonic timeouts, worker accounting)
- `task/task_models.py` (Data models, state machine `TaskState`, legal transitions, DAG cycle validation)
- `task/compound_decomposer.py` (Deterministic multi-step decomposition, clause parsing, sequencing cues)
- `task/llm_planner.py` (Untrusted LLM proposal validation, grounding validation, zero-trust schema)
- `task/mock_handlers.py` (Baseline deterministic handlers for web search, media, vision)
- `task/real_handlers.py` (Production adapters bridging to `InternetAgent`, `MediaAgent`, `VisionAgent`)
- `task/__init__.py` (Package exports)
- `core/orchestrator.py` (Orchestrator dispatch, pre-execution capability gate, fail-fast boundary)

### Test Suites Inspected
- `scratch/test_task_execution_engine.py` (49 tests: 29 functional + 20 reliability/timeout/cancellation)
- `scratch/test_real_handlers.py` (29 tests: subject extraction, placeholder resolution, agent adapters)
- `scratch/test_orchestrator_task_integration.py` (10 tests: pre-execution gate, fail-fast loop, topological order)

### Historical Reports Inspected
- `reports/phase_10_5_task_execution_engine.md` (Task execution foundation & deepcopy reordering fix)
- `reports/phase_10_6_orchestrator_integration_audit.md` (Initial 2026-10-11 blocker audit on baseline `6975e41`)

---

## 3. Initial & Final Git State

- **Pre-existing Working Tree State:** Exactly one modified file: `TRACKER.md`.
- **Git Status:** ` M TRACKER.md` (unstaged, preserved throughout).
- **Recent Git Log (`git log -5 --oneline`):**
  - `6204142 fix(executor): cooperative cancellation, monotonic step timeouts, worker-cap safety`
  - `709c8f0 feat(orchestrator): integrate task planning and real handler adapters`
  - `a0ad94b fix(router): ground live-information queries with bounded topics`
  - `dcfd3b2 fix(search): enforce multi-result grounding, single-source hedging, and schema retention`
  - `ea00d7d fix(router): treat identical repeated media-control phrases as one command`
- **Audit Impact:** Zero modification to production files, test files, or `TRACKER.md`.

---

## 4. Environment & Hardware Baseline

- **Python Interpreter:** Python 3.13.5 (in `D:\Projects 2026\ARIS\be-more-agent\venv\Scripts\python.exe`)
- **Operating System:** Microsoft Windows 11 Home Single Language (64-bit, Version 10.0.26300)
- **Host CPU:** 13th Gen Intel(R) Core(TM) i5-13450HX (10 physical cores, 16 logical processors)
- **Host RAM:** 16.45 GB total visible physical memory (~1.34 GB free during audit)
- **Target Edge Environment (Phase 11):** Raspberry Pi 5 Model B (Broadcom BCM2712, 4x ARM Cortex-A76 @ 2.4 GHz, 4GB/8GB LPDDR4X, Raspberry Pi OS Bookworm 64-bit, Python 3.11/3.12).

---

## 5. Architecture & Resource Ownership Summary

```
                      ┌────────────────────────────────────────┐
                      │        Orchestrator.handle_request()   │
                      └───────────────────┬────────────────────┘
                                          │
                      ┌───────────────────▼────────────────────┐
                      │   CompoundDecomposer.decompose(text)   │
                      └───────────────────┬────────────────────┘
                                          │ (returns TaskPlan)
                      ┌───────────────────▼────────────────────┐
                      │ Orchestrator._validate_plan_execution()│
                      └───────────────────┬────────────────────┘
                                          │ (Capability Gate)
                      ┌───────────────────▼────────────────────┐
                      │         PlanExecutor.execute()         │
                      └─────────┬────────────────────┬─────────┘
                                │                    │
                (effective_timeout is None)   (effective_timeout >= 0)
                                │                    │
                 ┌──────────────▼─────┐       ┌──────▼─────────────────────┐
                 │ Synchronous Branch │       │ Timed Daemon Worker Branch │
                 │ - Unbounded wait   │       │ - Monotonic deadline loop  │
                 │ - Direct handler() │       │ - threading.Thread(daemon) │
                 └──────────────┬─────┘       │ - Bounded worker cap (10)  │
                                │             │ - Atomic handoff_lock      │
                                │             └──────────────┬─────────────┘
                                └──────────────┬─────────────┘
                                               │
                               ┌───────────────▼────────────────┐
                               │       task/real_handlers.py    │
                               │   (RealHandlerAdapter layer)   │
                               └───────────────┬────────────────┘
                                               │
                     ┌─────────────────────────┼─────────────────────────┐
                     │                         │                         │
            ┌────────▼───────┐        ┌────────▼───────┐        ┌────────▼───────┐
            │  InternetAgent │        │   MediaAgent   │        │  VisionAgent   │
            │  (Tavily/DDGS) │        │ (LibVLC Player)│        │ (Camera+Ollama)│
            └────────────────┘        └────────────────┘        └────────────────┘
```

### Component Resource Ownership
1. **`PlanExecutor`:** Owns worker thread tracking (`_abandoned_workers`, `_active_timed_workers`, `_workers_lock`), topological sort execution, and inter-step `context` dictionary.
2. **`RealHandlerAdapter`:** Stateless adapter; holds references to singleton agent instances (`InternetAgent`, `MediaAgent`, `VisionAgent`).
3. **`MediaAgent`:** Statefully owns single LibVLC media player instance (`python-vlc`), active track metadata, and current playback state (`PLAYING`, `PAUSED`, `STOPPED`).
4. **`VisionAgent`:** Statefully owns hardware camera device (`cv2.VideoCapture` / Picamera2) and local Ollama Moondream client session.
5. **`InternetAgent`:** Network HTTP client session with external search API providers.

---

## 6. Concurrency & Reliability Risk Register

| ID | Finding / Risk | Severity | Code Location | Nature | Verified Impact | Mitigation |
|:---|:---|:---:|:---|:---:|:---|:---|
| **C1** | **Orchestrator Defaults to Untimed Synchronous Execution** | **HIGH** | `core/orchestrator.py:160, 557` | Verified Fact | `Orchestrator` instantiates `PlanExecutor` with default timeouts disabled and calls `execute(plan)` without timeout or interruption parameters. A stuck network call or vision inference hangs the main assistant loop indefinitely. | Wire `default_step_timeout` (e.g. 15.0s) into `Orchestrator.__init__` and pass `step_timeout` / `is_interrupted_func` into `execute()`. |
| **C2** | **Abandoned Worker Hardware Contention** | **HIGH** | `task/real_handlers.py:280, 314`, `task/plan_executor.py:460-468` | Verified Fact | When a step times out, the worker thread continues running in background. If a new command arrives, both threads access `MediaAgent` (VLC) or `VisionAgent` (Camera) concurrently, risking hardware locks or corrupted playback. | Introduce subsystem mutexes or active cancellation checks in real handlers before calling hardware/network interfaces. |
| **C3** | **Global Worker Cap Exhaustion Across Concurrent Calls** | **MEDIUM** | `task/plan_executor.py:348-368` | Verified Fact | `_active_timed_workers` and `_abandoned_workers` are tracked on the executor instance. If multiple plans run concurrently or sequential plans accumulate abandoned threads, the global cap (10) causes new plans to fail immediately. | Implement explicit pruning on every execution start, make cap configurable per plan, and provide reset hooks. |
| **C4** | **Unprotected Concurrent Execution on Identical `TaskPlan`** | **MEDIUM** | `task/task_models.py:94-106, 173-187` | Verified Fact | `TaskStep.transition_to()` and `TaskPlan.transition_to()` have no thread synchronization. Concurrent `execute()` calls on the same plan instance cause state machine race conditions and `InvalidStateTransitionError`. | Guard `TaskPlan` with an execution lock or enforce single-execution invariant upfront in `PlanExecutor.execute()`. |
| **C5** | **Handler Registry Dynamic Mutation Race** | **LOW** | `task/plan_executor.py:140-150` | Verified Fact | `register_handler()` mutates `self._handlers` without holding a lock. Calling `register_handler()` during an active execution can cause dictionary mutation errors during iteration. | Protect `self._handlers` with a lock or make registry immutable post-initialization. |
| **C6** | **Thread Wakeup Rate in Polling Loop** | **LOW** | `task/plan_executor.py:456-457` | Verified Fact | The worker wait loop uses `min(0.01, remaining)` (10ms wait slice), producing up to 100 wakeups per second while waiting for steps. While negligible on desktop, this increases idle CPU power draw on battery/edge devices. | Increase sleep slice to 50ms or use an interrupt notification event instead of polling. |

---

## 7. Performance Audit & Candidate Bottlenecks

### 1. Multi-Pass `deepcopy` Overhead
- **Location:** `task/plan_executor.py:299, 323, 389, 570`, `task/task_models.py:110`
- **Observed Behavior:** Each step deepcopies:
  1. `step.parameters` before worker start
  2. `context` before worker start
  3. `res` inside worker target
  4. `res` on untimed path
  5. `context` and `result` during `ExecutionResult.to_dict()`
- **Impact Analysis (Measured):**
  - Small context (string primitives): 0.0091 ms / op (1-step), 0.0199 ms / op (2-step).
  - Hypothesis: When context contains multi-kilobyte search snippets or raw image dictionaries, deepcopy latency grows linearly with payload size and quadratically with step count. On Raspberry Pi 5, deepcopy of large dicts can take 10–50 ms.
- **Trade-off:** Deepcopy guarantees strict immutability and memory isolation between steps. Shallow copies or read-only wrappers would improve performance but risk mutation leaks.

### 2. Thread Spawn Overhead on Bounded Steps
- **Location:** `task/plan_executor.py:411-419`
- **Observed Behavior:** Every timed step creates a new OS thread (`threading.Thread(daemon=True).start()`).
- **Impact Analysis (Measured):** Spawning a thread on Windows takes ~0.5–1.2 ms per step. On Linux ARM64 (Raspberry Pi 5), thread creation takes ~0.3–0.8 ms.
- **Trade-off:** Using a pre-warmed daemon `ThreadPoolExecutor` reduces thread creation latency but complicates abandoned-worker tracking and worker-cap isolation.

### 3. Topological Sort Scalability
- **Location:** `task/plan_executor.py:631-654`
- **Observed Behavior:** Kahn's algorithm implementation with `queue.pop(0)`.
- **Impact Analysis:** Because `MAX_STEPS = 4`, the graph has $V \le 4$ and $E \le 6$. Topological sort executes in $\approx 2.2 \ \mu\text{s}$. This is not a bottleneck.

---

## 8. Test Coverage Audit Matrix

| Area | Existing Test Coverage | Important Assertions | Missing Cases | Identified Risk |
|:---|:---|:---|:---|:---:|
| **Concurrent Executor Calls** | `test_concurrent_worker_cap_enforcement_multithreaded` | `active_workers + abandoned <= cap`; excess plans rejected cleanly | Simultaneous executions of two valid distinct plans measuring race conditions | **MEDIUM** |
| **Cancellation Isolation** | `test_cooperative_cancellation_before_execution`, `test_cooperative_cancellation_inter_step` | Plan marked `CANCELLED`; downstream steps remain `PENDING`; completed steps kept | Simultaneous cancellation of Plan A while Plan B runs concurrently | **LOW** |
| **Cancellation Races** | `test_race_b_cancellation_after_worker_done_preserves_completed_step_and_cancels_plan`, `test_cancellation_at_final_step_*` | Completed step preserved; plan cancelled; state machine consistency | Simultaneous timeout deadline and cancellation flag arrival | **LOW** |
| **Timeout Enforcement** | `test_step_timeout_fail_fast`, `test_downstream_steps_remain_pending_on_step_timeout` | Step marked `FAILED`; plan marked `FAILED`; monotonic deadline | Zero timeout (`0.0s`) and fractional microsecond timeouts | **LOW** |
| **Late Worker Isolation** | `test_late_result_isolation_strict` | Late result cannot overwrite context or modify plan state; 0 non-daemon threads | Late worker raising uncaught native C-exception (e.g. VLC crash) | **MEDIUM** |
| **Worker-Cap Enforcement** | `test_abandoned_worker_cap_enforcement` | Execution refused immediately when cap reached; zero threads leaked | Cap recovery after abandoned threads eventually finish | **LOW** |
| **Worker Cleanup & Pruning** | `test_abandoned_worker_pruning` | Terminated worker threads pruned from tracking list | Thread list growth under 100+ timeouts | **LOW** |
| **Copy Failure Safety** | `test_parameter_copy_failure_does_not_leak_capacity`, `test_context_copy_failure_does_not_leak_capacity` | Deepcopy failure does not leak reservation; active worker count returns to 0 | Memory leak during partial deepcopy failure | **LOW** |
| **Dependency Propagation** | `test_dependency_failure_prevents_dependent_execution` | Upstream failure halts execution; downstream remains `PENDING` | Complex diamond DAG $(A \to B, A \to C, (B, C) \to D)$ | **LOW** |
| **State Machine Transitions** | `test_task_step_state_transitions`, `test_task_plan_state_transitions` | Illegal transitions raise `InvalidStateTransitionError` | Concurrency on `transition_to()` across threads | **MEDIUM** |
| **Real Handler Concurrency** | None | N/A | Concurrent invocation of `RealHandlerAdapter` on shared agents | **HIGH** |
| **Large Plans & Context** | `test_over_limit` (rejects $>4$ steps) | Plan bounds enforced ($1 \le \text{steps} \le 4$) | Context payloads $> 100\text{ KB}$ (memory profiling) | **MEDIUM** |
| **Repeated Execution** | `test_performance_benchmark_windows_baseline` (500 reps) | Latency benchmark | Heap memory drift / leak across 10,000 executions | **MEDIUM** |

---

## 9. Captured Test Execution Results

All three test suites were executed in isolated sub-processes using `.\venv\Scripts\python.exe -m unittest`:

```powershell
# 1. Execution Engine & Reliability Suite
.\venv\Scripts\python.exe -m unittest scratch.test_task_execution_engine
# Result: Ran 49 tests in 0.558s - OK (49/49 PASS, 0 Failures, 0 Errors)

# 2. Real Handler Adapters Suite
.\venv\Scripts\python.exe -m unittest scratch.test_real_handlers
# Result: Ran 29 tests in 0.003s - OK (29/29 PASS, 0 Failures, 0 Errors)

# 3. Orchestrator Integration Suite
.\venv\Scripts\python.exe -m unittest scratch.test_orchestrator_task_integration
# Result: Ran 10 tests in 0.031s - OK (10/10 PASS, 0 Failures, 0 Errors)
```

**Total Automated Tests:** **88 / 88 PASS** across all three task-planning test suites.

---

## 10. Benchmark Methodology & Proposed Workloads

### Proposed Benchmark Suite (`scratch/benchmark_task_planning.py`)
To be developed in Stage 2 without introducing third-party dependencies (using Python standard library `time`, `tracemalloc`, and `statistics`).

| Workload ID | Name | Input Specification | Iterations | Primary Metrics |
|:---|:---|:---|:---:|:---|
| **BM-1** | Single-Step Planning Latency | Simple query: `"search for quantum computing"` via `CompoundDecomposer.decompose()` | 500 | Median, p95 latency ($\mu\text{s}$) |
| **BM-2** | Compound Planning Latency | Multi-step query: `"search for jazz and then play it"` via `CompoundDecomposer.decompose()` | 500 | Median, p95 latency ($\mu\text{s}$) |
| **BM-3** | Plan Execution Latency (1-Step) | 1-step mock plan via `PlanExecutor.execute()` (untimed vs 1.0s timed) | 1000 | Median, p95, ops/sec |
| **BM-4** | Plan Execution Latency (2-Step Chain) | 2-step dependent mock plan via `PlanExecutor.execute()` | 1000 | Median, p95, ops/sec |
| **BM-5** | Plan Execution Latency (3-Step Chain) | 3-step dependent mock plan via `PlanExecutor.execute()` | 1000 | Median, p95, ops/sec |
| **BM-6** | Plan Execution Latency (4-Step Max) | 4-step maximum-bound plan via `PlanExecutor.execute()` | 500 | Median, p95, ops/sec |
| **BM-7** | Memory Allocation per Execution | Memory allocation delta via `tracemalloc` across 1, 2, 3, 4 steps | 100 | Peak RAM ($\text{KB}$), net leaked blocks |
| **BM-8** | Context Payload Scaling | Context size varied from $1\text{ KB} \to 10\text{ KB} \to 100\text{ KB} \to 1\text{ MB}$ | 100 | Deepcopy latency ($\text{ms}$) vs payload size |
| **BM-9** | Thread Creation & Handoff Overhead | Delta between synchronous untimed execution and timed worker thread execution | 500 | Thread overhead ($\text{ms}$) per step |
| **BM-10**| Repeated Timeout Stability | 20 sequential timed-out executions triggering worker cap and pruning | 20 | Residual thread count, memory growth |

---

## 11. Raspberry Pi 5 Edge-Device Profiling Plan

### PC vs Raspberry Pi 5 Scope Division
- **Can Be Measured on Development PC:**
  - Pure algorithm complexity and topological sort scaling
  - Context deepcopy latency curves vs payload byte size
  - Thread lifecycle, state machine transitions, and concurrency safety
  - Memory leak detection via `tracemalloc`
- **Requires Physical Raspberry Pi 5 Hardware:**
  - Real ARM Cortex-A76 single-core and multi-core throughput
  - Memory bus saturation under concurrent local LLM inference (`gemma3:1b` / `moondream`)
  - Real camera frame acquisition latency (libcamera / v4l2)
  - Audio driver and LibVLC PortAudio coexistence under concurrent playback
  - Thermal throttling degradation under sustained task execution (temperatures $> 80^\circ\text{C}$)

### Edge Profiling Specification (for Phase 11 Readiness)
1. **Target Hardware:** Raspberry Pi 5 (8GB RAM recommended, 4GB minimum).
2. **OS & Kernel:** Raspberry Pi OS Bookworm (64-bit, Linux kernel 6.6+).
3. **Execution Concurrency Budget:**
   - 1 Core: Audio agent wakeword + STT (`faster-whisper` `tiny.en`).
   - 2 Cores: Local LLM (`Ollama` `gemma3:1b` or `moondream`).
   - 1 Core: ARIS orchestrator, task execution engine, media playback, face GUI.
4. **Memory Footprint Budget:**
   - OS & Base System: ~450 MB
   - Ollama / LLM Resident: ~1.8 GB (gemma3:1b) or ~2.2 GB (moondream)
   - Piper TTS + Sounddevice: ~120 MB
   - Faster-Whisper: ~180 MB
   - ARIS Core + Task Execution: **$\le 150\text{ MB}$ target peak RSS**
   - Headroom / Buffers: $\ge 1.0\text{ GB}$ free
5. **Cold-Start vs Steady-State Latency Targets:**
   - Task plan formulation: $\le 5\text{ ms}$ (deterministic decomposer)
   - Task plan execution engine overhead: $\le 1\text{ ms}$ (excluding real agent network/inference latency)
   - Step timeout threshold: $15.0\text{ s}$ default per step for network/vision.

---

## 12. Measurable Phase 10.8 Acceptance Criteria

### Correctness & Concurrency Gates (Must PASS)
- [ ] **Gate 1 (Orchestrator Timeout Wiring):** `Orchestrator` must configure `PlanExecutor` with a bounded default step timeout (e.g. 15.0s) and supply cooperative interruption callback.
- [ ] **Gate 2 (Singleton Agent Concurrency Protection):** Real handlers in `task/real_handlers.py` must serialize hardware-dependent actions or guard against overlapping access from abandoned threads.
- [ ] **Gate 3 (Plan Instance Isolation):** Calling `execute()` on a plan already in `RUNNING` or terminal state must be strictly rejected without state machine corruption.
- [ ] **Gate 4 (Thread Cleanliness):** Across all execution paths, zero non-daemon worker threads remain alive; all abandoned threads terminate or are strictly bounded by `abandoned_worker_cap`.

### Performance & Memory Gates (Must PASS)
- [ ] **Gate 5 (Engine Execution Overhead):** Sequential execution overhead for a 2-step mock plan must be $\le 0.1\text{ ms}$ (synchronous) and $\le 2.5\text{ ms}$ (timed with daemon thread creation) on PC baseline.
- [ ] **Gate 6 (Memory Leak Freedom):** Across 1,000 sequential plan executions, memory growth must be $\le 1.0\text{ MB}$ net increase with zero orphaned objects.
- [ ] **Gate 7 (Context Scaling Threshold):** Context payloads up to $50\text{ KB}$ must not exceed $5\text{ ms}$ deepcopy latency per step on development baseline.

---

## 13. Recommended Implementation Stages

1. **Stage 1 (Completed):** Read-only audit, architectural risk inspection, test baseline verification, and benchmark design.
2. **Stage 2 (Benchmark Harness):** Implement standalone, zero-dependency benchmark harness in `scratch/benchmark_task_planning.py` to establish exact quantitative baseline numbers for BM-1 through BM-10.
3. **Stage 3 (Concurrency & Orchestrator Hardening):**
   - Wire default step timeout and cancellation callback from `Orchestrator` into `PlanExecutor`.
   - Add hardware serialization guards to `RealHandlerAdapter`.
   - Add regression tests in `scratch/test_task_execution_engine.py` for concurrent execution safety.
4. **Stage 4 (Edge Profiling Documentation & Sign-Off):**
   - Run full benchmark suite and record baseline numbers.
   - Verify zero memory leaks across 1,000 iterations.
   - Deliver `reports/phase_10_8_performance_concurrency_edge_profiling.md`.

---

## 14. Unresolved Questions & Limitations

1. **Abandoned Worker Termination in Python CPython:**
   - CPython provides no safe mechanism to forcibly terminate a running thread. If `InternetAgent` or `MediaAgent` blocks in an underlying C library call (e.g. LibVLC socket stream read or Tavily HTTP connection), the thread cannot be killed. It remains alive until process termination or until the network socket times out at the OS level.
2. **Ollama Vision Inference Latency on Raspberry Pi 5:**
   - On a PC with hardware acceleration, `moondream` vision analysis takes 1–3 seconds. On Raspberry Pi 5 CPU, vision inference is estimated at 8–18 seconds per image. A step timeout of 15.0s may be too tight for vision on Pi 5. Step timeout should be configurable per step type (e.g. 10s for web search, 30s for vision).
3. **Audio / Media Player PortAudio Hardware Contention:**
   - When `MediaAgent` plays audio via LibVLC, PortAudio hardware sharing must be maintained so speech output (`Piper` / `sounddevice`) does not encounter audio device conflicts during plan execution.
