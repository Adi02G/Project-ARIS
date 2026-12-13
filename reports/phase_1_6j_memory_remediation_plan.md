# ARIS Stage 1.6J — Minimal Memory Remediation Plan

**Date:** 2026-10-22  
**Status:** PROPOSED PLAN (AWAITING OPERATOR APPROVAL — NO CODE MODIFIED)  
**Deliverable:** `reports/phase_1_6j_memory_remediation_plan.md`  
**Scope:** Root-cause analysis, lifecycle audit, and minimal safe remediation plan for Faster-Whisper `mkl_malloc` allocation failure  
**Author:** Antigravity (Pair Programming Assistant)  

---

## 1. Executive Summary & Objective

During live ARIS voice interactions (Stages 1.6E and 1.6G), consecutive speech recognition cycles failed at the transcription phase with:
```text
[AUDIO_AGENT] Transcribing 'input.wav'...
[AUDIO_AGENT] Loading Faster-Whisper (tiny.en)...
[AUDIO_AGENT ERROR] Transcription Error: mkl_malloc: failed to allocate memory
```

Empirical diagnostics in Stage 1.6H proved that Faster-Whisper (`tiny.en`) operates flawlessly in isolation across both main and worker threads (Tests 1–4 passed with 100% success). However, Test 5 revealed that loading the local language model (`gemma3:1b`) in Ollama consumed over **2,064 MB** of Windows virtual commit charge and **557 MB** of physical RAM, driving available host commit from ~2,754 MB down to **689.6 MB** and triggering a safety abort before Whisper could even be loaded under Ollama load.

The objective of Stage 1.6J is to determine the **smallest safe fix** for this failure. This report conducts a thorough code audit of Ollama request lifecycles and model residency in `agent.py`, `core/llm_manager.py`, `agents/audio_agent.py`, and `core/vision_models.py`. It answers five foundational architectural questions, evaluates the leading hypothesis against hard test data, details the recommended minimal remediation strategy, and defines an empirical validation plan with explicit acceptance criteria and stop conditions.

> [!IMPORTANT]
> **Strict Read-Only Enforcement:** In accordance with the Stage 1.6J directive, no production code has been modified, no dependencies installed, no tests executed, and no models loaded. This document is an architectural blueprint awaiting operator signoff.

---

## 2. Distinction: Confirmed Facts, Agent Test Results, and Hypotheses

To maintain absolute engineering integrity, all findings are categorized into three distinct epistemic classes:

### 2.1 Confirmed Facts (Source Code Inspection & Static Binary Verification)
- **F-01 (Error Origin):** The error string `mkl_malloc: failed to allocate memory` is hardcoded in `ctranslate2.dll` (`src/cpu/allocator.cc`). It is thrown when Intel MKL's aligned memory allocator returns `NULL` following an unsuccessful Windows `VirtualAlloc(MEM_COMMIT)` syscall.
- **F-02 (Failure Point):** The failure occurs in `agents/audio_agent.py:L700` (`self._whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")`). Because `_whisper_model` is lazily initialized on the first user utterance, `self._whisper_model` remains `None` after failure, causing every subsequent voice turn to repeat the failing allocation.
- **F-03 (Host Architecture):** The runtime environment is 64-bit Python 3.13.5 AMD64 on Windows 11. Process virtual address space is 128 TB; 32-bit user-mode address exhaustion is not the cause.
- **F-04 (Host Saturation):** Total host RAM is 16,068.7 MB (~15.7 GB); total commit limit (RAM + Pagefile) is 31,636.8 MB (~30.9 GB). Background host processes (Windows OS, IDE, web browsers) keep committed memory between 28,900 MB and 29,500 MB (~91.5% to 93.2% saturation), leaving only **~2,700 MB of available commit headroom**.
- **F-05 (Hardcoded Keep-Alive in Warmup):** In `core/llm_manager.py:L53`, `OllamaBackend.warm_up()` explicitly passes `keep_alive=-1` as a hardcoded integer literal to `ollama.generate()`.
- **F-06 (Top-level vs Options Disconnect):** In `core/llm_manager.py:L66-73`, `OllamaBackend.chat()` passes `opts` (which includes `'keep_alive': '-1'`) into `options=opts`. In the installed Ollama Python client (`ollama/_client.py:L351-352`), `keep_alive` is a top-level parameter, not a field of `Options`. Thus, `keep_alive` in `chat()` defaults to `None`, relying on the daemon's existing retention state.
- **F-07 (Audio Fixture Integrity):** Direct wave header analysis of `input.wav` confirms 1 channel, 16-bit PCM, 44,100 Hz, 4.90s duration (432,224 bytes). Transformed float32 tensors require < 500 KB. There is zero audio tensor dimension explosion.

### 2.2 Agent-Reported Test Results (Stage 1.6H Diagnostic Results)
- **R-01 (Whisper Isolated Baseline):** In `scratch/stage_1_6h_whisper_diagnostic_results.json`, Test 1 (main thread, `cpu_threads=4`) succeeded in 1.98s init, 1.25s transcribe.
- **R-02 (Whisper Worker Thread):** Test 2 (worker thread matching ARIS concurrency) succeeded in 1.57s init, 0.81s transcribe. Worker thread context alone is not the cause.
- **R-03 (Whisper Virtual Commit Footprint):** Faster-Whisper (`tiny.en`) initialization consumed **1,304.9 MB to 1,382.9 MB** of system commit charge across all 4 isolated runs (average: **~1,350 MB**).
- **R-04 (Single-Core Threading Delta):** Test 3 (`cpu_threads=1`) consumed 1,319.8 MB commit vs 1,380.7 MB in Test 4 (`cpu_threads=4`). Constraining threads reduced commit by ~60.9 MB.
- **R-05 (Ollama Gemma Footprint & Safety Abort):** Test 5 attempted to load `gemma3:1b` with `keep_alive="3m"`. System commit dropped from 2,754.2 MB to **689.6 MB** (a commit delta of **2,064.6 MB**), and available physical RAM dropped to **464.7 MB**. The diagnostic script aborted before loading Whisper because headroom fell below safety thresholds (1,024 MB commit / 512 MB RAM).

### 2.3 Hypotheses
- **H-01 (Leading Hypothesis — System Commit Collision):** When Gemma is resident (~2,064 MB commit), host available commit is reduced to ~689 MB. Faster-Whisper requires ~1,350 MB to commit its MKL workspaces and CTranslate2 weight buffers. Because $1,350\text{ MB} > 689\text{ MB}$, Windows `VirtualAlloc(MEM_COMMIT)` fails with error 1455 (`ERROR_COMMITMENT_LIMIT`), causing `mkl_malloc` to return `NULL`.
- **H-02 (Ollama KV Cache Scaling):** `gemma3:1b` context size (`num_ctx`) is currently unconfigured and defaults to Ollama's 4,096 or 8,192 token buffer. Limiting `num_ctx` to 1,024 or 2,048 will reduce Gemma's commit charge by 400–600 MB.
- **H-03 (Keep-Alive Insufficiency):** Changing `keep_alive` alone (e.g. to `10m`) cannot resolve the failure on the first turn or during active conversation, because Gemma remains resident for the entire duration of the interval.
- **H-04 (Pagefile Remediation):** Increasing the host Windows pagefile by 4 GB expands commit headroom from ~2,700 MB to ~6,700 MB, permanently eliminating allocation collisions regardless of model residency order.

---

## 3. Exact Files and Code Locations Involved

| File Path | Lines | Component / Function | Current Implementation & Role |
| :--- | :--- | :--- | :--- |
| [`agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py) | `L67-73` | Global `OLLAMA_OPTIONS` | Hardcodes `'keep_alive': '-1'`, `'num_thread': 4`. |
| [`agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py) | `L153-157` | `BotGUI.__init__()` | Instantiates `LLMManager` with `OLLAMA_OPTIONS`. |
| [`agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py) | `L492, L531-532` | `transcribe_audio()` | Calls `AudioAgent.transcribe()` inside background thread `safe_main_execution`. |
| [`agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py) | `L507-511` | `warm_up_logic()` | Calls `self.llm_manager.warm_up()`. Does **not** warm up Whisper. |
| [`core/llm_manager.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/llm_manager.py) | `L12-18` | `DEFAULT_OLLAMA_OPTIONS` | Hardcodes `"keep_alive": "-1"`, `"num_thread": 4`, without `num_ctx`. |
| [`core/llm_manager.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/llm_manager.py) | `L51-57` | `OllamaBackend.warm_up()` | Hardcodes `ollama.generate(model=model, prompt="", keep_alive=-1)`. |
| [`core/llm_manager.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/llm_manager.py) | `L66-73` | `OllamaBackend.chat()` / `chat_stream()` | Passes `options=opts`; omits top-level `keep_alive` parameter. |
| [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py) | `L697-700` | `AudioAgent.transcribe()` | Lazy loads `WhisperModel("tiny.en", device="cpu", compute_type="int8")` on demand without thread bounds. |
| [`core/vision_models.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/vision_models.py) | `L15-21` | `DEFAULT_OLLAMA_OPTIONS` | Hardcodes `"keep_alive": "-1"`. Already guarded by `min_ram_mb` (1,500 MB). |

---

## 4. Investigation Answers to the Five Core Questions

### Q1: Where `keep_alive: -1` is configured and which requests use it?
- **Configuration Locations:**
  1. `agent.py:L68`: Defined in dictionary `OLLAMA_OPTIONS`.
  2. `core/llm_manager.py:L13`: Defined in dictionary `DEFAULT_OLLAMA_OPTIONS`.
  3. `core/vision_models.py:L16`: Defined in dictionary `DEFAULT_OLLAMA_OPTIONS`.
  4. `core/llm_manager.py:L53`: Hardcoded literal integer `-1` in `ollama.generate(model=model, prompt="", keep_alive=-1)`.
- **Which Requests Use It:**
  - **Explicitly Used:** `LLMManager.warm_up()` at startup (`agent.py:L509`). This request successfully tells the Ollama daemon to pin `gemma3:1b` indefinitely.
  - **Omitted / Ineffective:** In `OllamaBackend.chat()` and `chat_stream()`, `'keep_alive': '-1'` is placed inside the `options` dictionary (`opts`). In the Ollama client library (`_client.py`), `options` maps to `Options` fields, which do not include `keep_alive`. `keep_alive` is a top-level parameter of `ChatRequest`. Therefore, regular chat requests omit `keep_alive`, relying entirely on the indefinite residency established during `warm_up()`.

### Q2: Whether a bounded `keep_alive` interval, such as `10m`, allows Gemma to unload when idle?
- **Yes, but ONLY after a full 10 minutes of uninterrupted inactivity.**
- If the Ollama request specifies `keep_alive: "10m"`, the Ollama daemon starts an idle countdown timer upon request completion. If no further requests are made to that model within 600 seconds, the daemon evicts the model from memory.
- However, during active ARIS usage, user utterances occur every 10–60 seconds. Each interaction triggers an LLM request, which resets the idle timer. Consequently, during any active conversation session, Gemma will **never** be unloaded by an idle timeout.

### Q3: Whether the startup warm-up or subsequent requests immediately reload Gemma?
- **Yes, immediately.**
- **At Startup:** In `agent.py:L507-511`, `warm_up_logic()` runs immediately upon GUI launch in a background thread, eagerly loading Gemma into Ollama memory before the user ever speaks.
- **On First User Turn:** When the user utters their first phrase (typically within 15–30 seconds of booting), Gemma is guaranteed to still be resident in Ollama memory.
- **If Gemma Ever Unloads:** If the system is left idle for > 10 minutes and Gemma unloads, the very next user query routed through `orchestrator.handle_request()` will immediately call `llm_manager.chat()`, causing Ollama to reload Gemma back into memory on that turn.

### Q4: Whether Gemma and Whisper can remain resident simultaneously?
- **No, not under current host commit headroom and default Ollama settings.**
- **The Mathematical Reality:**
  $$\text{Available Host Commit Headroom} \approx 2,700\text{ MB}$$
  $$\text{Ollama Gemma Footprint (measured)} \approx 2,064\text{ MB}$$
  $$\text{Faster-Whisper Footprint (measured)} \approx 1,350\text{ MB}$$
  $$\text{Total Required Commit} = 2,064\text{ MB} + 1,350\text{ MB} = 3,414\text{ MB}$$
  $$\text{Commit Deficit} = 2,700\text{ MB} - 3,414\text{ MB} = \mathbf{-714\text{ MB}}$$
- When Gemma is loaded, available commit drops to ~689 MB. Faster-Whisper requires ~1,350 MB to initialize CTranslate2 and allocate Intel MKL thread workspaces across 16 logical cores. The system commit limit is breached, Windows denies memory allocation, and `mkl_malloc` fails.

### Q5: Whether changing `keep_alive` alone is likely to resolve the allocation failure, and what evidence is missing?
- **Changing `keep_alive` alone WILL NOT resolve the failure.**
- **Why it Fails:**
  1. On Turn 1 (first user query after startup), Gemma is still resident because 10 minutes have not elapsed since `warm_up_logic()`. Whisper will still crash with `mkl_malloc`.
  2. On Turn 2 (active conversation), Gemma was re-accessed during Turn 1's LLM response, keeping it resident. Whisper (if re-attempting load) will still crash.
  3. If the user waits 11 minutes for Gemma to unload, Whisper might load, but the subsequent LLM request will attempt to load Gemma into the remaining ~1,350 MB headroom, causing Ollama or Windows to crash with out-of-memory.
- **Missing Evidence:**
  1. **KV Cache Footprint (`num_ctx`):** We have not measured the exact commit savings of setting `num_ctx: 1024` or `2048` in Ollama for `gemma3:1b`. Theory suggests savings of 400–600 MB, which could bring the combined total down to ~2,800 MB, close to the 2,700 MB boundary.
  2. **Pagefile Scaling:** We have not tested the system with a 4 GB pagefile expansion, which would raise commit headroom to ~6,700 MB and definitively resolve the conflict.

---

## 5. Recommended Minimal Remediation Strategy

To achieve 100% stability without introducing cold-start latency spikes or degrading conversation quality, a coordinated three-layer remediation is recommended:

```mermaid
flowchart TD
    subgraph S1["1. Host Environmental Fix (Highest Impact)"]
        H1["Expand Windows Pagefile by 4 GB\nHeadroom increases: 2,700 MB -> 6,700 MB"]
    end

    subgraph S2["2. Ollama Memory Footprint Capping"]
        O1["Set num_ctx: 2048 in DEFAULT_OLLAMA_OPTIONS\nReduces Gemma commit by ~400-600 MB"]
        O2["Set keep_alive: '10m' in OllamaBackend\nAllows idle model reclamation"]
    end

    subgraph S3["3. Whisper Lifecycle Inversion"]
        W1["Move Whisper init to warm_up_logic() at startup\nEliminates lazy load collision during user speech"]
        W2["Pass cpu_threads: 2 to WhisperModel\nPrevents oversized MKL thread pool allocations"]
    end

    H1 --> O1
    O1 --> O2
    O2 --> W1
    W1 --> W2
```

### 5.1 Minimal Production Code Changes (When Approved)

#### 1. In `core/llm_manager.py`:
- Update `DEFAULT_OLLAMA_OPTIONS` to include `num_ctx` and a bounded `keep_alive`:
  ```python
  DEFAULT_OLLAMA_OPTIONS = {
      "keep_alive": "10m",
      "num_ctx": 2048,
      "num_thread": 4,
      "temperature": 0.7,
      "top_k": 40,
      "top_p": 0.9,
  }
  ```
- In `OllamaBackend.warm_up()`:
  Replace hardcoded `-1` with the configured `keep_alive`:
  ```python
  def warm_up(self, model: str):
      try:
          ka = self.default_options.get("keep_alive", "10m")
          ollama.generate(model=model, prompt="", keep_alive=ka, options=self.default_options)
          return True
      except Exception as e:
          print(f"[LLM] Failed to warm up {model}: {e}", flush=True)
          return False
  ```
- In `OllamaBackend.chat()` and `chat_stream()`:
  Extract and pass `keep_alive` as a top-level parameter to `ollama.chat()`:
  ```python
  ka = opts.pop("keep_alive", "10m")
  response = ollama.chat(model=model, messages=messages, stream=False, options=opts, keep_alive=ka)
  ```

#### 2. In `agents/audio_agent.py`:
- Add `cpu_threads=2` to `WhisperModel` initialization:
  ```python
  self._whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=2)
  ```
- Expose an explicit `load_whisper()` method:
  ```python
  def load_whisper(self) -> bool:
      """Eagerly initialize Faster-Whisper during startup warmup."""
      if self._whisper_model is None and not self.use_whisper_cpp:
          try:
              from faster_whisper import WhisperModel
              print("[AUDIO_AGENT] Eagerly loading Faster-Whisper (tiny.en, cpu_threads=2)...", flush=True)
              self._whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=2)
              return True
          except Exception as e:
              print(f"[AUDIO_AGENT ERROR] Failed to preload Whisper: {e}", flush=True)
              return False
      return True
  ```

#### 3. In `agent.py`:
- In `warm_up_logic()`, load Whisper **before** LLM warm-up:
  ```python
  def warm_up_logic(self):
      self.set_state(BotStates.WARMUP, "ARIS warming up...")
      # 1. Preload Whisper on the main warmup thread
      self.audio_agent.load_whisper()
      # 2. Warm up LLM with bounded context and keep-alive
      self.llm_manager.warm_up()
      self.sound_manager.play_greeting()
      print("Models loaded.", flush=True)
  ```

### 5.2 Recommended Host Prerequisite
- **Windows Virtual Memory (Pagefile):** Increase the paging file on the primary drive by 4,096 MB (or configure to "System Managed Size"). This expands total commit limit from 31.6 GB to ~35.6 GB, ensuring that the host OS and ARIS have at least 6.0 GB of commit headroom under all background load conditions.

---

## 6. Risks, Limitations, and Rollback Procedure

### 6.1 Risks & Limitations
| Risk | Severity | Mitigation |
| :--- | :---: | :--- |
| **Startup Delay:** Preloading Whisper at startup adds ~1.5–2.0s to initial boot time. | Low | Boot occurs asynchronously in background thread while GUI displays "ARIS warming up...". Greeting sound plays when complete. |
| **Context Truncation (`num_ctx: 2048`):** Extremely long conversation histories (> 2,048 tokens) could be truncated. | Low | ARIS voice assistant responses are concise (1–3 sentences); history is already capped to 10 turns in `agent.py:L600`. 2,048 tokens is ~1,500 words. |
| **Idle Eviction Latency:** If idle for > 10m, the first subsequent query takes 1.5–2.5s for Gemma to reload into memory. | Low | Bounded `10m` is generous. ARIS plays its thinking sound loop during reasoning, providing smooth user feedback. |

### 6.2 Rollback Procedure
If any unexpected instability occurs during implementation:
1. Revert `agent.py`, `core/llm_manager.py`, and `agents/audio_agent.py` to their pre-remediation commit states using git checkout on those three files.
2. Verify with `git status` that no other files are affected.
3. Post-remediation status will cleanly restore the exact prior behavior without affecting `TRACKER.md` or existing reports.

---

## 7. Safe, Measurable Validation Plan

The validation plan consists of two sequential phases: an isolated scratch verification script followed by a non-interactive synthetic end-to-end test.

### Phase 1: Isolated Scratch Preflight (`scratch/validate_memory_remediation.py`)
Before touching production code, run a non-destructive script that:
1. Logs baseline Win32 `GlobalMemoryStatusEx` (RAM and Commit).
2. Initializes `WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=2)` in a subprocess.
3. Logs memory deltas and verifies transcription of `input.wav`.
4. Executes `ollama.generate(model="gemma3:1b", prompt="Hello", keep_alive="10m", options={"num_ctx": 2048, "num_thread": 4})`.
5. Logs memory deltas and verifies co-residency headroom.
6. Re-executes Whisper transcription on `input.wav` while Gemma is resident.
7. Unloads Gemma (`keep_alive=0`) and verifies memory recovery.

### Phase 2: Live ARIS Staged Turn Verification
Once the isolated preflight succeeds and production edits are applied:
1. **Startup Check:** Launch ARIS with synthetic input (or run warmup sequence). Confirm log:
   `[AUDIO_AGENT] Eagerly loading Faster-Whisper (tiny.en, cpu_threads=2)...`
   Confirm available commit charge remains $\ge 1,000\text{ MB}$.
2. **Turn 1 (Whisper Execution):** Feed `input.wav` into `transcribe_audio()`.
   - Confirm: Zero `mkl_malloc` errors.
   - Confirm transcription: `"Who is the chief minister of Karnataka?"`.
   - Confirm latency: $\le 1.5\text{s}$.
3. **Turn 1 Response (LLM Execution):** Verify `chat_and_respond()` completes with streaming text and Piper TTS playback.
4. **Repeated Voice Turns (Turns 2 and 3):** Repeat voice transcription and LLM inference twice more in rapid succession (< 30s interval) to verify sustained co-residency stability.
5. **Post-Turn Memory Check:** Query `GlobalMemoryStatusEx` after Turn 3. Verify no memory leaks.

---

## 8. Explicit Acceptance Criteria and Stop Conditions

### 8.1 Quantitative Acceptance Criteria
| Metric | Acceptance Threshold | Measurement Method |
| :--- | :---: | :--- |
| **Whisper Initialization Success Rate** | **100% (0 errors)** | Log inspection for `mkl_malloc` or `RuntimeError` |
| **Consecutive Voice Turn Transcriptions** | **3 / 3 Successful** | Transcription of `input.wav` matches expected text |
| **Whisper Transcription Latency** | **$\le 1.8\text{ seconds}$** | Wall-clock execution time of `transcribe()` |
| **LLM Time-to-First-Token** | **$\le 3.0\text{ seconds}$** | Measured from query dispatch to first stream chunk |
| **Minimum Available System Commit** | **$\ge 500\text{ MB}$ at all times** | Win32 `ullAvailPageFile` polling |
| **Minimum Available Physical RAM** | **$\ge 350\text{ MB}$ at all times** | Win32 `ullAvailPhys` polling |
| **Idle Model Reclamation** | **Gemma unloads after 10m** | Verified via `ollama.ps()` |

### 8.2 Explicit Stop Conditions (Immediate Abort Triggers)
If any of the following conditions occur during validation, testing must halt immediately:
1. Any occurrence of `mkl_malloc: failed to allocate memory` or `Intel MKL FATAL ERROR`.
2. Available system commit drops below **300 MB**.
3. Available physical RAM drops below **250 MB**.
4. Ollama daemon returns HTTP 500 (`out of memory`) or the Ollama process crashes.
5. Faster-Whisper hangs for $> 10$ seconds on `input.wav`.

---

## 9. Preservation Confirmation

- **Production Code:** Untouched. No edits made to `agent.py`, `agents/audio_agent.py`, `core/llm_manager.py`, or any other module.
- **TRACKER.md:** Strictly preserved without edits.
- **Dependencies:** No packages installed, updated, or uninstalled.
- **Environment:** No settings or pagefile changes applied.
- **Workspaces & Files:** All tracked, untracked, ignored, and user-modified files preserved.

---

**Stage 1.6J minimal memory remediation plan is complete. The proposed plan awaits operator review and explicit approval before any code modifications are made.**
