# ARIS 2.0 — Phase 2 Implementation Report: Headless FastAPI Server

**Status:** Implementation Complete & Verified  
**Date:** October 2026  
**Scope:** Phase 2 Headless AI Server for Physical Client (ESP32-S3) Integration  

---

## 1. Executive Summary

Phase 2 implementation exposes ARIS's existing AI capabilities through a headless, standalone FastAPI server (`server.py`) with zero impact on the existing desktop application (`agent.py`).

### Key Deliverables Completed:
1. **Approved Modular File Structure**:
   - `requirements-api.txt`: API-only dependency declaration (`fastapi`, `uvicorn[standard]`, `python-multipart`).
   - `api/schemas.py`: Pydantic v2 schemas for all five endpoints (`/health`, `/v1/chat`, `/v1/transcribe`, `/v1/synthesize`, `/v1/vision`) with length limits, format constraints, and unified error objects.
   - `api/adapters.py`: Headless `ReplyAccumulator` callback adapter, process-wide `InferenceLockManager`, streaming size-capped temporary-file helper (`safe_upload_file`), and magic-byte format validators.
   - `api/routes.py`: Endpoint handlers implementing dependency injection and delegating to existing headless interfaces.
   - `server.py`: Standalone FastAPI application entry point, constant-time `X-ARIS-API-Key` authentication, startup LAN-binding safety guards, single Uvicorn worker enforcement, and sanitized privacy logging.
   - `scratch/test_api_endpoints.py`: 18 isolated fake-based tests covering all endpoints, authentication, LAN safeguards, upload caps, format validation, temp-file cleanup, inference locking, and zero-audio guarantees.
2. **Acceptance Criteria Verification**:
   - `test_api_endpoints.py`: 18/18 passed in 1.084s.
   - `test_headless_tts.py`: 13/13 passed in 23.621s (Phase 1 regression suite).
   - `test_voice_lifecycle_fixes.py`: 24/24 passed in 1.076s (Core voice regression suite).
   - Desktop and Phase 1 code remain 100% untouched. `TRACKER.md` preserved without modification.

---

## 2. Workspace Preservation and Git Status

### Initial Git Status (at Phase 2 authorization):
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
?? reports/aris_2_0_compatibility_audit.md
[... pre-existing untracked reports and scratch scripts ...]
?? scratch/test_headless_tts.py
```

### Final Git Status:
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
?? reports/phase_2_implementation_report.md
[... pre-existing untracked reports and scratch scripts ...]
?? requirements-api.txt
?? scratch/test_api_endpoints.py
?? scratch/test_headless_tts.py
?? server.py
```

### Explanation of Delta:
- **`requirements-api.txt`**: Added to declare FastAPI, Uvicorn, and python-multipart dependencies.
- **`api/`**: Added directory containing `schemas.py`, `adapters.py`, and `routes.py`.
- **`server.py`**: Added standalone server entry point.
- **`scratch/test_api_endpoints.py`**: Added fake-based API test suite.
- **`reports/phase_2_implementation_report.md`**: Phase 2 implementation summary report.
- **Pre-existing tracked and untracked files**: Zero modifications. `TRACKER.md` and `agent.py` remain untouched.
- *Note*: Git status output tracks modifications to tracked and untracked files, not ignored files.

---

## 3. Implemented Endpoint Contracts

| Endpoint | Method | Request Payload | Response Payload | Error Codes | Safe Limits |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `/health` | `GET` | None | `HealthResponse` (status, app, version, backend_ready, single_client_active, notes) | 500 | Public probe, non-invasive TCP check without model loading |
| `/v1/chat` | `POST` | `ChatRequest` (`message: str [1-2000 chars]`, `session_id: Optional[str]`) | `ChatResponse` (`reply: str`, `session_id: Optional[str]`, `duration_ms: float`) | 400, 401, 422, 503 | Serialized under `InferenceLock`. Output captured via `ReplyAccumulator`. Zero sound playback. |
| `/v1/transcribe` | `POST` | `file: UploadFile` (WAV / MP3 multipart) | `TranscribeResponse` (`text: str`, `duration_ms: float`) | 400, 401, 413, 415, 503 | 10MB upload cap. Magic-byte verification (`RIFF....WAVE`, `ID3`/sync). Temp file cleaned up in `finally`. |
| `/v1/synthesize` | `POST` | `SynthesizeRequest` (`text: str [1-1000 chars]`, `voice_model: Optional[str]`) | Binary `audio/wav` | 400, 401, 422, 500, 503 | Headless Piper synthesis (16-bit, 22.05kHz, mono). Zero sounddevice playback. |
| `/v1/vision` | `POST` | `file: UploadFile` (PNG/JPEG/WebP multipart), `prompt: str` (form) | `VisionResponse` (`description: str`, `duration_ms: float`) | 400, 401, 413, 415, 503 | 5MB upload cap. Magic-byte verification. Temp file cleaned up in `finally`. |

---

## 4. Single-Client Policy & InferenceLock

### Architecture:
- Phase 2 explicitly supports **one active API client at a time**.
- `InferenceLockManager` provides process-wide serialization using `asyncio.Lock` with bounded 10.0-second timeout.
- Competing requests that encounter a held lock for >10s are rejected with HTTP 503 `{"error": {"code": "server_busy", "message": "Server is busy processing another request..."}}`.
- Large uploads are streamed and validated to disk outside the repo **before** acquiring the lock.
- `try/finally` blocks guarantee lock release on normal completion, exceptions, and timeouts.

### What the Lock Does NOT Solve:
1. **Multi-client SQLite memory isolation**: ARIS's `conversations` table lacks a `session_id` column; conversation turns remain global.
2. **Shared StateManager isolation**: Internal state flags (`is_speaking`, `is_listening`) are process-wide.
3. **Desktop process concurrency**: If `agent.py` and `server.py` are run concurrently, SQLite database file locks or Ollama VRAM contention could still occur.

---

## 5. Authentication, Networking, and Privacy

1. **Default Loopback Binding**: `server.py` binds to `127.0.0.1:8000` by default.
2. **Explicit LAN Opt-In**:
   - Binding to `0.0.0.0` or any non-loopback interface requires the `--lan` CLI flag (or `ARIS_ALLOW_LAN=true`).
   - If `--lan` is specified without a non-empty `ARIS_API_KEY` environment variable, the server **refuses to start** and exits with code 1.
3. **Constant-Time Key Comparison**:
   - Compares incoming `X-ARIS-API-Key` headers using `secrets.compare_digest(provided, expected)`.
   - Returns 401 `{"error": {"code": "unauthorized", "message": "Invalid or missing API key."}}`.
4. **Privacy Logging**:
   - Middleware logs only: `[<req_id>] <METHOD> <path> status=<status> duration=<ms>ms`.
   - Never logs prompts, generated replies, user transcripts, audio bytes, image buffers, or API keys.

---

## 6. Automated Test Results

### 1. API Test Suite (`scratch/test_api_endpoints.py`):
```text
Command: .\venv\Scripts\python.exe -m unittest -v scratch/test_api_endpoints.py
Ran 18 tests in 1.084s
Result: OK (18 passed, 0 failed, 0 errors)
```
- Health endpoint liveness & readiness (no model loading)
- Chat endpoint success & headless callback capture
- Chat validation (empty, whitespace, length cap)
- Transcribe endpoint valid WAV transcription
- Transcribe rejection of corrupted & empty audio
- Synthesize endpoint valid WAV output
- Synthesize validation (empty & oversized text)
- Vision endpoint valid PNG description
- Vision rejection of corrupted image
- Authentication enforcement (valid, invalid, missing)
- LAN binding safety validation (refuses 0.0.0.0 without --lan or without key)
- Upload limit streaming rejection (413 Payload Too Large)
- Temp-file cleanup on success and exception
- Single-client lock timeout (503 Server Busy) & post-error release
- ReplyAccumulator zero speaker playback verification
- Sanitized error JSON structure without traceback/path leakage

### 2. Headless TTS Regression Suite (`scratch/test_headless_tts.py`):
```text
Command: .\venv\Scripts\python.exe -m unittest -v scratch/test_headless_tts.py
Ran 13 tests in 23.621s
Result: OK (13 passed, 0 failed, 0 errors)
```

### 3. Voice Lifecycle Regression Suite (`scratch/test_voice_lifecycle_fixes.py`):
```text
Command: .\venv\Scripts\python.exe -m unittest scratch/test_voice_lifecycle_fixes.py
Ran 24 tests in 1.076s
Result: OK (24 passed, 0 failed, 0 errors)
```

---

## 7. Manual Verification Checklist (For Future Hardware Testing)

When physical ESP32-S3 hardware is ready or live tests are performed:
1. **Headless Startup Verification**:
   ```powershell
   .\venv\Scripts\python.exe server.py --host 127.0.0.1 --port 8000
   ```
   Verify no Tkinter window opens and no audio greeting plays from laptop speakers.
2. **Local Curl Sanity Checks**:
   ```bash
   curl http://127.0.0.1:8000/health
   curl -X POST http://127.0.0.1:8000/v1/chat -H "Content-Type: application/json" -d "{\"message\": \"Hello ARIS\"}"
   ```
3. **LAN Access with Security**:
   ```powershell
   $env:ARIS_API_KEY="my-secret-key-123"
   .\venv\Scripts\python.exe server.py --host 0.0.0.0 --port 8000 --lan
   ```
   Verify ESP32-S3 or mobile device can reach `http://<laptop_ip>:8000/v1/chat` with header `X-ARIS-API-Key: my-secret-key-123`, while unauthorized requests are rejected with 401.
4. **Desktop Regression Check**:
   ```powershell
   .\venv\Scripts\python.exe agent.py
   ```
   Verify the full Tkinter GUI, microphone recording, and speaker speech synthesis work exactly as before.

---

## 8. Rollback Plan

If Phase 2 needs to be reverted at any time, delete only the newly created Phase 2 files:
- `server.py`
- `api/schemas.py`
- `api/adapters.py`
- `api/routes.py`
- `requirements-api.txt`
- `scratch/test_api_endpoints.py`

Do not touch `TRACKER.md`, `agent.py`, or any pre-existing core/scratch files.
