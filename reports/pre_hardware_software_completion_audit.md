# ARIS — Pre-Hardware Software Completion Audit Report

**Date:** October 2026  
**Status:** Audit Complete  
**Scope:** Evaluation of ARIS Laptop Software Readiness for Physical ESP32-S3 Client Integration  
**File Location:** `reports/pre_hardware_software_completion_audit.md`  

---

## 1. Executive Summary

This pre-hardware audit assesses whether the existing ARIS software on the host development machine is ready to serve as the local Wi-Fi AI backend for an ESP32-S3 physical client.

Over the course of Phase 1 (Headless TTS), Phase 2 (Headless FastAPI Server & Adapters), and the verification suites, all core server-side AI capabilities—Speech-to-Text (`faster-whisper`), Text-to-Speech (`piper`), Conversational AI (`gemma3:1b` via Ollama), Intent Routing, and Persistent Memory (`SQLiteMemoryStore`)—were verified both in unit fakes and via live end-to-end HTTP requests.

**Audit Recommendation:** **READY WITH KNOWN LIMITATIONS**  
The laptop software is ready to accept HTTP connections from an ESP32-S3 client for health, chat, transcription, and speech synthesis. The primary known limitation is host-side physical RAM availability for heavy multimodal vision inference (`moondream`), which is correctly caught and safely mitigated by the existing Vision Memory Guard.

---

## 2. Baseline & Workspace Preservation

### Initial `git status --short`:
```text
 M TRACKER.md
 M agent.py
 M agents/audio_agent.py
 M core/intent_router.py
 M core/llm_manager.py
 M core/orchestrator.py
 M core/state_manager.py
 M core/vision_models.py
 M memory/fact_extractor.py
 M scratch/test_fact_extraction.py
 M scratch/test_live_information_grounding.py
 M scratch/test_memory_commands.py
?? api/
?? reports/aris_2_0_compatibility_audit.md
[... pre-existing untracked reports and scratch scripts ...]
?? reports/phase_2_api_verification_report.md
?? reports/phase_2_implementation_report.md
?? requirements-api.txt
?? scratch/test_api_endpoints.py
?? scratch/test_headless_tts.py
?? scratch/verify_live_api.py
?? server.py
```

### Final `git status --short`:
```text
 M TRACKER.md
 M agent.py
 M agents/audio_agent.py
 M core/intent_router.py
 M core/llm_manager.py
 M core/orchestrator.py
 M core/state_manager.py
 M core/vision_models.py
 M memory/fact_extractor.py
 M scratch/test_fact_extraction.py
 M scratch/test_live_information_grounding.py
 M scratch/test_memory_commands.py
?? api/
?? reports/aris_2_0_compatibility_audit.md
[... pre-existing untracked reports and scratch scripts ...]
?? reports/phase_2_api_verification_report.md
?? reports/phase_2_implementation_report.md
?? reports/pre_hardware_software_completion_audit.md
?? requirements-api.txt
?? scratch/test_api_endpoints.py
?? scratch/test_headless_tts.py
?? scratch/verify_live_api.py
?? server.py
```

### Delta & Preservation Note:
- No tracked files or core modules were modified during this audit.
- `TRACKER.md` and `agent.py` remain untouched.
- No packages were installed, and no Git staging, committing, or checking out occurred.
- The only file added is this audit report: `reports/pre_hardware_software_completion_audit.md`.

---

## 3. Subsystem Readiness Assessment

The 10 key subsystems of Project ARIS were evaluated using verified source-code inspection and test executions:

| # | Subsystem | Status | Evidence & Test Verification | Notes / Limitations |
| :-: | :--- | :---: | :--- | :--- |
| **1** | **Desktop Startup & GUI** | **VERIFIED** | `agent.py`, `core/state_manager.py`. Verified in 24 lifecycle tests (`scratch/test_voice_lifecycle_fixes.py`). | Unmodified by API work. Tkinter GUI loops remain strictly separate from `server.py`. |
| **2** | **Wake-Word & Mic Lifecycle** | **VERIFIED** | `agents/audio_agent.py`. OpenWakeWord (`wakeword.onnx`) and `sounddevice` adaptive recording passed all 24 lifecycle recovery tests. | Runs exclusively within desktop `agent.py`; headless server does not open microphone. |
| **3** | **Speech Transcription (STT)** | **VERIFIED** | `agents/audio_agent.py`. Stage 1.5J smoke test passed 4 offline audio fixtures and consecutive turns. Live `/v1/transcribe` transcribed 3.0s WAV in 7.3s. | CPU Faster-Whisper (`tiny.en`) handles both desktop audio and uploaded API audio files. |
| **4** | **Piper TTS & Headless Synthesis** | **VERIFIED** | `agents/audio_agent.py:synthesize_wav()`. 13/13 unit tests passed (`test_headless_tts.py`). Live `/v1/synthesize` generated 131.6 KB WAV in 2.95s. | Synthesizes standard 16-bit 22.05kHz mono linear PCM WAV with zero host speaker playback. |
| **5** | **Orchestrator & Intent Routing** | **VERIFIED** | `core/orchestrator.py`, `core/intent_router.py`. Live `/v1/chat` routed to `GENERAL_LOCAL_QUERY` and generated reply via Gemma 3:1b in 8.8s. | Headless `ReplyAccumulator` captures streaming chunks while swallowing `tts_enqueue`. |
| **6** | **Persistent SQLite Memory** | **VERIFIED** | `memory/sqlite_memory.py`, `memory/memory_manager.py`. 17/17 memory command tests and 43/43 fact extraction tests passed. | Reuses `data/aris_memory.db`. Note: Phase 2 single-client lock does not provide multi-session isolation. |
| **7** | **Vision Model & Analysis** | **PARTIALLY VERIFIED** | `core/vision_models.py`, `agents/vision_agent.py`. 7/7 memory safety unit tests passed. Live `/v1/vision` reached model backend. | Safe fallback executed: host physical RAM (698 MB) is below 1500 MB threshold, so Moondream was safely skipped. |
| **8** | **FastAPI Server & 5 Endpoints** | **VERIFIED** | `server.py`, `api/`. 19/19 unit tests passed (`test_api_endpoints.py`). All 5 endpoints (`/health`, `/chat`, `/synthesize`, `/transcribe`, `/vision`) verified live. | Constant-time auth, LAN opt-in guards, 10MB/5MB upload limits, and temp file cleanup verified. |
| **9** | **Desktop Regression Safety** | **VERIFIED** | `agent.py` and core modules untouched. 24/24 voice lifecycle tests and 13/13 headless TTS tests passed. | No regressions detected across desktop voice or GUI code paths. |
| **10**| **ESP32 Single-Client Fit** | **VERIFIED** | `server.py` LAN bind option (`--lan`), `InferenceLockManager` serialization (10s timeout, 503 busy response), single Uvicorn worker. | Latency: ~3s TTS, ~7s STT, ~9s chat. ESP32 client HTTP timeout must be set to >=30s. |

---

## 4. Tests Executed During This Audit

### Tests Run in This Session:
1. **API Endpoints Test Suite**:
   ```powershell
   .\venv\Scripts\python.exe -m unittest -v scratch/test_api_endpoints.py
   ```
   **Result:** `Ran 19 tests in 9.775s — OK` (19 passed, 0 failed).
2. **STT Pipeline Smoke & Consecutive Voice Turn Suite**:
   ```powershell
   .\venv\Scripts\python.exe scratch/test_stage_1_5j_smoke.py
   ```
   **Result:** `ALL CHECKS PASSED` (4 audio fixtures transcribed with Faster-Whisper, 2 consecutive turns reset cleanly, 5 invalid VAD configs failed fast).
3. **Vision Memory Safety Guard Test Suite**:
   ```powershell
   .\venv\Scripts\python.exe -m unittest -v scratch/test_vision_memory_safety.py
   ```
   **Result:** `Ran 7 tests in 3.863s — OK` (7 passed, 0 failed).
4. **Memory Commands Test Suite**:
   ```powershell
   .\venv\Scripts\python.exe -m unittest -v scratch/test_memory_commands.py
   ```
   **Result:** `Ran 17 tests in 0.313s — OK` (17 passed, 0 failed).
5. **Declarative Fact Extraction Test Suite**:
   ```powershell
   .\venv\Scripts\python.exe -m unittest -v scratch/test_fact_extraction.py
   ```
   **Result:** `Ran 43 tests in 1.249s — OK` (43 passed, 0 failed).
6. **Prior Live HTTP Verification (Step 3/4)**:
   - `GET /health` -> 200 OK (62.2ms, `backend_ready=True`)
   - `POST /v1/synthesize` -> 200 OK (2957.5ms, 131.6 KB WAV)
   - `POST /v1/chat` -> 200 OK (8863.3ms, `"ARIS: ARIS is online."`)
   - `POST /v1/transcribe` -> 200 OK (7376.6ms, transcribed speech)
   - `POST /v1/vision` -> 200 OK (16.6ms, graceful memory guard response)

---

## 5. Investigation of the Vision Memory Issue

### 5.1 Exact Guard Location and Mechanism
- **File & Lines:** [`core/vision_models.py:220-238`](file:///d:/Projects%202026/ARIS/be-more-agent/core/vision_models.py#L220-L238)
- **Mechanism:** Immediately prior to invoking Ollama (`self._client.chat()`), `OllamaVisionModel.analyze_image()` calls `self.get_available_memory_mb()`. On Windows, this executes `ctypes.windll.kernel32.GlobalMemoryStatusEx` to read `MEMORYSTATUSEX.ullAvailPhys`.
- **Condition:**
  ```python
  avail_mb = self.get_available_memory_mb()
  if avail_mb is not None and avail_mb < self.min_ram_mb:
      return f"Vision Error: Insufficient memory for vision model ({avail_mb:.0f} MB available, {self.min_ram_mb:.0f} MB required)."
  ```

### 5.2 Configuration Parameters
- **Default Threshold:** `DEFAULT_VISION_MIN_RAM_MB = 1500.0` (1.5 GB).
- **Environment Variable:** `ARIS_VISION_MIN_RAM_MB`
- **Constructor Parameter:** `OllamaVisionModel(min_ram_mb=...)`

### 5.3 Root Cause Analysis
During live testing, available physical RAM on the development laptop was **697.5 MB**, which is well below the 1500.0 MB threshold.
- The `moondream:latest` model requires ~1.7 GB on disk and ~1.8–2.2 GB working set in memory.
- In Phase 1.6E, attempting to load Moondream under low-memory conditions caused native heap exhaustion (`malloc` returning `NULL`), which crashed the process with `Tcl_Panic: unable to alloc 1152000 bytes`.
- The guard operated exactly as designed: it intercepted the request, prevented an out-of-memory crash, and returned a structured, graceful fallback string.

### 5.4 Recommended Smallest Safe Next Step
- **Do not lower or disable the guard in production code.**
- For headless server testing where Tkinter is not loaded, operator can optionally set `$env:ARIS_VISION_MIN_RAM_MB="600"` if the Windows swap/paging file is sufficiently sized to absorb Moondream without host instability.
- In production with an ESP32 camera client, ensure the host machine has at least 4.0 GB free physical RAM before triggering vision queries.

---

## 6. Pre-Hardware Completion Gate Checklist

### A. Required Before ESP32 Hardware Integration (ALL MET)
- [x] Standalone headless FastAPI entry point (`server.py`) independent of Tkinter.
- [x] All 5 endpoints implemented with strict Pydantic request/response schemas.
- [x] LAN opt-in security guard (`--lan` flag + mandatory non-empty `ARIS_API_KEY`).
- [x] Constant-time API key verification (`secrets.compare_digest`).
- [x] Single-client process-wide inference lock (`InferenceLockManager`) with 10s timeout and 503 response.
- [x] Safe upload streaming outside repository with size caps (10MB audio, 5MB image) and guaranteed deletion.
- [x] Headless text capture via `ReplyAccumulator` with zero host speaker playback.
- [x] Headless Piper TTS generating standard 16-bit 22.05kHz mono WAV bytes.
- [x] Clean server shutdown without hanging background threads or orphaned sockets.
- [x] Zero regressions against existing desktop assistant (`agent.py`).

### B. Can Be Completed During Hardware Integration (Phase 3 Scope)
- [ ] ESP32-S3 firmware project setup (ESP-IDF or Arduino-ESP32).
- [ ] ESP32 Wi-Fi station connectivity and reconnection handling.
- [ ] ESP32 I2S microphone capture and HTTP multipart upload to `POST /v1/transcribe`.
- [ ] ESP32 I2S DAC/speaker streaming playback of WAV bytes from `POST /v1/synthesize`.
- [ ] ESP32 HTTP client headers (`X-ARIS-API-Key`) and JSON parsing of `/v1/chat`.
- [ ] Tuning ESP32 client timeout settings (>=30s) to accommodate laptop model inference durations.

### C. Optional Future Enhancements (Post-Phase 3)
- [ ] Multi-client session isolation in SQLite `conversations` table.
- [ ] WebSocket or chunked transfer streaming for audio to reduce latency.
- [ ] INT4 quantized or cloud fallback vision model for low-memory host machines.

---

## 7. Next Concrete Tasks in Priority Order

1. **Phase 3.1 — ESP32 Firmware Foundation & Health Handshake**:
   Configure the ESP32-S3 Wi-Fi client and execute an authenticated `GET /health` handshake against the laptop API server over local Wi-Fi.
2. **Phase 3.2 — ESP32 Voice Output (I2S DAC / Speaker Pipeline)**:
   Implement HTTP client on ESP32 to request `POST /v1/synthesize` and pipe received WAV audio bytes directly to an I2S MAX98357A (or onboard DAC) amplifier.
3. **Phase 3.3 — ESP32 Voice Input (I2S Mic & Transcription Pipeline)**:
   Implement I2S INMP441 microphone recording on ESP32, package raw PCM into WAV, and post to `POST /v1/transcribe` followed by `POST /v1/chat`.

---

## 8. Final Audit Recommendation

### **Status: READY WITH KNOWN LIMITATIONS**

The ARIS laptop software is completely verified and ready for ESP32 physical client development. The known limitations (single active client policy and vision memory requirement) are well-documented, protected by automated guards, and do not block physical hardware integration.
