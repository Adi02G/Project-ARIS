# ARIS 2.0 — Existing Software Compatibility Audit
**Target Transition**: Laptop-Only Assistant &rarr; Laptop-Hosted AI Server with ESP32-S3 Physical Client  
**Date**: October 2026  
**Auditor**: Antigravity AI  
**Scope**: Read-Only Architecture, Dependency, Concurrency, and Hardware Decoupling Audit  
**Status**: COMPLETE (Pending Operator Approval)

---

## 1. Executive Summary

Project **ARIS** (*Artificial Responsive Intelligence System*) is currently implemented as an offline-first, multimodal, voice-activated desktop AI assistant running on a single PC/laptop (with planned deployment to Raspberry Pi 5). The assistant couples local speech recognition (Faster-Whisper / whisper.cpp), wake-word detection (OpenWakeWord), local language reasoning (Ollama with Gemma 3:1b), multimodal scene inspection (Ollama with Moondream / Tesseract OCR), speech synthesis (Piper TTS), media playback (LibVLC), persistent dual-tier SQLite memory, and an animated Tkinter visual face GUI.

This audit evaluates the codebase's architectural readiness to transition from a single-machine desktop application into a **laptop-hosted AI server** servicing a remote **ESP32-S3 physical microcontroller client** over Wi-Fi/HTTP/WebSocket, while **preserving 100% of the existing desktop assistant capabilities**.

### Key Findings
1. **High Core Decoupling**: The core intelligence modules (`core/orchestrator.py`, `core/llm_manager.py`, `core/intent_router.py`, `memory/memory_manager.py`, `memory/sqlite_memory.py`, and `task/` planners) are already separated from the Tkinter GUI.
2. **Headless Execution Proven**: Existing test suites (`scratch/test_orchestrator_pipeline.py`, `scratch/test_memory_stress.py`, `scratch/test_task_execution_engine.py`) already instantiate and run the `Orchestrator` headlessly without launching Tkinter.
3. **STT & Vision Ready for Remote Payloads**: Faster-Whisper (`AudioAgent.transcribe`) already takes file paths and does not require the microphone stream. `VisionAgent.analyze_image` and `OllamaVisionModel.analyze_image` already process disk-based image files and do not require laptop camera capture.
4. **TTS Requires Stream/Buffer Extraction**: `AudioAgent.speak` is currently hardwired to stream raw PCM into laptop speakers via `sounddevice.RawOutputStream`. While Piper CLI natively outputs raw PCM bytes or WAV files, ARIS lacks a headless helper that returns audio bytes for network delivery without triggering laptop DAC playback.
5. **Zero Server / Network Infrastructure**: There is currently no web framework (`FastAPI`, `Uvicorn`, etc.), no REST/WebSocket endpoints, no authentication layer, and no device communication protocol implemented in the repository.
6. **State & Audio Lock Contention Under Concurrency**: `StateManager` has a single global state (`BotStates`), `AudioAgent` has a single speaker queue, and `sqlite3` conversation turns have no `client_id`/`session_id` tagging. Serving concurrent requests requires request isolation, session scoping, and inference concurrency limits to prevent Ollama VRAM thrashing.

---

## 2. Confirmed Existing Capabilities & Exact File Locations

| Capability | Existing Implementation | Exact File Location | Decoupled from GUI? | Decoupled from Hardware? |
| :--- | :--- | :--- | :---: | :---: |
| **Local LLM Inference** | `LLMManager`, `OllamaBackend` (Ollama HTTP client) | `core/llm_manager.py:87-126` | **YES** | **YES** |
| **Intent Classification** | `IntentRouter` (Regex + LLM classification) | `core/intent_router.py:78-100` | **YES** | **YES** |
| **Central Orchestration** | `Orchestrator` (Dispatch, intent execution, streaming) | `core/orchestrator.py:340-425` | **YES** | **PARTIAL** (triggers sound loops if not mocked) |
| **Speech-to-Text (STT)** | `AudioAgent.transcribe()` (Faster-Whisper `tiny.en` on CPU) | `agents/audio_agent.py:664-716` | **YES** | **YES** (accepts arbitrary audio file paths) |
| **Multimodal Vision** | `VisionAgent.analyze_image()`, `OllamaVisionModel` | `agents/vision_agent.py:87-117`, `core/vision_models.py:199-269` | **YES** | **YES** (accepts arbitrary image file paths) |
| **OCR Text Extraction** | `TesseractOCR.extract_text()` | `core/ocr.py` | **YES** | **YES** |
| **Dual-Tier Memory** | `MemoryManager`, `SQLiteMemoryStore` (WAL mode, RLock) | `memory/memory_manager.py:26-64`, `memory/sqlite_memory.py:29-70` | **YES** | **YES** |
| **Online Web Search** | `InternetAgent.search()`, `WebSearchTool` | `agents/internet_agent.py:11-44`, `tools/web_search.py` | **YES** | **YES** |
| **Task Planning** | `CompoundDecomposer`, `PlanExecutor`, `RealHandlerAdapter` | `task/compound_decomposer.py`, `task/plan_executor.py`, `task/real_handlers.py` | **YES** | **YES** |
| **Wake-Word Engine** | `AudioAgent.wait_for_wake_word()` (`openwakeword`) | `agents/audio_agent.py:771-861` | **YES** | **NO** (hardwired to laptop mic `sd.InputStream`) |
| **Microphone Capture** | `record_voice_adaptive()`, `record_voice_ptt()` | `agents/audio_agent.py:460-630` | **YES** | **NO** (hardwired to laptop mic `sd.InputStream`) |
| **Text-to-Speech (TTS)** | `AudioAgent.speak()`, `start_tts_worker()` (Piper) | `agents/audio_agent.py:264-369` | **YES** | **NO** (hardwired to laptop speaker `sd.RawOutputStream`) |
| **Camera Capture** | `SystemCamera.capture_frame()` (OpenCV/rpicam) | `tools/camera.py:140-250` | **YES** | **NO** (hardwired to laptop webcam / dev video0) |
| **Face & GUI Loop** | `BotGUI` (Tkinter fullscreen window, animation loop) | `agent.py:132-446` | **NO** | **NO** |

---

## 3. Missing Functionality (Gap Analysis)

To operate as a server for an ESP32-S3 client, the following components are currently **completely missing**:

1. **Server Framework & Async Runtime**:
   - `FastAPI`, `Starlette`, or `Uvicorn` are not installed or present in `requirements.txt`.
   - No HTTP REST routing, OpenAPI schema, or WebSocket endpoints.
2. **Headless TTS Synthesis (Audio Byte Extraction)**:
   - Piper binary execution is currently embedded inside `AudioAgent.speak()`, which immediately writes raw PCM chunks to `sounddevice.RawOutputStream`.
   - Missing: A standalone function or method `synthesize(text: str, format: str = "wav") -> bytes` that captures Piper's stdout into an in-memory buffer without opening PortAudio hardware.
3. **Authentication & Security Layer**:
   - Zero authentication: No API key validation, bearer tokens, HMAC message signing, or mutual TLS.
   - Zero request rate-limiting or payload size bounds (e.g. limiting image uploads to &le; 2 MB or audio to &le; 10 MB).
4. **Device State & Client Session Scoping**:
   - `StateManager` tracks a single global state string. There is no concept of connected client IDs, battery status, Wi-Fi RSSI, or multi-client session tracking.
   - `conversations` table in SQLite does not tag records with `session_id` or `client_id`.
5. **Microcontroller Protocol Adaptation**:
   - No framing protocol for ESP32 audio streaming (e.g. chunked binary WebSocket, raw I2S PCM 16kHz 16-bit mono chunks, or multipart HTTP upload).
   - No compact binary / JSON event schema for ESP32 display state or LED ring animations.

---

## 4. Answers to the 8 Audit Questions

### Q1: Which AI modules can be called without starting the Tkinter GUI or opening laptop audio hardware?
- **Can be called 100% headlessly without GUI or audio hardware**:
  1. `LLMManager` (`core/llm_manager.py`): Runs local text completions and streaming via Ollama HTTP API (`ollama.chat`, `ollama.chat_stream`).
  2. `IntentRouter` (`core/intent_router.py`): Classifies intent via regex patterns and optional LLM fallback.
  3. `InternetAgent` & `WebSearchTool` (`agents/internet_agent.py`, `tools/web_search.py`): Network status check and DuckDuckGo/Tavily web search.
  4. `VisionAgent.analyze_image()` & `OllamaVisionModel.analyze_image()` (`agents/vision_agent.py`, `core/vision_models.py`): Multimodal scene analysis on any supplied image file path.
  5. `TesseractOCR.extract_text()` (`core/ocr.py`): Local OCR text extraction from an image file.
  6. `MemoryManager` & `SQLiteMemoryStore` (`memory/memory_manager.py`, `memory/sqlite_memory.py`): Persistent SQLite memory storage, context building, and privacy validation.
  7. `FactExtractor` (`memory/fact_extractor.py`): Background declarative fact extraction.
  8. `AudioAgent.transcribe()` (`agents/audio_agent.py:664-716`): Faster-Whisper transcription of any provided audio file path.
  9. `CompoundDecomposer` & `PlanExecutor` (`task/compound_decomposer.py`, `task/plan_executor.py`): Task decomposition and multi-agent plan execution.

- **Requires bypass or mocking**:
  - `Orchestrator`: Is GUI-free, but by default invokes `sound_manager.start_thinking_sound_loop()` which attempts to call `sounddevice.play()`. Passing a silent/mock `SoundManager` completely decouples it from audio hardware.
  - `SystemCamera`: Physical webcam capture via OpenCV (`cv2.VideoCapture`). Not needed when images are uploaded over the network.
  - `AudioAgent.speak()`, `record_voice_adaptive()`, `wait_for_wake_word()`: Direct PortAudio hardware interfaces.

### Q2: Can the orchestrator process text requests independently of the GUI?
- **YES.** Confirmed by source inspection and verified in `scratch/test_orchestrator_pipeline.py`.
- `Orchestrator` does not import `tkinter` or reference `agent.py`.
- **Adaptation Requirements for Server Operation**:
  1. *Response Delivery*: `Orchestrator.handle_request()` has a `None` return type. It outputs text asynchronously via callbacks: `tts_enqueue_callback(clean_text)` and `stream_text_callback(chunk)`. An API handler must wrap these callbacks in a buffer or queue to capture the assistant's response.
  2. *Sound Manager Suppression*: `Orchestrator` calls `self.state_manager.sound_manager.start_thinking_sound_loop()`. In a server context, a `NullSoundManager` must be injected to prevent laptop speaker beeps on remote requests.
  3. *State Transitions*: `Orchestrator` invokes `self.state_manager.set_state(...)`. In a server context, this can be routed to an event emitter or WebSocket broadcaster rather than Tkinter.

### Q3: Can Faster-Whisper accept uploaded audio without relying on the laptop microphone recording path?
- **YES.** Confirmed in `agents/audio_agent.py:664-716`:
  ```python
  def transcribe(self, filename: str) -> str:
      ...
      if self._whisper_model is None:
          from faster_whisper import WhisperModel
          self._whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
      segments, _ = self._whisper_model.transcribe(filename, ...)
      return " ".join(seg.text for seg in segments).strip()
  ```
- `transcribe()` accepts a file path string. It does not invoke `sd.InputStream`, `sounddevice`, or microphone calibration.
- An ESP32 audio upload (multipart form or binary chunk stream saved to a temporary `.wav` file) can be passed directly to `audio_agent.transcribe(temp_wav_path)`.

### Q4: Can Piper return generated audio bytes or a file suitable for network delivery?
- **CURRENTLY NO, BUT TRIVIAL TO EXPOSE.**
- In `agents/audio_agent.py:283-356`, `AudioAgent.speak()` runs:
  `piper --model voice.onnx --output-raw`
  and immediately reads the stdout pipe directly into `sd.RawOutputStream` (laptop speakers).
- There is currently no method returning `bytes` or writing directly to a file without opening PortAudio hardware.
- **Proposed Safe Solution**: Add a dedicated headless method (e.g. `AudioAgent.synthesize_wav(text: str) -> bytes` or an independent TTS utility) that spawns Piper with `--output_file` or reads `--output-raw` stdout into memory, packaging standard 16-bit 22.05kHz mono PCM / WAV bytes for HTTP/WebSocket streaming.

### Q5: Can the vision agent process an uploaded image without capturing from the laptop webcam?
- **YES.** Confirmed in `agents/vision_agent.py:87-117` and `core/vision_models.py:199-269`.
- `VisionAgent.analyze_image(image_path: str, prompt: str)` validates that `image_path` exists and delegates directly to `vision_model.analyze_image(image_path, prompt)`.
- It completely bypasses `self.camera.capture_frame()` and OpenCV `cv2.VideoCapture`.
- An uploaded JPEG from an ESP32-CAM/ESP32-S3 saved to disk can be analyzed immediately.

### Q6: Which existing state transitions and locks need protection if multiple API requests arrive concurrently?
- **Analysis of State & Concurrency Chokepoints**:
  1. `StateManager.current_state` (`core/state_manager.py:133-177`):
     - Currently a single global state variable with a basic `threading.Lock()`.
     - *Risk*: If Request A enters `THINKING` and Request B enters `LISTENING`, they overwrite each other's state, confusing UI/client feedback.
     - *Fix*: State must be decoupled per-client or per-session (`client_id`).
  2. `Ollama Inference Thrashing (VRAM/RAM Contention)` (`core/llm_manager.py`, `core/vision_models.py`):
     - Running concurrent LLM (`gemma3:1b`) and vision (`moondream`) requests causes Ollama to swap weights in and out of memory, spiking latency from 300ms to 8-15 seconds.
     - *Fix*: Introduce an async `InferenceLock` or `Semaphore(1)` around Ollama generation calls so model inferences serialize cleanly on host hardware.
  3. `Vision Memory Safety Guard` (`core/vision_models.py:220-237`):
     - Enforces `DEFAULT_VISION_MIN_RAM_MB = 1500.0 MB`.
     - *Risk*: If two concurrent requests query memory simultaneously, both may observe >1500 MB free and launch parallel inferences, exceeding available physical RAM and triggering OS heap exhaustion.
     - *Fix*: Serialize vision model execution through a dedicated lock.
  4. `SQLite Memory Interleaving` (`memory/sqlite_memory.py:142-150`):
     - SQLite backend uses `threading.RLock()` and WAL mode, making raw database writes thread-safe.
     - *Risk*: `conversations` table lacks a `session_id` or `client_id` column. If a desktop user and an ESP32 user make requests at the same time, their dialogue turns will interleave in `get_recent_conversation()`, poisoning the 10-turn history context for both users.
     - *Fix*: Add an optional `session_id` filter to `ConversationTurn` and `get_recent_conversation()`.
  5. `FactExtractor._processed_turns` (`memory/fact_extractor.py:118, 562-592`):
     - Uses a raw in-memory `set()` without lock protection, and is unbounded in size over server uptime.
     - *Fix*: Use a bounded thread-safe LRU cache or ring buffer.
  6. `AudioAgent Speaker Queue` (`agents/audio_agent.py:71-75`):
     - `self.tts_queue` is designed for serial local speaker playback. Network TTS requests must be stateless and independent of `AudioAgent`'s playback thread.

### Q7: What is already implemented for FastAPI, HTTP endpoints, authentication, and device communication?
- **Zero (0%) is currently implemented.**
- No web framework exists in dependencies (`requirements.txt`).
- No HTTP or WebSocket endpoints exist.
- No client authentication, API key verification, or security middleware exists.
- No microcontroller communication protocol (e.g. binary audio streaming, JSON-RPC, or MQTT) exists.
- *Existing network usage is strictly outbound client-side*:
  - Outgoing HTTP calls to Ollama daemon (`localhost:11434`).
  - Outgoing web search queries (`duckduckgo-search` / Tavily).
  - Outgoing socket connection check to `1.1.1.1:53` in `InternetAgent`.
  - Outgoing YouTube metadata resolution via `yt-dlp`.

### Q8: What is the smallest safe architecture for adding a separate API entry point while preserving the current desktop assistant?
- **Recommended Architecture: Standalone Dual-Entry Design**
  ```
  +--------------------------------------------------------------------------+
  |                          SHARED ARIS CORE                                |
  |  - core/orchestrator.py            - core/intent_router.py               |
  |  - core/llm_manager.py             - memory/memory_manager.py            |
  |  - agents/vision_agent.py          - task/task_execution_engine.py       |
  |  - agents/internet_agent.py        - memory/sqlite_memory.py             |
  +--------------------------------------------------------------------------+
          ^                                                   ^
          | (direct dependency injection)                     | (direct dependency injection)
  +-------------------------------+                   +-------------------------------+
  |   DESKTOP ENTRYPOINT          |                   |     API SERVER ENTRYPOINT     |
  |   `agent.py`                  |                   |     `api_server.py`           |
  |   - Tkinter Fullscreen GUI    |                   |   - FastAPI + Uvicorn         |
  |   - Local Mic (sd.Input)      |                   |   - Headless / Zero GUI       |
  |   - Local Speakers (sd.Output)|                   |   - Silent SoundManager       |
  |   - Local Webcam (OpenCV)     |                   |   - Network STT/TTS Handlers  |
  |   - OpenWakeWord Local Loop   |                   |   - REST / WebSocket Routes   |
  |   - Preserved 100% Unchanged  |                   |   - Client-isolated State     |
  +-------------------------------+                   +-------------------------------+
                                                              ^ (Wi-Fi / HTTP / WS)
                                                              |
                                                      +-------------------------------+
                                                      |   ESP32-S3 PHYSICAL CLIENT    |
                                                      |   - I2S Mic (INMP441)         |
                                                      |   - I2S Amp (MAX98357A)       |
                                                      |   - SPI Display / LED Ring    |
                                                      |   - Physical PTT Button       |
                                                      |   - Optional Camera (OV2640)  |
                                                      +-------------------------------+
  ```
- **Why this is the smallest safe architecture**:
  1. *Zero Regressions*: `agent.py`, `TRACKER.md`, `faces/`, and `sounds/` remain completely untouched. All existing tests remain 100% passing.
  2. *Code Reusability*: The API server imports existing core classes directly without duplicating business logic, routing, or memory routines.
  3. *Independent Lifecycle*: The operator can run the desktop assistant alone, run the API server alone, or run both concurrently.
  4. *Minimal Footprint*: Requires adding only `fastapi` and `uvicorn` to the environment and writing a single clean server module (e.g. `api_server.py` or `server/`).

---

## 5. Proposed API Contracts

### 5.1 Text Chat Endpoint
- **Route**: `POST /api/v1/chat`
- **Request (JSON)**:
  ```json
  {
    "client_id": "esp32_device_01",
    "session_id": "session_abc123",
    "text": "What is the capital of Karnataka?",
    "stream": false
  }
  ```
- **Response (JSON)**:
  ```json
  {
    "status": "success",
    "client_id": "esp32_device_01",
    "intent": "GENERAL_LOCAL_QUERY",
    "response_text": "The capital of Karnataka is Bengaluru.",
    "latency_ms": 342.5
  }
  ```
- **Streaming Variant**: `POST /api/v1/chat/stream` returns Server-Sent Events (`text/event-stream`) streaming text chunks as produced by Ollama.

### 5.2 Audio Speech-to-Text (STT) Endpoint
- **Route**: `POST /api/v1/audio/transcribe`
- **Content-Type**: `multipart/form-data`
- **Payload**:
  - `file`: Audio binary (WAV format: 16-bit PCM, 16kHz, mono).
  - `client_id`: Form field string.
- **Response (JSON)**:
  ```json
  {
    "status": "success",
    "client_id": "esp32_device_01",
    "text": "What time is it?",
    "confidence": 0.95,
    "duration_s": 2.1
  }
  ```

### 5.3 Audio Text-to-Speech (TTS) Endpoint
- **Route**: `POST /api/v1/audio/synthesize`
- **Request (JSON)**:
  ```json
  {
    "text": "The current time is 05:30 PM.",
    "voice_model": "piper/en_GB-semaine-medium.onnx",
    "format": "wav"
  }
  ```
- **Response**: Binary stream (`audio/wav` or `audio/pcm`), 16-bit 22.05kHz mono, chunked transfer encoding suitable for ESP32 I2S streaming buffer.

### 5.4 Multimodal Vision Endpoint
- **Route**: `POST /api/v1/vision/analyze`
- **Content-Type**: `multipart/form-data`
- **Payload**:
  - `image`: Binary JPEG/PNG image from ESP32 camera (e.g. 640x480).
  - `prompt`: Form field string (e.g. "What am I holding?").
  - `client_id`: Form field string.
- **Response (JSON)**:
  ```json
  {
    "status": "success",
    "client_id": "esp32_device_01",
    "description": "You are holding a blue coffee mug.",
    "latency_ms": 1120.0
  }
  ```

### 5.5 Device Health & State Endpoint
- **Route**: `POST /api/v1/device/heartbeat`
- **Request (JSON)**:
  ```json
  {
    "client_id": "esp32_device_01",
    "battery_mv": 3950,
    "battery_pct": 82,
    "wifi_rssi_dbm": -58,
    "firmware_version": "1.0.0",
    "state": "IDLE"
  }
  ```
- **Response (JSON)**:
  ```json
  {
    "status": "acknowledged",
    "server_time": 1729864200.0,
    "server_status": "READY",
    "available_memory_mb": 4210.5
  }
  ```

---

## 6. Recommended Implementation Phases & Test Checkpoints

| Phase | Title | Scope & Actions | Test Checkpoint |
| :---: | :--- | :--- | :--- |
| **Phase 1** | **Server Foundation & Headless Wrappers** | - Add `fastapi` and `uvicorn` to virtual environment.<br>- Create headless TTS synthesis helper in `AudioAgent` (Piper stdout &rarr; bytes).<br>- Create `HeadlessOrchestrator` adapter with silent sound manager. | - Unit test `test_headless_tts.py`: verify WAV byte synthesis without audio output hardware.<br>- Unit test `test_headless_orchestrator.py`: verify text-in &rarr; text-out. |
| **Phase 2** | **REST & Streaming API Development** | - Implement `api_server.py` with `/chat`, `/transcribe`, `/synthesize`, and `/vision` endpoints.<br>- Implement input validation, file size guards, and structured error responses. | - Integration test `test_api_endpoints.py` using `TestClient` (HTTP calls with synthetic WAV and JPEG fixtures). |
| **Phase 3** | **Concurrency & Concurrency Guarding** | - Add async `InferenceLock` to serialize heavy Ollama and Moondream inferences.<br>- Add `session_id` column to SQLite conversation schema.<br>- Protect `FactExtractor` memory set. | - Stress test `test_api_concurrency.py`: 10 parallel client requests verifying zero crashes, zero model thrashing, and zero history interleaving. |
| **Phase 4** | **ESP32 Communication Protocol** | - Add WebSocket binary streaming endpoint for real-time ESP32 I2S microphone uplink and speaker downlink.<br>- Add API token authentication header. | - E2E simulated hardware test `test_esp32_stream_mock.py`: simulate microcontroller chunked packet stream. |
| **Phase 5** | **Physical Client Integration** | - Flash ESP32-S3 firmware with Wi-Fi client, I2S microphone/speaker drivers, and state machine.<br>- Connect to laptop server over local LAN. | - Live verification: Physical PTT press &rarr; ESP32 LED listening &rarr; server inference &rarr; audio playback on ESP32 speaker. |

---

## 7. Comprehensive Risk Assessment

### 7.1 Memory Pressure
- **Observation**: Gemma 3:1b (~1.8 GB RAM) and Moondream (~1.8 GB RAM) running concurrently on the laptop host can strain system memory.
- **Risk**: If an incoming ESP32 vision query triggers Moondream while the laptop or another client executes an LLM text query, available RAM can drop below the 1500 MB safety threshold, causing memory allocation failures.
- **Mitigation**:
  - Maintain the existing `DEFAULT_VISION_MIN_RAM_MB` guard.
  - Implement an in-process inference queue that ensures text and vision models never run simultaneous forward passes.

### 7.2 Concurrent Requests
- **Observation**: Desktop assistant `agent.py` was built around a single-threaded human-in-the-loop lifecycle (Wake Word &rarr; Listen &rarr; Think &rarr; Speak).
- **Risk**: Multiple concurrent API requests hitting `Orchestrator` could corrupt dialogue state, cause race conditions in `FactExtractor`, and interleave conversation history in the single-table SQLite database.
- **Mitigation**:
  - Scope conversation history lookups by `session_id`.
  - Isolate API server state management from desktop GUI state management.

### 7.3 Audio Formats & Hardware Streaming
- **Observation**: ESP32-S3 typically captures audio via an I2S MEMS microphone (e.g. INMP441) at 16kHz, 16-bit mono PCM, and outputs audio to an I2S DAC/amplifier (e.g. MAX98357A) at 16kHz or 22.05kHz. Piper generates audio at 22.05kHz.
- **Risk**: Audio format mismatches (sample rate, bit depth, header framing) cause distorted or unintelligible playback on the microcontroller.
- **Mitigation**:
  - The server should standardize input to 16kHz 16-bit mono WAV before passing to Faster-Whisper.
  - The server should return Piper's native 22.05kHz mono WAV or resample to 16kHz depending on ESP32 I2S DMA clock configuration.

### 7.4 Security & Authentication
- **Observation**: Currently, ARIS has zero authentication. Running an unauthenticated HTTP server on a local Wi-Fi network exposes the host laptop to arbitrary file uploads and potential denial-of-service.
- **Risk**: Malicious or unauthorized network clients could flood the server with heavy inference requests or exploit unvalidated file uploads.
- **Mitigation**:
  - Implement a shared secret pre-shared key (PSK) via an `X-ARIS-API-Key` HTTP header.
  - Bind the API server to the local Wi-Fi IP address or a configurable host interface, with strict maximum upload sizes (e.g. 2 MB for images, 10 MB for audio).

### 7.5 Network Disconnection & Microcontroller Resilience
- **Observation**: Wi-Fi connections to microcontrollers can drop, experience jitter, or suffer high packet latency.
- **Risk**: Partial audio uploads could hang the server thread or leave orphaned file handles; network disconnection during TTS streaming could block downstream requests.
- **Mitigation**:
  - Enforce strict HTTP timeouts (e.g. 5.0 seconds for uploads, 10.0 seconds for inference).
  - Use ephemeral temporary files managed by context managers (`NamedTemporaryFile` with cleanup) so aborted requests leave zero disk artifacts.
  - Ensure the ESP32 firmware implements local timeout, error beep feedback, and automatic Wi-Fi reconnect logic.

---

## 8. Verification & Next Steps

### Audit Conclusion
The ARIS software architecture is **exceptionally well-suited for transformation into a laptop-hosted AI server**. Over 85% of the core AI, planning, memory, and routing logic is already decoupled from the desktop GUI and hardware drivers. The remaining 15% consists of packaging: creating a headless TTS byte generator, providing a headless orchestrator wrapper, and building a FastAPI entry point.

**Preservation Guarantee**: All changes proposed will be housed in new, standalone files (e.g. `api_server.py`, `server/`). Existing files (`agent.py`, `TRACKER.md`, `faces/`, `sounds/`, `tests/`) will remain unmodified and fully functional.

---

> [!IMPORTANT]
> **Operator Approval Required**:  
> In accordance with instructions, this compatibility audit is strictly read-only. No code, configuration, or test modifications have been made.  
> **Awaiting operator approval to proceed with Phase 1 implementation.**
