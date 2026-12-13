# ARIS Stage 1.6H — Safe Faster-Whisper Allocation Diagnostic Plan

**Date:** 2026-10-22  
**Status:** PREPARED (AWAITING OPERATOR REVIEW — NOT EXECUTED)  
**Deliverables Prepared:**  
- [`scratch/diagnose_whisper_mkl_malloc.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/diagnose_whisper_mkl_malloc.py)  
- [`reports/phase_1_6h_whisper_diagnostic_plan.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_1_6h_whisper_diagnostic_plan.md)  

---

## 1. Preflight Inspection

### 1.1 Findings from Phase 1.6G
- The error `mkl_malloc: failed to allocate memory` originates directly from Intel MKL memory allocation inside `ctranslate2.dll` (`src/cpu/allocator.cc`).
- The failure occurs at model load time ([`agents/audio_agent.py:L700`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L700)) when `WhisperModel("tiny.en", device="cpu", compute_type="int8")` attempts to allocate ~75 MB for model weights and MKL thread-local GEMM workspaces.
- Standalone execution of `WhisperModel` outside of ARIS succeeds cleanly on the exact recorded audio fixture.

### 1.2 Inspection of Existing Audio Fixture (`input.wav`)
- **Status:** Verified present on disk at project root.
- **Header & Format Validation:**
  - Channels: `1` (Mono)
  - Sample Width: `2` bytes (16-bit PCM)
  - Sampling Rate: `44,100 Hz`
  - Frame Count: `216,090` frames
  - Duration: `4.90 seconds`
- **Assessment:** Valid 16-bit PCM mono audio matching the exact recording from the live Stage 1.6E/1.6G verification run.

### 1.3 Pre-test System Memory & Ollama Model Residency
- **Physical RAM:**
  - Total: `15.69 GB`
  - Available: `1.47 GB` free (~90% system memory in use).
- **Virtual Memory / Commit Limit:**
  - Total Commit Limit: `30.90 GB`
  - Available Commit Charge: `3.07 GB` free (~90% commit capacity utilized).
- **Ollama Residency:**
  - Query via `ollama.ps()`: `models=[]` (No models currently loaded).
  - Pre-test Ollama state is clean and reliably queryable.

---

## 2. Safety Constraints and Abort Criteria

To safeguard system stability and avoid interfering with running user tasks, the diagnostic script implements the following safety controls:

1. **Strict Subprocess Isolation:**
   Every test step is executed in an independent child process (`sys.executable scratch/diagnose_whisper_mkl_malloc.py --subtest ...`). This ensures that memory allocations, CTranslate2 model instances, OpenMP thread pools, and MKL buffers from prior runs are completely destroyed and cannot contaminate subsequent tests.
2. **No Persistent Memory Locking (`keep_alive=-1` Prohibited):**
   The diagnostic will **never** use `keep_alive=-1`. If the optional Ollama test is run, it uses a bounded timeout (`keep_alive="3m"`).
3. **Preservation of Pre-existing User Models:**
   `check_ollama_residency()` queries `ollama.ps()` prior to the test. If `gemma3:1b` (or any other model) was already resident, the diagnostic notes this and **will not** unload it after testing. Only models explicitly loaded by the diagnostic are unloaded.
4. **Guaranteed Try-Finally Cleanup:**
   Model loading is wrapped in a `try ... finally` block. If `loaded_by_diagnostic` is true, cleanup is executed immediately with `ollama.generate(model="gemma3:1b", prompt="", keep_alive=0)`. Post-cleanup residency is verified.
5. **Pre-Test Memory Safeguards & Explicit Abort Cutoffs:**
   Before running any subtest, the orchestrator queries `GlobalMemoryStatusEx`:
   - **Commit Cutoff:** If available commit drops below **1024 MB (1.0 GB)**, further testing is immediately aborted.
   - **RAM Cutoff:** If available physical RAM drops below **512 MB**, further testing is immediately aborted.
6. **No Microphone or GUI Access:**
   The script does not instantiate Tkinter, does not start Pygame, and does not open PortAudio microphone streams.

---

## 3. Diagnostic Test Suite Design

The script [`scratch/diagnose_whisper_mkl_malloc.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/diagnose_whisper_mkl_malloc.py) defines 5 distinct test scenarios:

| Test ID | Name | Subprocess Mode | CTranslate2 `cpu_threads` | Ollama Status | Primary Objective |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **TEST_1** | Main Thread Baseline | `main_thread` | `4` | Unloaded | Determine if Whisper loads and transcribes cleanly in a clean child process on the main thread. |
| **TEST_2** | Worker Thread Context | `worker_thread` | `4` | Unloaded | Determine if initializing and executing Whisper inside a background `threading.Thread` triggers MKL allocation issues. |
| **TEST_3** | Single Core Threading | `main_thread` | `1` | Unloaded | Determine if constraining CTranslate2 to 1 thread eliminates MKL thread-pool memory contention. |
| **TEST_4** | Quad Core Threading | `main_thread` | `4` | Unloaded | Fresh-subprocess control run for direct comparison with Test 3 under identical process conditions. |
| **TEST_5** | Ollama Residency Contention | `main_thread` | `4` | `gemma3:1b` Loaded (`keep_alive="3m"`) | Determine if system commit pressure from a resident Ollama LLM causes `mkl_malloc` failure during Whisper initialization. |

### Test Data Collected per Subtest
- Subprocess return code and stderr.
- Physical RAM and system commit charge before and after execution.
- Model initialization time and success/failure status.
- Transcription time, transcribed text, and success/failure status.
- Exact exception type, error message, and traceback on failure.

---

## 4. Outcome Interpretation Matrix

| Observation | Hypothesis Established / Conclusion | Recommended Production Action |
| :--- | :--- | :--- |
| **All Tests (1–5) PASS** | The failure is **not** caused by thread context, thread count, or Ollama residency in isolation. It requires the full ARIS runtime stack (Tkinter GUI bitmaps + OpenCV video capture + OpenWakeWord ONNX + SoundDevice streams concurrently). | Move Whisper model initialization out of the lazy interactive path and into `warm_up_logic()` at startup before runtime buffers are allocated. |
| **TEST_1 PASS, TEST_2 FAILS (`mkl_malloc`)** | The failure is caused by **Worker Thread Context**. Intel MKL thread-local storage/workspaces fail when initialized from a secondary Python thread. | Pre-initialize `WhisperModel` on the main GUI thread during startup or warmup, before delegating transcription calls. |
| **TEST_3 PASS, TEST_4 FAILS (`mkl_malloc`)** | The failure is caused by **CTranslate2 Multi-Thread Contention**. High logical core counts (16 cores) trigger oversized MKL thread pools. | Explicitly pass `cpu_threads=1` or `cpu_threads=2` in [`agents/audio_agent.py:L700`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L700). |
| **TEST_1–4 PASS, TEST_5 FAILS (`mkl_malloc`)** | The failure is caused by **Ollama System Commit Contention**. Resident LLMs exhaust Windows commit headroom, causing `VirtualAlloc(MEM_COMMIT)` to fail. | Eagerly allocate Faster-Whisper *before* Ollama warmup, configure commit safeguards, or optimize model residency lifecycles. |
| **TEST_1 FAILS (`mkl_malloc`)** | The failure is a baseline environment/dependency constraint under current host memory load. | Investigate global host memory availability, pagefile sizing, or package build configurations. |

---

## 5. Execution Instructions (For Operator Review)

When approved by the operator, the diagnostic suite can be run using either of the following commands:

**Full Suite (Tests 1–5):**
```powershell
.\venv\Scripts\python.exe scratch/diagnose_whisper_mkl_malloc.py
```

**Fast / Non-Contention Suite (Tests 1–4, Skipping Test 5 Ollama Contention):**
```powershell
.\venv\Scripts\python.exe scratch/diagnose_whisper_mkl_malloc.py --skip-ollama
```

Results will be printed to stdout and saved in structured JSON format to:
`scratch/stage_1_6h_whisper_diagnostic_results.json`.

---

## 6. Preservation Confirmation

- `TRACKER.md` preserved without modification.
- All existing tracked, untracked, and ignored files preserved.
- No packages installed, upgraded, or removed.
- No production code modified.
- Diagnostic script prepared but **not executed**.

---

**Stage 1.6H diagnostic preparation complete. Deliverables and plan await operator review. No tests executed and no production code modified.**
