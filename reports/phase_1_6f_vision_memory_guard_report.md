# ARIS Phase 1.6F — Vision Memory Safety Guard Report

**Date:** 2026-10-21  
**Status:** IMPLEMENTED & VALIDATED (Defense in Depth)  
**Deliverable:** `reports/phase_1_6f_vision_memory_guard_report.md`  
**Scope:** Safeguard against vision inference under insufficient system physical memory  

---

## 1. Executive Summary

In Stage 1.6E, investigation of the crash symptom `unable to alloc 1152000 bytes` established that the fatal error was a `Tcl_Panic` inside `tcl86t.dll` triggered when native `malloc(1,152,000)` returned `NULL` while Tkinter attempted to allocate an $800 \times 480 \times 3$ 24-bit RGB bitmap buffer for the ARIS GUI. This failure coincided with Ollama loading `moondream:latest` (a 1.7 GB multimodal model) into system RAM when free physical memory was only ~1.11 GB.

In Stage 1.6F, a narrow, testable vision memory safety guard was implemented as **defense in depth**. The guard queries available physical memory using standard library mechanisms immediately before dispatching local vision inference to Ollama. If available memory is below the safety threshold, the heavy inference call is bypassed, and a clear, natural language explanation is returned through the standard voice response pipeline.

---

## 2. Exact Guard Location & Implementation

### 2.1 Memory Query Utility (`core/vision_models.py`)
A cross-platform memory query function was added to [`core/vision_models.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/vision_models.py):
- **Windows Implementation:** Uses `ctypes.windll.kernel32.GlobalMemoryStatusEx` with `MEMORYSTATUSEX.ullAvailPhys` to obtain real-time available physical memory with microsecond latency and zero external dependencies.
- **Linux Implementation:** Parses `/proc/meminfo` (`MemAvailable:`) for SBC / Raspberry Pi compatibility.
- **Documented Safe Fallback (Fail-Open):** If memory status cannot be queried (unsupported OS or permission failure), the function returns `None`. The model logs an informational warning and permits inference to proceed so that vision functionality is not disabled on unmonitored systems.

```python
def get_available_memory_mb() -> Optional[float]:
    """Query the operating system for currently available physical RAM in megabytes (MB)."""
    try:
        if sys.platform == "win32":
            ...
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return float(stat.ullAvailPhys) / (1024.0 * 1024.0)
            return None
        elif sys.platform.startswith("linux"):
            if os.path.exists("/proc/meminfo"):
                with open("/proc/meminfo", "r", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("MemAvailable:"):
                            return float(line.split()[1]) / 1024.0
            return None
        return None
    except Exception:
        return None
```

### 2.2 Threshold Configuration & Validation
The minimum RAM requirement defaults to **1500.0 MB** and is fully configurable via:
1. Explicit constructor argument `min_ram_mb: Optional[float] = None`
2. Environment variable `ARIS_VISION_MIN_RAM_MB`

Configuration validation (`_resolve_min_ram_mb`) safely guards against `NaN`, `inf`, negative values, or malformed strings, falling back to `DEFAULT_VISION_MIN_RAM_MB` (1500.0 MB).

### 2.3 Narrow Pre-Inference Guard (`OllamaVisionModel.analyze_image`)
Immediately before formatting the chat payload and invoking `self._client.chat()`, `OllamaVisionModel.analyze_image()` checks:
```python
avail_mb = self.get_available_memory_mb()
if avail_mb is not None and avail_mb < self.min_ram_mb:
    print(
        f"[VISION MEMORY GUARD] Skipping vision model inference: "
        f"{avail_mb:.1f} MB available is below safety threshold of {self.min_ram_mb:.1f} MB",
        flush=True,
    )
    return (
        f"Vision Error: Insufficient memory for vision model "
        f"({avail_mb:.0f} MB available, {self.min_ram_mb:.0f} MB required)."
    )
```

### 2.4 Natural Voice Response Mapping (`core/orchestrator.py`)
In [`core/orchestrator.py:_handle_vision_request`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py#L1239-L1253), the error response is mapped into natural spoken language:
```python
if "insufficient memory" in lower_err or "low memory" in lower_err:
    spoken_response = "I cannot analyze the image because available system memory is too low."
```
This ensures the low-memory state is clearly communicated to the user via TTS and cannot be confused with a successful vision description or generic crash.

---

## 3. Threshold Rationale & Stated Uncertainty

### 3.1 Initial Provisional Threshold
- **Selected Value:** `1500.0 MB` (1.5 GB).
- **Rationale:**
  - `moondream:latest` model weights on disk: ~1.7 GB.
  - Active runtime memory for Ollama model execution + context tensors: ~1.8 – 2.2 GB.
  - ARIS resident memory (Faster-Whisper, OpenWakeWord, PortAudio streams): ~600 – 850 MB.
  - Tkinter GUI double-buffer requirement: 1.15 MB contiguous memory per frame update ($800 \times 480 \times 3$).
  - When free system RAM drops below 1.5 GB, committing 1.7+ GB forces the OS into aggressive paging and heap fragmentation, leaving insufficient contiguous memory for Tkinter's DIB section.

### 3.2 Explicit Uncertainty & Causal Scope
- **Defense in Depth Only:** Model file size on disk does not directly equate to peak inference memory. Peak memory depends on Ollama's internal quantization, layer offloading, and GPU vs. CPU execution.
- **Root Cause Not Conclusively Proven:** While correlation between the Ollama memory spike and the Tcl/Tk heap allocation failure is strong, other contributing factors (e.g. OpenCV Windows Media Foundation COM thread accumulation or GDI handle exhaustion) have not been eliminated. This guard prevents the known high-risk trigger condition but does not guarantee immunity from all possible allocation failures.

---

## 4. Test Verification Results

### 4.1 Focused Test Suite: `scratch/test_vision_memory_safety.py`
Command: `.\venv\Scripts\python.exe -m unittest scratch/test_vision_memory_safety.py`

| Test Case | Description | Result |
| :--- | :--- | :---: |
| `test_low_memory_prevents_ollama_call` | Verifies Ollama `chat` API is bypassed when RAM < threshold; returns distinct error. | **PASS** |
| `test_sufficient_memory_permits_normal_inference` | Verifies inference proceeds normally when RAM >= threshold. | **PASS** |
| `test_memory_query_failure_follows_safe_fallback` | Verifies `None` memory query permits inference (fail-open) without crashing. | **PASS** |
| `test_user_facing_response_indicates_memory_low` | Verifies orchestrator formats error to natural speech: *"I cannot analyze the image because available system memory is too low."* | **PASS** |
| `test_threshold_configuration_and_validation` | Verifies constructor arg, `ARIS_VISION_MIN_RAM_MB` env var, and invalid/NaN fallbacks. | **PASS** |
| `test_real_get_available_memory_mb` | Verifies live OS memory query returns a valid positive float on Windows without errors. | **PASS** |
| `test_existing_vision_error_handling_preserved` | Verifies camera unavailable, model unavailable, and missing file error paths are preserved. | **PASS** |

**Summary: 7/7 tests passed in 2.375s.**

### 4.2 Vision Model Interface Suite: `scratch/test_vision_model_interface.py`
Command: `.\venv\Scripts\python.exe scratch/test_vision_model_interface.py`
- Abstract base class enforcement, concrete inheritance, return type contracts, offline safety: **6/6 passed**.

### 4.3 Full Regression Suite

| Regression Suite | Test File | Tests Run | Result | Duration |
| :--- | :--- | :---: | :---: | :---: |
| 1. Voice Lifecycle Fixes | `scratch/test_voice_lifecycle_fixes.py` | 24 | **PASS** | 1.060s |
| 2. Whisper Vocabulary Hint | `scratch/test_whisper_vocabulary_hint.py` | 23 | **PASS** | 0.558s |
| 3. Search Relevance Gate | `scratch/test_search_relevance_gate.py` | 25 | **PASS** | 0.110s |
| 4. Live Information Grounding | `scratch/test_live_information_grounding.py` | 22 | **PASS** | 0.067s |
| 5. Memory Commands | `scratch/test_memory_commands.py` | 17 | **PASS** | 0.119s |
| 6. Fact Extraction | `scratch/test_fact_extraction.py` | 43 | **PASS** | 1.155s |
| **Total Automated Tests** | — | **167** | **167 PASSED (0 FAIL)** | **5.444s** |

---

## 5. Remaining Crash Risks

1. **Mid-Inference Memory Drain:** The memory check is executed immediately before `self._client.chat()` starts. If memory is depleted *during* active inference by another background process, Ollama could still induce system paging.
2. **Tkinter GUI Animation Heap Churn:** The Tkinter animation loop continues cycling face images at 500ms intervals during `BotStates.THINKING`. Throttling animation frequency during vision requests is a candidate for future hardening.
3. **OpenCV Media Foundation Driver State:** On Windows, OpenCV uses `CAP_MSMF` by default, which spawns background COM threads that may fail to release system capture buffers on device read timeouts.

---

## 6. Safe Manual Verification Procedure

To safely verify the memory guard in a live environment without triggering real memory pressure:

1. **Simulate Low-Memory Condition via Environment Variable:**
   ```powershell
   # Set a threshold higher than total system RAM (e.g. 50 GB)
   $env:ARIS_VISION_MIN_RAM_MB = "50000"
   .\venv\Scripts\python.exe agent.py
   ```
2. **Trigger Vision Request:**
   Speak: *"What are you seeing?"*
3. **Verify Expected Behavior:**
   - Faster-Whisper transcribes speech.
   - Intent classifies as `VISION_REQUEST`.
   - Console outputs:
     `[VISION MEMORY GUARD] Skipping vision model inference: ... MB available is below safety threshold of 50000.0 MB`
   - ARIS speaks: *"I cannot analyze the image because available system memory is too low."*
   - ARIS cleanly transitions back to `IDLE` state.
   - **No fatal crash or `Tcl_Panic` occurs.**
4. **Restore Normal Operation:**
   ```powershell
   Remove-Item Env:\ARIS_VISION_MIN_RAM_MB
   ```

---

## 7. Preservation Confirmation

- `TRACKER.md` preserved without changes.
- All existing tracked, untracked, and ignored files preserved.
- No git staging, commits, stashes, resets, or pushes executed.
- Zero external dependencies added.
- Audio lifecycle, VAD default (0.70), vocabulary prompt, wake-word resampling, and shared audio mutex preserved untouched.
- OpenCV backend and GUI animation timing preserved unchanged.

---

**Stage 1.6F complete. Automated results and diff await operator review. No live vision model inference performed.**
