# PROJECT ARIS — DEVELOPMENT TRACKER

> **ARIS**: Artificial Responsive Intelligence System  
> **Philosophy**: Local by Default, Internet When Necessary  
> **Target Architecture**: Laptop Host (Gemma, Faster-Whisper, Piper, Memory, Orchestration) + ESP32-S3 (Wi-Fi Audio/Camera) + ESP32-WROOM (Sensor Events)  
> **Specification Reference**: Master Project Specification v1.0 & ARIS 2.0 Distributed Plan  

---

## 1. Project Status Overview

> **Automation Protocol**: This file is maintained automatically by the assistant. Every step, command execution, test result, code change, and phase progression will immediately be logged and updated here as the single source of truth.

| Attribute | Status / Value |
| :--- | :--- |
| **Current Phase** | **Phases 1–7 Software Complete (FastAPI/WS Backend, Web UI, Audio Sync, ESP32-S3 Firmware Ready)** |
| **Overall Progress** | `[x] Host Software, Web UI & Backend Complete (Phases 1–7; 92/92 Tests PASS) | [~] Physical ESP32-S3 Hardware Flash Pending` |
| **Current Step** | End-to-End Integration Complete (`backend/`, `backend/static/`, `firmware/esp32_s3_aris/`, `run_aris_web.bat`) |
| **Next Action** | Flash `firmware/esp32_s3_aris/esp32_s3_aris.ino` onto physical ESP32-S3 hardware and run physical OLED/Mic/Speaker verification |
| **Active Blockers** | None on software host (Physical ESP32-S3 board + `arduino-cli` unavailable in dev environment; `test_llm_manager_options.py` still expects `'-1'` vs `-1`) |

### Status Key
* `[ ]` Not started
* `[~]` In progress
* `[x]` Completed
* `[!]` Blocked / Issue
* `[-]` Skipped / Deprecated

---

## 2. Phase-by-Phase Roadmap Tracker

- [x] **Phase 1: Base Repository Setup & Baseline Verification**
  - [x] Create project progress tracker (`TRACKER.md`)
  - [x] Inspect repository structure and dependencies (`requirements.txt`, `config.json`)
  - [x] Check local environment (Python 3.13, virtual environment created)
  - [x] Verify Ollama server and configured models (`gemma3:1b`, `moondream` pulled & tested)
  - [x] Test Wake Word activation (`wakeword.onnx` / `openwakeword` ONNX loaded)
  - [x] Test Microphone input & Speech-to-Text (`sounddevice` input + `faster-whisper` STT)
  - [x] Test Text-to-Speech (`piper` with `en_GB-semaine-medium.onnx` & speaker playback)
  - [x] Test Reactive Face states and visual window (Tkinter + PIL verified)
  - [x] Test Camera capture & Multimodal vision analysis (OpenCV webcam + Moondream)
  - [x] Document baseline functionality report in tracker

- [x] **Phase 2: ARIS Identity Conversion**
  - [x] Rebrand project identity to ARIS
  - [x] Update assistant name and system prompt in `config.json` and code
  - [x] Update startup and console logs to ARIS branding
  - [x] Update visual identity / UI title (`aris.desktop`, Tkinter window title, README.md)

- [x] **Phase 3: Safe Modularization**
  - [x] Create core directory structure (`core/`, `agents/`, `tools/`, `memory/`, `models/`)
  - [x] Extract `core/state_manager.py` (UI face states and sounds)
  - [x] Extract `core/llm_manager.py` (Ollama / local backend abstraction)
  - [x] Extract `core/orchestrator.py` (Central dispatch)
  - [x] Slim down `agent.py` to pure entrypoint lifecycle loop
  - [x] Regression test after each extraction

- [x] **Phase 4: Internet Bridge**
  - [x] Implement network connectivity checker (`agents/internet_agent.py`)
  - [x] Add explicit offline detection and graceful fallback
  - [x] Decouple web search into standalone tool (`tools/web_search.py`)
  - [x] Ensure offline queries never trigger network calls

- [x] **Phase 5: Intent Routing**
  - [x] Create `core/intent_router.py`
  - [x] Implement deterministic classification (offline query vs web search vs vision vs media)
  - [x] Support local LLM-assisted fallback classification
  - [x] Integrate router into `core/orchestrator.py`

- [x] **Phase 6: Audio Agent**
  - [x] Create `agents/audio_agent.py`
  - [x] In-memory audio processing and hardware device management
  - [x] Clean abstraction for Faster-Whisper STT and Piper TTS
  - [x] Preserve blocking wake-word execution model with OpenWakeWord
  - [x] Connect AudioAgent to `agent.py` lifecycle and verify regression

- [x] **Phase 7: Vision Agent**
  - [x] Create `agents/vision_agent.py`
  - [x] Camera capture pipeline (OpenCV / Pi Camera)
  - [x] Local vision model integration (`moondream`)
  - [x] Voice-triggered vision queries ("What am I holding?", "Describe the scene")

- [x] **Phase 8: Media Agent (STATUS: COMPLETE / FROZEN)**
  - [x] Phase 8A: Media Agent Architecture Audit (`reports/phase_8a_media_agent_architecture_audit.md`)
  - [x] Phase 8.1: Media Player Interface & Mock Implementation (`tools/media_player.py`)
  - [x] Phase 8.2: Media Search Interface, MediaResult & Mock Resolver (`tools/media_search.py`)
  - [x] Phase 8.3: Real Media Playback Backend (`tools/media_player.py` with LibVLC)
  - [x] Phase 8.4: MediaAgent Coordinator (`agents/media_agent.py`)
  - [x] Phase 8.5: Orchestrator & IntentRouter Integration (Voice controls & Media routing) (`reports/phase_8_5_media_orchestrator_integration.md`)
  - [x] Phase 8.6: Voice Media Commands Validation (`reports/phase_8_6_voice_media_commands.md`)
  - [x] Phase 8.7: Media Robustness & Concurrency (`reports/phase_8_7_media_robustness.md`)
  - [x] Phase 8.8: Media End-to-End & Performance Validation (`reports/phase_8_8_media_e2e_performance.md`)
  - [x] Phase 8.9: Online Media Architecture & Design Audit (`reports/phase_8_9_online_media_architecture.md`)
  - [x] Phase 8.10: YouTube Online Search (`tools/media_search.py`, `scratch/test_youtube_media_search.py`)
  - [x] Phase 8.11: Media Stream Resolver (`tools/media_resolver.py`, `reports/phase_8_11_media_stream_resolver.md`)
  - [x] Phase 8.12: Online Media Integration (`agents/media_agent.py`, `reports/phase_8_12_online_media_integration.md`)
  - [x] Phase 8.13: Network Resilience (`agents/media_agent.py`, `tools/media_search.py`, `tools/media_resolver.py`, `reports/phase_8_13_network_resilience.md`)
  - [x] Phase 8.14: Voice Online E2E Validation (`scratch/test_phase_8_14_voice_online_e2e.py`, `reports/phase_8_14_voice_online_e2e.md`)
  - [x] Phase 8.15: Final Sign-off & Freeze (`reports/phase_8_15_media_final_signoff.md`)
  - **Summary**: Complete end-to-end voice-controlled media system with native LibVLC backend, decoupled YouTube search and audio stream extraction (zero disk downloads), bounded pause/resume state confirmation (<=250ms), PortAudio hardware coexistence, strict speech purity, and 30/30 passed regression suites. Production code frozen.


- [x] **Phase 9: Memory System (COMPLETE / FROZEN)**
  - [x] Phase 9.1: Memory Architecture & Design Audit (`reports/phase_9_1_memory_architecture_audit.md`)
  - [x] Phase 9.2: Memory Abstractions & Mock Memory Store (`memory/memory_interface.py`, `memory/mock_memory.py`)
  - [x] Phase 9.3: SQLite Persistent Memory Backend (`memory/sqlite_memory.py`)
  - [x] Phase 9.4: MemoryManager Coordinator & Context Builder (`memory/memory_manager.py`)
  - [x] Phase 9.5: Orchestrator Conversation Turn Integration (`core/orchestrator.py`)
  - [x] Phase 9.6: IntentRouter & Explicit Memory Commands (`core/intent_router.py`)
  - [x] Phase 9.7: Long-Term Fact Extraction & Retrieval (`memory/fact_extractor.py`, `reports/phase_9_7_fact_extraction.md`)
  - [x] Phase 9.8: Privacy, Sensitive Data Guards & Memory Wipe (`memory/privacy_guard.py`, `reports/phase_9_8_memory_privacy.md`)
  - [x] Phase 9.9: Memory Performance, Concurrency & Restart Persistence Validation (`scratch/test_memory_stress.py`, `reports/phase_9_9_memory_stress_validation.md`)
  - [x] Phase 9.10: Final Memory System Sign-Off & Freeze (`reports/phase_9_10_memory_final_signoff.md`)
  - **Summary**: Complete dual-tier persistent SQLite memory system with bounded conversation window (10 turns), explicit natural memory commands, conservative automatic declarative fact extraction, centralized privacy firewall, and zero thread/connection leaks. Production code frozen.

- [~] **Phase 10: Task Planning (IN PROGRESS)**
  - [x] Phase 10.1: Task Planning Architecture Audit (`reports/phase_10_1_task_planning_architecture_audit.md`)
  - [x] Phase 10.2: Task & Step Data Models, State Machine & Mock Handlers (`reports/phase_10_2_task_execution_foundation.md`)
  - [x] Phase 10.3: Deterministic Compound Decomposer & Tool Whitelist Registry (`reports/phase_10_3_deterministic_decomposer.md`)
  - [x] Phase 10.4: LLM-Assisted Planning & Strict Schema Validation (`reports/phase_10_4b_llm_assisted_planner.md`)
  - [x] Phase 10.5: Task Execution Engine & Dependency Pipeline (`reports/phase_10_5_task_execution_engine.md`)
  - [x] Phase 10.6: Orchestrator Integration & Multi-Agent Dispatch — Stage 1: Real Handler Adapters & Orchestrator Integration (`task/real_handlers.py`, `core/orchestrator.py`, `scratch/test_real_handlers.py`, `scratch/test_orchestrator_task_integration.py`)
  - [x] Phase 10.7: Error Recovery, Timeouts & Cooperative Interruption (`task/plan_executor.py`, `scratch/test_task_execution_engine.py`)
  - [~] Phase 10.8: Performance, Concurrency & Edge Profiling (Stage 1 audit & Stage 2 benchmarks complete in `reports/phase_10_8_*.md`; Stage 3 Orchestrator timeout/mutex wiring deferred while `planner_enabled=False`)
  - [ ] Phase 10.9: Final Task Planning Sign-Off & Freeze
  - **Summary**: Task planning foundation (Phases 10.1–10.5) connected to ARIS real agents (`InternetAgent`, `MediaAgent`, `VisionAgent`) via `task/real_handlers.py` and integrated into `core/orchestrator.py` in Phase 10.6 Stage 1. Hardened in Phase 10.7 (`task/plan_executor.py`) with monotonic per-step timeouts, cooperative cancellation (`is_interrupted_func`), worker thread capacity caps (`abandoned_worker_cap`), pre-worker copy safety, and double-checked atomic result handoff. Pre-execution capability gating prevents side effects on missing agents, fail-fast boundary prevents fallback to legacy routing once execution commits, and topological sort determines final user responses with safe generic fallback. Disabled by default (`planner_enabled=False`). 88/88 task planning tests (49 execution engine, 21 real handlers, 18 orchestrator integration) and 224/224 regression suite tests passing.

- [-] **Phase 11: Raspberry Pi 5 Deployment & Optimization (CANCELLED)**
  - [-] OS and hardware peripheral configuration on Pi 5 (Cancelled: superseded by Laptop Host + ESP32 distributed architecture)
  - [-] CPU and RAM profiling (Ollama + Moondream + Piper concurrency) (Cancelled on Pi 5)
  - [-] End-to-end testing in headless and desktop modes (Cancelled on Pi 5)

- [~] **ARIS 2.0 Physical Client & Headless Server Architecture (IN PROGRESS — SOFTWARE COMPLETE)**
  - **Architecture Decision**: Laptop serves as the dedicated offline-first AI host (Gemma, Faster-Whisper, Piper TTS, SQLite Memory, Orchestration). ESP32-S3 connects over Wi-Fi for camera capture and bidirectional audio; ESP32-WROOM reports physical sensor events.
  - [x] **Milestone 1: REST API Recovery (`server.py` & `api/`) (COMPLETE)**
    - [x] Restore missing root-level `server.py` headless FastAPI entry point (`create_app()`, `validate_network_binding()`, `initialize_headless_backends()`, `main()`)
    - [x] Wire `api/routes.py` (`/health`, `/v1/chat`, `/v1/transcribe`, `/v1/synthesize`, `/v1/vision`, `/v1/sensors/events`), `api/adapters.py`, and `api/schemas.py`
    - [x] Enforce loopback binding (`127.0.0.1`) by default and require both `--lan` and `--api-key` / `ARIS_API_KEY` or `ARIS_CLIENT_KEYS` for LAN exposure
    - [x] Verify headless TTS (`13/13 PASS`) and live `/health` + CLI smoke tests (`4/4 PASS`)
  - [x] **Milestone 1.5: Laptop Software Hardening, Session Isolation & Scoped Auth (COMPLETE)**
    - [x] STT/VAD hardening (`DEFAULT_WHISPER_VAD_THRESHOLD = 0.70`, `DEFAULT_WHISPER_INITIAL_PROMPT`), `AUDIO_OUTPUT_LOCK`, and headless `synthesize_wav()` (`agents/audio_agent.py`, `core/state_manager.py`)
    - [x] Vision Memory Safety Guard (`DEFAULT_VISION_MIN_RAM_MB = 1500.0`, `core/vision_models.py`) and Ollama `num_ctx: 2048` / `keep_alive: -1` (`core/llm_manager.py`)
    - [x] Evidence relevance gate (`check_search_relevance`, `core/orchestrator.py`) and STT repetition resilience (`core/intent_router.py`)
    - [x] Desktop/API session & client isolation (`sessions` table, `session_id`/`client_id` scoping in SQLite `conversations`, `DESKTOP_SESSION_ID`, scoped `ARIS_CLIENT_KEYS` auth)
  - [~] **Milestone 2: ESP32-S3 Wi-Fi Audio, OLED & Synchronized Web/Device Integration (FIRMWARE READY — HARDWARE FLASH PENDING)**
    - [x] Implement unified FastAPI + WebSocket backend (`backend/`), responsive Web UI (`backend/static/`), and Faster-Whisper/Piper streaming audio service (`backend/audio_service.py`)
    - [x] Upgrade ESP32-S3 firmware (`firmware/esp32_s3_aris/esp32_s3_aris.ino` + `oled_faces.h`) for SH1106 128x64 OLED (`SDA=8, SCL=9`), INMP441 (`WS=4, SCK=5, SD=6`), MAX98357A (`DIN=7, BCLK=15, LRC=16`), `/ws/device`, `/api/audio/turn`, and `/api/audio/{id}.wav`
    - [x] Verify end-to-end audio/WebSocket/device lifecycle via `backend.tests.test_phase2_to_6_e2e` and `ESP32S3Simulator` (`92/92` tests passing)
    - [ ] Compile, flash, and physically verify OLED rendering, INMP441 capture, and MAX98357A speaker playback on physical ESP32-S3 hardware
  - [~] **Milestone 3: ESP32-WROOM Sensor Event Integration (SERVER COMPLETE; FIRMWARE PENDING)**
    - [x] Implement `POST /v1/sensors/events` endpoint (`api/routes.py`, `api/schemas.py`), `esp32_wroom` (`sensors:write`) scope (`api/adapters.py`), and isolated SQLite `sensor_events` persistence (`memory/sqlite_memory.py`, `memory/memory_manager.py`)
    - [ ] Implement ESP32-WROOM sensor firmware and route hardware sensor triggers into ARIS state/notification loop

---

## 3. Component Verification Matrix

| Component | Target Engine / Library | Base Repo File | Current Status | Notes |
| :--- | :--- | :--- | :---: | :--- |
| **Wake Word** | `openwakeword` (`wakeword.onnx`) | `agents/audio_agent.py` | `[x]` | Extracted & verified in `AudioAgent`; blocking loop preserved |
| **Mic Input** | `sounddevice`, `scipy` | `agents/audio_agent.py` | `[x]` | Adaptive & PTT recording with auto-detection extracted |
| **Speech-to-Text** | `faster-whisper` (`tiny.en`) | `agents/audio_agent.py` | `[x]` | Verified audio transcription with `tiny.en` model |
| **Local LLM** | Ollama (`gemma3:1b`) | `core/llm_manager.py` | `[x]` | Pulled and verified offline local inference |
| **Vision Model** | `moondream` (Ollama) | `core/llm_manager.py` | `[x]` | Pulled & verified with live webcam image analysis |
| **Text-to-Speech** | `piper` (`en_GB-semaine-medium`) | `agents/audio_agent.py` | `[x]` | Synthesizes speech & streams via sounddevice RawOutputStream; stale progress timestamp lifecycle fixed |
| **Headless REST API** | FastAPI, Uvicorn, Pydantic | `server.py`, `api/` | `[x]` | `/health`, `/v1/chat`, `/v1/transcribe`, `/v1/synthesize`, `/v1/vision`, and `/v1/sensors/events` implemented with scoped `ARIS_CLIENT_KEYS` auth |
| **Web UI & WS Backend** | FastAPI, Uvicorn, WebSockets, SVG Face | `backend/`, `backend/static/` | `[x]` | Real-time chat, browser 16 kHz WAV mic capture, Piper audio playback, animated mood face, `/ws/web`, `/ws/device`, and HTTP `Range` audio streaming |
| **ESP32-S3 Client Firmware** | Arduino ESP32-S3 (`U8g2`, `WebSockets`, `ArduinoJson`, `ESP_I2S`) | `firmware/esp32_s3_aris/esp32_s3_aris.ino`, `oled_faces.h` | `[~]` | SH1106 (`SDA=8, SCL=9`), MAX98357A (`DIN=7, BCLK=15, LRC=16`), INMP441 (`WS=4, SCK=5, SD=6`), 10 animated expressions, `/ws/device`, `/api/audio/turn`; physical flash pending |
| **Licensing** | MIT License | `LICENSE` | `[x]` | Restored MIT `LICENSE` (`Copyright (c) 2026 Aditya (Project ARIS)` + `Original work Copyright (c) 2026 brenpoly`) |
| **Face Animation** | Tkinter + PIL (`faces/`) | `faces/`, `agent.py` | `[x]` | All 7 face states verified and animated |
| **Sound Effects** | WAV playback | `sounds/`, `agent.py` | `[x]` | Greeting, thinking, ack sound files verified |
| **Web Search** | Tavily AI Search (Brave & DDGS fallback) | `tools/web_search.py` | `[x]` | AI-optimized agent search; low-latency & low-CPU on Raspberry Pi |
| **Media Playback** | LibVLC (`python-vlc`) | `tools/media_player.py`, `agents/media_agent.py` | `[x]` | Decoupled from sounddevice/PortAudio; validated E2E, stress tested |
| **Memory** | SQLite (`sqlite3` WAL) | `memory/`, `core/orchestrator.py` | `[x]` | Complete persistent dual-tier SQLite store with privacy guard, validated and frozen |
| **Task Planning** | PlanExecutor, CompoundDecomposer, RealHandlerAdapter | `task/`, `core/orchestrator.py` | `[x]` | Stage 1 real handlers & dispatch (Phase 10.6) and monotonic timeouts, cancellation, worker-cap safety (Phase 10.7) verified; disabled by default (`planner_enabled=False`) |


---

## 4. Known Issues & Technical Notes

| Date | Item / Issue | Impact | Status | Resolution |
| :--- | :--- | :--- | :---: | :--- |
| 2026-09-04 | whisper.cpp binary missing | STT blocked | Resolved | Added graceful fallback to in-memory `faster-whisper` |
| 2026-09-04 | rpicam-still on PC | Camera error on non-Pi | Resolved | Added OpenCV fallback for PC while keeping Pi cam |
| 2026-09-04 | piper binary missing on PC | TTS blocked | Resolved | Downloaded model & linked piper.exe into `./piper/` |
| 2026-09-04 | select.select on sys.stdin | WinError 10093 on Windows | Resolved | Guarded with `sys.platform != "win32"` & `msvcrt` |
| 2026-10-14 | Topicless live search queries | Risk of unbounded web searches | Resolved | Enforced bounded noun list with negative lookaheads; topicless queries fall back to local LLM |
| 2026-10-14 | STT acoustic misrecognition | Occasional transcription errors on quiet speech | Known Limitation | Occasional transcription errors remain a known limitation of the current Faster-Whisper `tiny.en` setup |
| 2026-10-14 | Indeterminate final step ordering | Risk of formatting final response with incorrect step type | Resolved | Removed arbitrary plan.steps[-1] guessing fallback; orchestrator authoritatively uses topological execution order from PlanExecutor and falls back safely to generic success response ("Task completed successfully.") |
| 2026-11-05 | Intermittent TTS 10.0s stall warnings | False stall recovery across multi-turn idle gaps | Resolved | Fixed stale `_last_tts_progress_time` lifecycle in `agents/audio_agent.py` under `tts_queue_lock` (idle clear + enqueue seed + wait lazy guard); 24/24 regression tests passing |
| 2026-11-25 | Missing root `server.py` entry point | Headless REST API un-launchable | Resolved | Restored `server.py` aligned with `api/` contracts (`create_app`, `validate_network_binding`, `--port`, `--lan`, `--api-key`); 19/19 API tests & live `/health` smoke passing |
| 2026-12-12 | Offline Faster-Whisper Hub lookup | `WhisperModel("tiny.en")` raises `ConnectError` offline | Resolved | Updated `agents/audio_agent.py` to try cached `local_files_only=True` (`cpu_threads=(2, 1)`) before network Hub download, plus single-thread OpenBLAS/OMP env guards |
| 2026-12-12 | `keep_alive` type mismatch in test | `test_llm_manager_options.py` fails (`-1 != '-1'`) | Open | `DEFAULT_OLLAMA_OPTIONS["keep_alive"]` set to `-1` in `core/llm_manager.py`; test still asserts `'-1'` |

---

## 5. Changelog & Modification Log

### [2026-09-04] - Phase 1 Complete (Baseline Verification)
- Installed dependencies in project virtual environment (`venv`).
- Pulled and tested Ollama models: `gemma3:1b` (text) and `moondream` (multimodal vision).
- Downloaded Piper voice model `en_GB-semaine-medium.onnx` and verified audio synthesis/playback.
- Tested and verified Wake Word (`wakeword.onnx`), Microphone input, `faster-whisper` STT, Face animation assets, and OpenCV webcam vision analysis.
- Verified end-to-end `chat_and_respond` loop in `agent.py`.
- Updated `TRACKER.md` to reflect Phase 1 completion and transition to Phase 2.

### [2026-09-05] - Phase 2 Complete (ARIS Identity Conversion)
- Updated `config.json` with assistant name `ARIS`, full name `Artificial Responsive Intelligence System`, and updated default system prompt.
- Rebranded `agent.py` header, assistant constants, base system prompt, Tkinter window title, status messages, and startup/shutdown console banners.
- Created `aris.desktop` launcher shortcut for Linux/Raspberry Pi.
- Updated `README.md` to reflect the Project ARIS identity, architectural features, and documentation.
- Verified live Ollama inference with the new ARIS identity prompt.
- Updated `TRACKER.md` and transitioned to Phase 3 (Safe Modularization).

### [2026-09-05] - Phase 3 Complete (Safe Modularization)
- Created directory structure (`core/`, `agents/`, `tools/`, `memory/`, `models/`).
- Extracted `core/state_manager.py` (`BotStates`, `SoundManager`, `StateManager`) with listener event dispatching and rate-aware sound playback.
- Extracted `core/llm_manager.py` with pluggable `BaseLLMBackend`, `OllamaBackend`, and `LLMManager` for text and vision models.
- Extracted `core/orchestrator.py` (`Orchestrator`) handling request lifecycle, tool execution (`get_time`, `search_web`, `capture_image`), and conversational streaming.
- Slimmed down `agent.py`, removing ~230 lines of monolithic action routing and duplicate logic.
- Conducted regression testing after every extraction.
- Advanced tracker to Phase 4 (Internet Bridge).

### [2026-09-05] - Phase 4 Complete (Internet Bridge)
- Created `tools/web_search.py` encapsulating DuckDuckGo news search, text fallback, and snippet formatting.
- Created `agents/internet_agent.py` implementing non-blocking socket connectivity probe (`is_connected()`), controlled query routing, and offline fallbacks.
- Updated `core/orchestrator.py` to route web queries through `InternetAgent`. When offline, UI immediately reflects `BotStates.OFFLINE` and provides clear voice feedback without hanging network timeouts.
- Advanced tracker to Phase 5 (Intent Routing).

### [2026-09-05] - Phase 5 Complete (Intent Routing)
- Created `core/intent_router.py` implementing the `Intent` enum (`GENERAL_LOCAL_QUERY`, `LIVE_INFORMATION`, `WEB_SEARCH`, `MEDIA_REQUEST`, `VISION_REQUEST`, `SYSTEM_COMMAND`, `MEMORY_REQUEST`, `COMPLEX_MULTI_STEP_TASK`) and `IntentResult`.
- Implemented zero-latency deterministic regex rules for instant trigger classification (vision, time, memory, search, media).
- Implemented fast local LLM classification fallback with structured JSON extraction.
- Integrated `IntentRouter` directly into `core/orchestrator.py`, enabling fast-path direct routing without unneeded LLM tokens or round-trip delay.
- Exported intent routing entities from `core/__init__.py` and initialized in `agent.py`.
- Advanced tracker to Phase 6 (Audio Agent).

### [2026-09-06] - Phase 6 Complete (Audio Agent)
- Inspected and preserved the exact execution model of the continuous blocking wake word loop, audio sampling, and threading.
- Created `agents/audio_agent.py` consolidating:
  - Input device resolution (`resolve_input_device`) and hardware samplerate selection (`get_input_samplerate`).
  - Piper Text-to-Speech (`speak`, `enqueue_tts`, `wait_for_tts`, `interrupt_tts`, and background thread worker).
  - Microphone recording (`record_voice_adaptive`, `record_voice_ptt`, and in-memory `save_audio_buffer`).
  - Speech-to-Text (`transcribe` using faster-whisper with whisper.cpp fallback).
  - Wake-word detection (`load_wake_word`, `wait_for_wake_word` preserving exact blocking/resampling loop).
  - Clean resource release and hardware teardown (`cleanup`).
- Verified independent TTS synthesis, back-to-back queue playback, and device release.
- Verified STT transcription with Faster-Whisper on sample audio.
- Connected `AudioAgent` into `agent.py` lifecycle, delegating all audio operations while trimming `agent.py` from 907 to 512 lines.
- Executed headless initialization and speech regression tests with 100% success.
- Advanced tracker to Phase 7 (Vision Agent).

### [2026-09-07] - Phase 6 Audio Lifecycle & Long-Utterance Verification
- Resolved audio stream overflow handling in `_listen_loop()` to treat buffer overflows as recoverable rather than fatal.
- Removed blocking console `sys.stdin.readline()` from background wake-word thread.
- Fixed TTS completion synchronization in `wait_for_tts()`, eliminating premature IDLE transitions while Piper is actively speaking.
- Implemented two-stage adaptive VAD in `AudioAgent.record_voice_adaptive()` with dynamic ambient noise calibration (300ms) and 1.8s trailing silence detection, resolving the premature 1.750s recording cutoff on headsets/low-gain microphones.
- Added input gain normalization in `save_audio_buffer` for quiet audio input.
- Deployed trained accurate `wakeword.onnx` model (201,655 bytes) for ARIS activation.
- Verified end-to-end pipeline with physical microphone hardware (`Microphone (ED117)` at 48 kHz) across long multi-clause sentences:
  - Test A (DSA Curriculum): 30.65s recording, 105.7% word retention, full LLM response (3,093 chars), 405.81s continuous Piper TTS playback with exact IDLE synchronization.
  - Test B (Interview Prep): 25.10s recording, 107.5% word retention, accurate technical topic handling.
  - Test C (Full Stack): 28.55s recording, 104.5% word retention, full software architecture breakdown.
- Verified post-TTS voice interaction restart with zero manual interaction or Enter key required.
- Added 13-point diagnostic logging across `agent.py` and `core/orchestrator.py` (`[ARIS_DIAG 1]` to `[ARIS_DIAG 13]`).

### [2026-09-11] - Web Search Upgrade to Tavily & Multi-Intent Pipeline Fixes
- Upgraded `tools/web_search.py` to support **Tavily AI Search** as primary search engine with direct answers, pre-filtered context, and low CPU/RAM footprint ideal for Raspberry Pi.
- Preserved secondary Brave Search API integration and tertiary keyless `ddgs` fallback.
- Added `tavily_api_key` and `brave_api_key` fields to `config.json` with environment variable support (`TAVILY_API_KEY`, `BRAVE_API_KEY`).
- Enhanced `core/intent_router.py` with multi-intent decomposition (`_detect_compound_query`) and expanded real-time detection patterns for cryptocurrency, currency exchange, political leaders, weather, and news.
- Added strict Piper TTS boundary in `core/orchestrator.py` (`_clean_for_speech`), completely suppressing raw JSON tool actions, markdown code fences, bullet asterisks, and web URLs from audio playback.
- Verified 7 core regression scenarios: local math, general knowledge, live weather, live political entities, live cryptocurrency, live currency exchange, and compound mixed queries.

### [2026-10-03] - Phase 7 Complete (Vision Agent & Voice-Vision-Voice Pipeline)
- Implemented `CameraInterface` abstraction with synthetic `MockCamera` and hardware `SystemCamera` with OpenCV MSMF and `rpicam-still` support (`tools/camera.py`).
- Implemented `VisionModelInterface` abstraction with local `OllamaVisionModel` (`moondream:latest`) in `core/vision_models.py`.
- Created provider-agnostic `VisionAgent` (`agents/vision_agent.py`) coordinating camera capture, vision inference, and OCR routing.
- Implemented `OCRInterface` and `TesseractOCR` / `LocalOCR` abstraction (`core/ocr.py`) with graceful fallback.
- Integrated `VisionAgent` into `core/orchestrator.py` and `agent.py` production lifecycles with deterministic intent dispatch (`VISION_REQUEST`).
- Stabilized Windows camera lifecycle via persistent `VideoCapture` reuse and 300ms recovery delay in `tools/camera.py`.
- Conducted full Voice → Vision → Voice end-to-end validation (Phase 7.8), verifying 5 consecutive requests with persistent hardware handles, live image freshness verification, comprehensive error handling, and zero regression across 7 test suites.
- Conducted Phase 7.9 performance benchmarking and stress testing: verified ~1.2s total latency (0.014s capture, 1.18s inference, 0.09ms TTS prep), 10/10 consecutive stress passes with zero memory leaks (+2.2MB delta), 5 failure recovery modes, and full regression across all Phase 7 suites.
- Completed Phase 7.10A Raspberry Pi readiness audit: verified hardware independence via AST import audit, SystemCamera dual-path (rpicam-still / OpenCV), MockCamera verification, camera-absent startup robustness, zero cloud dependencies, and full regression across 9 test suites.

### [2026-10-04] - Phase 8.1–8.13 (Media Subsystem, Online Streaming, & Network Resilience)
- Phase 8.1: Created `MediaPlayerInterface` (`tools/media_player.py`) and `MockMediaPlayer` with state machine and full PortAudio isolation.
- Phase 8.2: Created `MediaSearchInterface`, `MediaResult`, and `MockMediaSearch` (`tools/media_search.py`) with zero hardware coupling.
- Phase 8.3: Built `SystemMediaPlayer` utilizing native LibVLC (`python-vlc`), strictly isolating media playback from frozen `AudioAgent`'s in-process `sounddevice` stream.
- Phase 8.4: Implemented `MediaAgent` coordinator (`agents/media_agent.py`) delegating search and playback control with structured `MediaAgentResponse`.
- Phase 8.5: Wired `MediaAgent` into `core/orchestrator.py` via dependency injection and updated `core/intent_router.py` to route `MEDIA_REQUEST` queries and control verbs (`pause`, `resume`, `stop`, `play_query`). Added graceful initialization in `agent.py`. Verified with 12 mock tests and end-to-end LibVLC integration test.
- Phase 8.6: Validated real voice media pipeline (Faster-Whisper -> IntentRouter -> Orchestrator -> MediaAgent -> LibVLC). Confirmed complete audio isolation (`sounddevice.stop()` during live music playback), PortAudio mic input coexistence, STT punctuation tolerance, and negative query protection across 4 live voice cycles (`play`, `pause`, `resume`/`unpause`, `stop`).
- Phase 8.7: Hardened Media pipeline with thread synchronization (`RLock`), query length boundaries (<= 500 chars), structured playback control responses (`pause_playback`, `resume_playback`, `stop_playback`), and safe `__del__` destructor on `SystemMediaPlayer`. Created 4 test suites verifying 17 edge cases, 1,200 concurrent operations across 10 threads, real LibVLC lifecycle robustness & post-release safety, and Orchestrator failure recovery & TTS speech purity with 100% pass across all regression suites.
- Phase 8.8: Conducted comprehensive end-to-end and performance validation of the Media pipeline. Verified deterministic dispatch across 10 full playback cycles and 20 rapid play/stop cycles, 5 live voice cycles with Faster-Whisper and audio coexistence, 25-iteration performance profiling (0.95ms avg dispatch latency, +2.79MB RSS memory delta, complete LibVLC thread reclamation), PortAudio microphone coexistence during playback, failure recovery, and 30-command long-run stability. Maintained 100% pass across all 25 Phase 7 and Phase 8 regression suites.
- Phase 8.9: Performed comprehensive online media architecture and design audit. Evaluated 5 online streaming approaches (yt-dlp, YouTube Data API v3, ytmusicapi, direct HTTP streams, web proxies). Selected Two-Stage Architecture (Option B: Separated Search & Stream Resolver) with `yt-dlp` audio-only extraction (`bestaudio`) and pure LibVLC playback (`--no-video`). Mapped 12 network failure modes, defined privacy guidelines against URL/token logging, verified Raspberry Pi 5 ARM64 low-power audio streaming feasibility, and structured Phase 8.10–8.15 implementation roadmap.
- Phase 8.10: Implemented YouTube online search layer (`YouTubeMediaSearch` in `tools/media_search.py`) utilizing `yt-dlp` Python API with `extract_flat=True` and `skip_download=True`. Retrieves structured video metadata and canonical webpage URLs without resolving formats or audio streams. Benchmarked real query search latency (~2.2s avg) and verified 13 deterministic unit tests.
- Phase 8.11: Implemented Media Stream Resolver abstraction (`MediaResolverInterface`), offline mock resolver (`MockMediaResolver`), and real audio-only YouTube stream extractor (`YouTubeMediaResolver` in `tools/media_resolver.py`). Enforced audio-only format selection (`bestaudio[ext=m4a]/bestaudio/ba`, `vcodec=none`), zero filesystem downloads, direct HTTPS stream validation, expiration timestamp extraction, and LibVLC native media MRL compatibility. Verified with 13 deterministic tests, real YouTube resolution benchmark (~2.49s avg latency), and complete Phase 7/8 regression suite.
- Phase 8.12: Connected `YouTubeMediaSearch` and `YouTubeMediaResolver` to `MediaAgent` via constructor dependency injection. Enforced resolver bypass for local media, strict prevention of YouTube watch URLs reaching `MediaPlayer.play()`, and clean failure handling without raw exception leakage. Verified with 13 deterministic unit tests (0.006s), live YouTube search -> resolve -> LibVLC playback ("Starboy" ~4.2s latency, 0 files downloaded), and voice-driven end-to-end command execution ("Play Starboy on youtube", pause, resume, stop) with verified concurrent PortAudio mic capture coexistence.
- Phase 8.13: Hardened media pipeline against network failures, DNS errors, timeouts, and malformed inputs. Enforced `retries: 0` in `yt-dlp` options for deterministic bounded timeouts (0.4s – 1.4s), strict rejection of unresolved watch URLs and insecure HTTP streams before playback, state preservation across failed resolution calls, and speech purity with zero leaked stack traces or URLs. Validated with 20 deterministic tests (0.003s), 11 resolver resilience tests (0.009s), real network failure tests, real online failure/recovery cycles (play -> fail -> recover -> play), and full voice pipeline tests with verified PortAudio mic capture coexistence. Maintained 100% pass across all 29 regression test suites.

### [2026-10-05] - Phase 8 Complete & Frozen (Phase 8.14 & Phase 8.15 Final Sign-Off)
- Phase 8.14: Executed extensive Voice Online End-to-End Validation (`scratch/test_phase_8_14_voice_online_e2e.py`): verified Whisper transcription of real voice audio fixtures, intent routing, YouTube search, direct HTTPS audio stream resolution, and LibVLC playback; verified PortAudio concurrent microphone recording (3,200 frames) and `sounddevice.stop()` isolation; verified voice media controls (`pause`, `resume`, `stop`), 5 consecutive online media sessions, network failure and voice recovery, unresolved watch URL leak prevention, a 10-command rapid stress sequence, and universal TTS purity across 34 spoken messages. Resolved native LibVLC asynchronous pause/resume state races and pre-buffering state clobbering with bounded confirmation loops (<=250ms) and state settling guards in `tools/media_player.py`.
- Phase 8.15: Conducted final production architecture audit, audio isolation verification, safety audit, and sequential regression testing. Verified 16/16 PASS on `test_system_media_player.py`, PASS on `test_voice_online_media_e2e.py`, 8/8 PASS on `test_phase_8_14_voice_online_e2e.py`, and 30/30 PASS on full regression (`run_phase_8_13_regression.py`, 174s elapsed). Phase 8 is signed off, complete, and frozen. Produced `reports/phase_8_15_media_final_signoff.md`.

### [2026-10-05] - Phase 9 Started (Phase 9.1 Memory Architecture Audit)
- Completed comprehensive architectural audit for ARIS Phase 9 (Memory System).
- Audited current amnesic state: process restart context loss, asymmetric assistant-only recording in `orchestrator.session_memory`, unpopulated `agent.py` session buffer, and orphaned `memory.json`.
- Designed dual-tier memory system: Short-Term Conversation Buffer (FIFO sliding window, default 8–10 turns) + Long-Term Structured Memory Store (declarative facts, user profile, preferences).
- Evaluated storage options and selected embedded SQLite (`sqlite3` v3.49.1 with WAL mode) for zero-dependency, atomic, crash-resilient edge storage (<3MB RAM, <0.5ms queries).
- Evaluated and deferred vector search / embedding models to avoid CPU/RAM contention with Ollama on Raspberry Pi 5.
- Structured Phase 9 into 10 sub-phases (Phase 9.1 to Phase 9.10). Produced `reports/phase_9_1_memory_architecture_audit.md`.

### [2026-10-05] - Phase 9.2 Complete (Memory Abstractions & Mock Memory Store)
- Created `memory/memory_interface.py` with standard library dataclasses:
  - `ConversationTurn`: complete paired user/assistant conversation turn with validation and deterministic epoch timestamp.
  - `MemoryEntry`: structured long-term memory candidate (`category`, `key`, `value`, `confidence`, `created_at`, `updated_at`) with validation and bounded confidence (`0.0 <= confidence <= 1.0`).
  - `BaseMemoryStore`: abstract interface defining long-term memory operations (`save_memory`, `get_memory`, `update_memory`, `delete_memory`, `list_memories`, `clear_memories`) and short-term conversation operations (`save_conversation_turn`, `get_recent_conversation`, `clear_conversation`).
- Created `memory/mock_memory.py` implementing `MockMemoryStore(BaseMemoryStore)`:
  - Pure in-memory dictionary and list structures with re-entrant locking (`threading.RLock`) for thread-safe concurrent access.
  - Sliced chronological ordering on `get_recent_conversation`, strict isolation between conversation history and long-term memories, and deepcopy mutation protection.
- Updated `memory/__init__.py` exporting all Phase 9.2 abstractions.
- Created `scratch/test_memory_interface.py` verifying 34 test cases: data model validation, CRUD, chronological ordering, category filtering, multi-threaded concurrency (8 threads, 400 operations), domain isolation, and interface conformance (all 34 passed in 0.073s).
- Ran regression checks against Phase 7/8 components (`test_media_player.py`, `test_media_agent.py`, `test_mock_camera.py`), confirming 100% pass and zero regressions.
- Produced `reports/phase_9_2_memory_abstractions.md`.

### [2026-10-05] - Phase 9.3 Complete (SQLite Persistent Storage Backend)
- Created `memory/sqlite_memory.py` implementing `SQLiteMemoryStore(BaseMemoryStore)`:
  - Uses standard-library `sqlite3` with configurable database path (supports file path, `:memory:`, or `data/aris_memory.db`).
  - Dual-table relational schema (`memories` and `conversations`) with metadata versioning (`schema_version`), case-insensitive category indexing, and timestamp indexing.
  - PRAGMA configuration: `foreign_keys = ON`, `busy_timeout = 5000`, `journal_mode = WAL`, and `synchronous = NORMAL` for crash resilience and low SD-card write amplification on Raspberry Pi.
  - Thread-safe concurrency via `threading.RLock()` around single managed connection (`check_same_thread=False`).
  - Explicit transaction safety (`with self._conn:`) ensuring automatic rollback on exceptions and atomic commits on success.
  - Full behavioral parity with `MockMemoryStore` across all CRUD, chronological conversation slicing, domain isolation, and edge cases.
- Exported `SQLiteMemoryStore` from `memory/__init__.py`.
- Created comprehensive test suite `scratch/test_sqlite_memory.py` (24/24 tests passed in 0.460s):
  - Initialization, idempotency, `:memory:` database mode.
  - Long-term memory CRUD, `created_at` timestamp preservation, `updated_at` refresh, category filtering, and deletion.
  - Paired conversation turn storage, chronological slicing, and clearing.
  - Domain isolation between memories and conversation history.
  - Persistence across single restart and multi-restart cycles (5 write/close/reopen iterations).
  - Multi-threaded stress testing (8 threads, 400 mixed operations) with zero locks, race conditions, or deadlocks.
  - Transaction rollback verification under controlled failure.
  - Exact observable parity with `MockMemoryStore`.
  - Performance baseline: ~7 µs `get_memory()`, ~41 µs `save_memory()`, ~42 µs `get_recent_conversation()`.
- Verified zero regressions on existing Phase 7/8 components (`test_media_player.py`, `test_mock_camera.py`, `test_memory_interface.py`).
- Produced `reports/phase_9_3_sqlite_storage.md`.

### [2026-10-06] - Phase 9.4 Complete (MemoryManager Coordinator & Context Builder)
- Created `memory/memory_manager.py` implementing `MemoryManager`:
  - Central facade coordinating short-term conversation history and long-term declarative memories via dependency injection of `BaseMemoryStore` (fully compatible with both `MockMemoryStore` and `SQLiteMemoryStore`).
  - High-level conversation recording with automatic validation (`record_conversation_turn`, `get_recent_conversation`, `clear_conversation`).
  - Bounded 10-turn sliding context window (`DEFAULT_CONTEXT_TURNS = 10`), strictly preserving chronological oldest-to-newest ordering.
  - High-level long-term memory operations (`remember`, `get_memory`, `get_memory_by_key`, `update_memory`, `forget`, `list_memories`, `clear_memories`).
  - Deterministic Context Builder (`format_conversation_context`, `format_memory_context`, `build_context`): formats passive declarative blocks (`[CONVERSATION HISTORY]` and `[LONG-TERM MEMORY]`) with zero execution hazards.
- Exported `MemoryManager` and `DEFAULT_CONTEXT_TURNS` from `memory/__init__.py`.
- Created comprehensive test suite `scratch/test_memory_manager.py` (26/26 tests passed in 0.135s):
  - Construction & dependency injection type-checking.
  - Conversation turn validation, bounded sliding window (15 turns tested, 10 retained), and chronological sequencing.
  - Long-term memory operations, key retrieval, update, forget, and domain isolation.
  - Context formatting (empty, conversation-only, memory-only, combined, deterministic repeated calls).
  - Mock vs. SQLite backend parity and SQLite restart persistence.
  - AST decoupling audit: confirmed zero imports of LLM models (Ollama, Gemma, LLMManager) or agents (AudioAgent, MediaAgent, VisionAgent).
  - Performance baseline: ~17 µs `record_conversation_turn()`, ~61 µs `get_recent_conversation()`, ~9 µs `remember()`, ~6 µs `get_memory()`, ~384 µs `build_context()`.
- Verified zero regressions across cumulative memory suites (58/58 passed) and Phase 7/8 components (18/18 passed).
- Produced `reports/phase_9_4_memory_manager.md`.

### [2026-10-06] - Phase 9.5 Complete (Orchestrator Conversation Turn Integration)
- Integrated `MemoryManager` into `core/orchestrator.py`:
  - Added dependency injection support to `Orchestrator(..., memory_manager: Optional[Any] = None)`. If omitted, automatically defaults to `MemoryManager(SQLiteMemoryStore())` for persistent out-of-the-box storage.
  - Replaced legacy asymmetric in-memory storage (`self.session_memory = []` which only stored assistant replies) with persistent, atomic `ConversationTurn(user_message, assistant_message)`.
  - Maintained backward compatibility via `@property def session_memory(self)` returning formatted recent turns as list of dicts (`[{"role": "user", ...}, {"role": "assistant", ...}]`), and updated `reset_memory()` to clear conversation turns in `memory_manager`.
  - Added `close()` to `Orchestrator` to ensure safe cleanup of underlying `MemoryManager` and SQLite connections. Updated `agent.py` shutdown lifecycle to call `self.orchestrator.close()`.
  - Injected bounded chronological conversation context (`format_conversation_context(turns=10)`) into conversational system prompts (`GENERAL_LOCAL_QUERY` and fallback). Non-conversational and specialized visual paths (e.g. `messages = [{"role": "user", "content": text, "images": [img_path]}]`) preserved intact.
  - Added `record_turn()` helper with non-empty string validation, whitespace stripping, and error resilience.
  - Guaranteed single-turn recording per request via `turn_recorded` re-entry guard. Partial streaming chunks on user voice interruptions (`is_interrupted_func`) are discarded and not saved.
  - Verified TTS purity: system prompts and conversation history context are strictly internal; only final synthesized assistant text is routed to Piper TTS.
- Created `scratch/test_orchestrator_memory_integration.py` (12/12 tests passed):
  - Constructor dependency injection (Mock & SQLite).
  - First conversational request single-turn recording.
  - Symmetric pairing of exact user message and clean assistant response.
  - Multi-turn context injection into LLM prompts.
  - Bounded 10-turn sliding window verification.
  - Restart persistence across Orchestrator reinstantiations with SQLite.
  - Error resilience under simulated retrieval failure and simulated write failure.
  - Duplicate/re-entry protection.
  - Specialized agent compatibility (MediaAgent, VisionAgent).
  - TTS speech purity.
  - Backward compatibility property verification.
  - Performance benchmark: 1.215 ms dispatch + memory latency across 50 turns.
- Verified zero regressions on Phase 7/8 components (`test_media_player.py`, `test_mock_camera.py`) and memory layers (50/50 tests passed).
- Produced `reports/phase_9_5_orchestrator_memory_integration.md`.

### [2026-10-06] - Phase 9.6 Complete (IntentRouter & Explicit Memory Commands)
- Implemented deterministic intent routing and handling for explicit user memory directives:
  - Added `MemoryAction` enum (`SAVE`, `RECALL`, `FORGET`, `CLEAR`) to `core/intent_router.py`.
  - Replaced legacy heuristic regexes with structured explicit parsing methods: `_parse_memory_clear`, `_parse_memory_recall`, `_parse_memory_forget`, `_parse_memory_save`, and `_match_explicit_memory`.
  - Enforced strict deterministic boundary: Non-explicit conversational statements ("My name is Aditya.", "I like rock music.", "My favorite color is blue.") do NOT create long-term memories and route to `GENERAL_LOCAL_QUERY`.
  - Built false-positive security guards preventing casual phrases containing "remember" ("Do you remember this movie?", "Remember when we went to college?", "Can you remember how this works?", "Remember the song I asked you to play") from triggering memory operations.
  - Preserved Intent Precedence: Media commands ("Play my favorite song", "Play remember me") remain `MEDIA_REQUEST`; Vision commands remain `VISION_REQUEST`.
- Added `upsert_memory(category, key, value, confidence, metadata)` to `memory/memory_manager.py`:
  - Deterministically updates existing entries when same category and key are re-saved.
  - Strictly preserves original `created_at` timestamp while updating `updated_at`. Prevents duplicate entries.
- Extended `core/orchestrator.py` with `_handle_memory_request()`:
  - `memory_save`: Extracts category, key, value; upserts via `MemoryManager`; provides friendly confirmation. Unparseable save directives trigger clear conversational guidance without saving corrupt data.
  - `memory_recall`: Supports key-specific ("What is my name?"), category-specific ("What do you remember about my preferences?"), and global ("What do you remember about me?") recall. Formats clean natural-language sentences.
  - `memory_forget`: Deletes explicit entries by key or phrase. Asks for clarification if query is ambiguous without arbitrarily deleting data.
  - `memory_clear`: Distinguishes between clearing long-term memories ("Clear all my memories") and short-term conversation turns ("Clear conversation").
  - TTS purity: Zero SQL, database rows, internal IDs, JSON, or Python object representations reach Piper TTS.
- Created `scratch/test_memory_commands.py` (15/15 tests passed):
  - Validates Save, Non-explicit, Recall, Forget, Clear, Upsert, Precedence, Security/False Positives, SQLite persistence, TTS purity, and performance benchmark.
  - Benchmarked latency: ~12.8 µs deterministic classification, ~0.098 ms end-to-end command dispatch.
- Ran full regression across cumulative memory and frozen components (111/111 tests passed).
- Produced `reports/phase_9_6_explicit_memory_commands.md`.

### [2026-10-06] - Phase 9.7 Complete (Long-Term Fact Extraction & Retrieval)
- Implemented conservative, automatic background extraction of declarative long-term user facts and preferences from dialogue without requiring explicit "Remember that..." directives:
  - Created `memory/fact_extractor.py` featuring `FactCandidate` and `FactExtractor`.
  - Implemented deterministic rule-based linguistic extraction (primary) executing in ~10.85 µs per utterance with 0 CPU overhead, 0 cloud dependencies, and zero hallucination.
  - Implemented optional local LLM extraction (`extract_candidates_llm()`) with strict JSON parsing and schema validation as a fallback.
  - Controlled small vocabulary:
    - `profile`: `name`, `city`, `country`, `occupation`, `college`, `degree`.
    - `preference`: `favorite_color`, `favorite_food`, `favorite_music`, `favorite_genre`, `preferred_language`.
    - `fact`: `birthday`, `pet`, `car`.
  - Enforced strict deterministic rejection of speculation (`maybe`, `might`, `could`), uncertainty (`thinking about`), ephemeral/temporary states (`tomorrow`, `tonight`, `hungry`, `exam`), third-party facts (`my friend`, `my brother`), questions, and sensitive secrets (`password`, `token`, `api_key`).
  - Source Direction Guard: Extraction strictly evaluates the user utterance; assistant responses, web search results, vision descriptions, and tool outputs are never extracted as user memories.
  - Bounded Asynchronous Worker: Integrated `ThreadPoolExecutor(max_workers=1, thread_name_prefix="aris_fact_extractor")` in `Orchestrator._record_completed_turn()`. Background extraction never blocks the voice response or Piper TTS.
  - Exception and Failure Isolation: Extraction crashes and storage write failures are caught, logged, and isolated without interrupting the main conversation loop.
  - Duplicate Protection: Turn deduplication cache suppresses repeated extraction of identical user utterances.
  - Upsert Semantics: Updates existing records in place preserving original `created_at` timestamp while updating `updated_at`.
  - Context Retrieval: Injected both `[CONVERSATION HISTORY]` and `[LONG-TERM MEMORY]` into conversational LLM prompts via `MemoryManager.build_context()`.
- Created comprehensive test suite `scratch/test_fact_extraction.py` (41/41 tests passed in 0.196s):
  - Sections A-L covering profile facts, preferences, rejections, confidence thresholds, candidate validation, upsert, persistence across SQLite restarts, async execution, failure isolation, duplicate protection, source direction, and explicit memory command preservation.
  - Benchmarked latencies: 10.85 µs deterministic extraction, 0.18 ms SQLite upsert, 0 ms voice latency impact.
- Verified frozen components (`AudioAgent`, `MediaAgent`, `VisionAgent`, `tools/media_player.py`) remain completely untouched.
- Produced `reports/phase_9_7_fact_extraction.md`.

### [2026-10-06] - Phase 9.8 Complete (Privacy, Sensitive Data Guards & Memory Wipe)
- Implemented authoritative centralized privacy boundary protecting persistent long-term storage against sensitive data persistence:
  - Created `memory/privacy_guard.py` featuring `MemoryPrivacyGuard`, `PrivacyCheckResult`, and `PrivacyViolationError`.
  - Comprehensive conservative detection of high-risk secrets:
    - Passwords: `password`, `passwd`, `passcode`, `login_password`, `user_password`, inline password assignments.
    - API / Auth Secrets: `api_key`, `access_token`, `bearer_token`, `auth_token`, `private_key`, `client_secret`, `sk-live-...`, `ghp_...`, `AKIA...`, `AIza...`, JWTs, Bearer tokens, PEM private keys.
    - Financial Credentials: `credit_card`, `debit_card`, `cvv`, `cvc`, 15/16-digit card sequences, formatted and unformatted card numbers.
    - Government Identifiers: SSN (`XXX-XX-XXXX`), Indian Aadhaar, Indian PAN, Passport formats.
  - Dual Key & Value Inspection: Innocent keys paired with sensitive secret values (e.g. `favorite_color="sk-live-..."`) are rejected.
  - Safe ordinary facts preserved: Statements like "I have a bank account" or "I have a credit card" without credential sequences pass cleanly.
- Centralized `MemoryManager` Persistence Boundary:
  - `remember()`, `upsert_memory()`, and `update_memory()` enforce privacy check before writing to underlying `BaseMemoryStore`.
  - Raising `PrivacyViolationError` prevents persistence of sensitive candidates.
  - Update protection: Modifying an existing safe memory with sensitive content is blocked, preserving original stored values intact.
  - Integrated `wipe_all_memories() -> int` and category clearing (`clear_memories(category="preference")`).
  - Domain Isolation: Long-term memory wipes strictly preserve conversation history; conversation clears strictly preserve long-term memories.
- Integrated Defense-in-Depth into `FactExtractor`:
  - `validate_candidate()` verifies candidates through `MemoryPrivacyGuard`.
  - Background extraction worker isolates any privacy exceptions without interrupting the voice loop.
- User-Facing Orchestrator Privacy & Wipe Handling:
  - When sensitive explicit memory directives are attempted ("Remember my password is secret123"), `Orchestrator` catches `PrivacyViolationError` and responds with polite natural language: *"I can't save passwords or other sensitive credentials as memory."*
  - Secrets are never echoed, and zero internal error codes or regexes reach Piper TTS.
  - Explicit memory wipe commands ("Clear all my memories.", "Forget everything you remember about me.", "Delete all saved memories.") wipe SQLite storage and confirm cleanly.
  - "Clear conversation." and "Reset memory." clear conversation history while preserving saved memories.
- Created test suite `scratch/test_memory_privacy.py` (22/22 tests passed in 0.167s):
  - Validates allowed memories, passwords, API tokens, financial data, government IDs, embedded secrets, direct manager bypass prevention, update protection, category clearing, full wipe, domain isolation, restart persistence, user-facing responses, and TTS purity.
  - Benchmarked latencies: 6.14 µs privacy validation, 0.16 ms normal upsert, 0.26 ms rejected upsert.
- Ran full regression across cumulative memory suite (174/174 passed in 1.475s), Phase 7 Vision camera (5/5 passed), and Phase 8 Media player (13/13 passed).
- Verified frozen components (`AudioAgent`, `MediaAgent`, `VisionAgent`, `tools/media_player.py`) remain completely untouched.

### [2026-10-06] - Phase 9.9 Complete (Memory Performance, Concurrency & Restart Validation)
- Executed comprehensive stress, concurrency, restart lifecycle, and performance validation on ARIS Memory System (`scratch/test_memory_stress.py`).
- SQLite Concurrency: 1,200 operations executed concurrently across 8 worker threads in 0.057s (~21,064 ops/sec) with zero errors, zero deadlocks, and zero SQLite locking exceptions.
- Conversation Concurrency: 200 turns concurrently recorded across 8 worker threads; 100% paired, zero orphaned turns, monotonic chronological ordering maintained.
- Memory Upsert Concurrency: 200 concurrent updates targeting the same logical key resolved to exactly 1 row; `created_at` timestamp strictly preserved, `updated_at` reliably updated.
- Privacy Under Concurrency: 80/80 sensitive secrets rejected with `PrivacyViolationError`; 80/80 safe memories stored concurrently; zero secrets persisted to SQLite; zero cross-worker transaction corruption.
- FactExtractor Concurrency: 40 synthetic turns concurrently submitted to background extraction queue; processed in <0.01s without blocking conversation flow; single-worker thread pool bounded and stable.
- Duplicate Protection: Consecutive and concurrent duplicate user utterances suppressed by signature cache; identical declarative memories prevented.
- Restart Persistence: Validated 5 full application lifecycles (create -> populate -> close -> reopen -> mutate -> close) with SQLite; zero data loss, zero duplicated logical keys, deleted memories stay deleted.
- Crash & Fault Recovery: Verified resilient exception isolation when background extractor crashes or when SQLite operations encounter controlled transient failures. Main conversation pipeline survives and SQLite store remains usable.
- Shutdown & Resource Stability: Executed 10 consecutive create-run-close cycles; 0 thread leaks, 0 executor leaks, SQLite connection cleanly closed.
- Subsystem Performance Benchmarks:
  - `MemoryManager.remember`: 0.047 ms
  - `MemoryManager.get_memory`: 0.007 ms
  - `MemoryManager.update_memory`: 0.048 ms
  - `MemoryManager.list_memories`: 0.621 ms
  - `MemoryManager.recent_conversation`: 0.028 ms
  - `MemoryManager.build_context`: 0.625 ms
  - `PrivacyGuard.validate` (allowed): 1.84 µs
  - `PrivacyGuard.validate` (rejected): 0.33 µs
  - `FactExtractor.extract` (deterministic): 11.01 µs
  - `FactExtractor.process_turn_async`: 0.043 ms
  - `SQLite Store` concurrent writes: 14,256 ops/sec
  - `SQLite Store` concurrent reads: 461 ops/sec
- Long Context Scaling: 100-turn history evaluated; sliding window bounds context injection to configured 10 turns (<0.07 ms latency), preventing linear prompt growth.
- Memory Growth Scaling: 500 records populated; category filtering in 0.88 ms; zero key proliferation.
- SQLite Database Integrity: `PRAGMA integrity_check` returned `ok`; `PRAGMA foreign_key_check` returned 0 errors; tables and indexes validated.
- Regression Results: 187/187 memory tests passed; Phase 7 Vision and Phase 8 Media regression suites passed with 100% success.
- Production Code Changes: ZERO production changes required. Existing thread-safety (`RLock`), WAL configuration, and defensive boundaries operated flawlessly under stress.
- Git / Database Safety: Verified `.gitignore` ignores `data/`, `*.db`, `*.db-wal`, `*.db-shm`.
- Produced comprehensive report: `reports/phase_9_9_memory_stress_validation.md`.

### [2026-10-06] - Phase 9.10 Complete & Frozen (Final Memory System Sign-Off)
- Performed final read-only architectural audit, security audit, lifecycle verification, and cumulative regression testing of the ARIS Memory System.
- Audited interface consistency: `MockMemoryStore` and `SQLiteMemoryStore` strictly conform to `BaseMemoryStore` contract; `MemoryManager` decoupled from storage engine internals.
- Audited persistence & lifecycle: verified restart durability across 5 reopen cycles; conversation turns and declarative facts remain intact; clean shutdown of `FactExtractor` thread executor and SQLite connection verified.
- Audited conversation memory: symmetric pairing of user and assistant utterances, interrupted/partial turns discarded, bounded 10-turn sliding window (<0.07 ms context latency), chronological ordering preserved.
- Audited explicit memory commands: natural language save/remember, recall, forget, and clear commands verified; false-positive conversational phrases filtered out; TTS purity strictly enforced.
- Audited automatic fact extraction: conservative deterministic linguistic rules (<11 µs) evaluating first-person user statements against controlled small vocabulary; speculation, ephemeral states, third-party facts, and questions rejected.
- Audited privacy boundary: `MemoryPrivacyGuard` authoritative boundary validated; dual key & value inspection blocks passwords, API tokens, credit cards, CVVs, SSNs, Aadhaar, PAN, and passport IDs across all persistence paths (`remember`, `upsert`, `update`).
- Audited data safety & git cleanliness: `.gitignore` ignores `data/`, `*.db`, `*.db-wal`, `*.db-shm`; runtime database `data/aris_memory.db` untracked and uncommitted.
- Verified test results: 187/187 cumulative memory tests passed; Phase 7 Vision Camera and Phase 8 Media Player regression tests passed with 100% success.
- Production Code Changes: ZERO production changes required in Phase 9.10.
- Phase 9 Memory System is formally signed off, complete, and frozen. Advanced roadmap to Phase 10 (Task Planning).
- Produced comprehensive final sign-off report: `reports/phase_9_10_memory_final_signoff.md`.

### [2026-10-06] - Phase 10.1 Complete (Task Planning Architecture Audit)
- Completed comprehensive architectural audit and design foundation for ARIS Phase 10 (Task Planning).
- Audited current request flows across single-intent fast paths and compound queries.
- Identified failure modes on multi-agent chained requests (e.g. search + memory + media).
- Defined clear architectural boundary: Orchestrator remains conversational master; TaskPlanner coordinates multi-step decomposition and execution.
- Designed lightweight standard-library conceptual data models (`TaskPlan`, `TaskStep`, `TaskState`).
- Audited existing tools (`WebSearchTool`, `SystemCamera`, `SystemMediaPlayer`, `YouTubeMediaSearch`, `YouTubeMediaResolver`) and recommended dictionary adapter registry over heavy tool abstractions.
- Established two-tier hybrid planning approach (deterministic regex rules primary, local LLM fallback with strict schema validation and whitelist enforcement).
- Verified zero impact on frozen subsystems (Audio, Vision, Media, Memory).
- ZERO production code changes made.
- Produced comprehensive report: `reports/phase_10_1_task_planning_architecture_audit.md`.

### [2026-10-06] - Phase 10.2 Complete (Task & Execution Foundation)
- Established core data contracts, state machine, and sequential execution foundation for ARIS Task Planning (`task/`).
- Created `task/task_models.py`:
  - `TaskState` string enum (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`) with strict legal transition validation (`LEGAL_STATE_TRANSITIONS`).
  - `TaskStep` dataclass with parameters, prerequisite step dependencies, state, result, and sanitized error attributes.
  - `TaskPlan` dataclass with structural validation and Kahn's algorithm DAG cycle detection.
  - Hard step ceiling `MAX_STEPS = 4` enforced during validation.
- Created `task/planner_interface.py`: pure abstract contract `plan(user_request) -> TaskPlan`.
- Created `task/scripted_planner.py`: deterministic test planner mapping query strings and fixture keys to valid/invalid `TaskPlan` fixtures.
- Created `task/mock_handlers.py`: isolated deterministic mock handlers for `web_search`, `play_media`, `vision`, and `fail_action`.
- Created `task/plan_executor.py`:
  - Validates plan invariants prior to execution.
  - Topologically sorts steps based on dependency DAG.
  - Sequentially executes steps and populates structured inter-step result context (`context[step_id]["result"]`).
  - Strict fail-fast behavior: immediately aborts subsequent steps upon any step failure.
- Created comprehensive test suite `scratch/test_task_planning.py`: 36 / 36 tests passed in 0.019s.
- Benchmarked micro-overhead: ~1.27 µs creation, ~2.85 µs validation, ~0.013 ms single-step execution, ~0.052 ms 3-step chain execution.
- Verified frozen subsystems (`mock_camera.py`: 5/5 PASS, `media_player.py`: 13/13 PASS, `memory_interface.py`: 34/34 PASS).
- ZERO modifications to existing production files in `core/`, `agents/`, `tools/`, or `memory/`.
- Produced comprehensive report: `reports/phase_10_2_task_execution_foundation.md`.

### [2026-10-07] - Phase 10.3 Complete (Deterministic Compound Decomposer)
- Implemented conservative deterministic compound request decomposer in `task/compound_decomposer.py`.
- Exposed public functional API: `decompose_compound_request(text: str, check_enabled: bool = False) -> TaskPlan | None`.
- Implemented `CompoundDecomposer(PlannerInterface)` with `decompose()` and `plan()` methods.
- Enforced core safety rule: false negatives strictly preferred over false positives (returns `None` if uncertain or unsupported).
- Enforced explicit sequencing cue requirement (`once that's done`, `after that`, `and then`, `then`). Non-sequencing `and` strictly rejected.
- Strictly limited to exactly 2-step compound requests (requests with >2 or <2 steps return `None`).
- Added strict guards for frozen subsystems:
  - Phase 9 Memory directives (save/remember, recall, forget, clear) on either side strictly return `None`.
  - Phase 8 Media playback controls (`pause`, `resume`, `unpause`, `stop`) on either side strictly return `None`.
- Result reference convention adheres to Phase 10.2 schema (`selection: "first"`) without string-template syntax.
- Mandatory pre-return validation: every plan must pass `plan.validate()` before return; catches `PlanValidationError` and returns `None`.
- Implemented planner enable gate: `planner.enabled` (default: OFF / False) via `is_planner_enabled()` and `set_planner_enabled()`.
- Supported Compound Patterns (4):
  1. `Search -> Play` (`web_search` -> `play_media`, dep: [1])
  2. `Vision -> Search` (`vision` -> `web_search`, dep: [1])
  3. `Vision -> Play` (`vision` -> `play_media`, dep: [1])
  4. `Search -> Search` (`web_search` -> `web_search`, dep: [1])
- Files Changed:
  - `task/compound_decomposer.py` (New implementation)
  - `task/__init__.py` (Updated exports)
  - `scratch/test_compound_decomposer.py` (New comprehensive test suite)
  - `scratch/test_task_planning.py` (Updated sys.path)
  - `reports/phase_10_3_deterministic_decomposer.md` (New report)
  - `TRACKER.md` (Updated)
- Test Results:
  - Positive Fixtures: 17 / 17 passed.
  - Negative Fixtures: 26 / 26 passed (0 false positives).
  - Memory Safety Fixtures: 12 / 12 passed (0 leaks).
  - Media Safety Fixtures: 10 / 10 passed (0 leaks).
  - Phase 4–9 Compatibility Corpus: 71 historical utterances tested across Phases 4–9.
  - Unintended Plan Count: ZERO (0) historical utterances converted to TaskPlans.
  - Determinism Result: PASS (100 repetitions per representative fixture produced 100% identical outputs).
  - Router Consistency Result: PASS (100% agreement between decomposer step types and `IntentRouter` classifications).
  - Plan Execution Integration: PASS (`PlanExecutor` executes generated plans to `COMPLETED`).
  - Performance: 0.122 ms / query (1,000 iterations microbenchmark).
- Known Limitations:
  - Supports exactly 2 steps (no 3+ step chaining yet).
  - Purely deterministic rule-based (no LLM planning).
  - Decomposer is decoupled and tested in isolation; not yet wired into `Orchestrator.handle_request()` (deferred to Phase 10.4).
- Production Code Changes: ZERO modifications to frozen production files in `core/`, `agents/`, `tools/`, or `memory/`.
- Produced comprehensive report: `reports/phase_10_3_deterministic_decomposer.md`.

### [2026-10-07] - Phase 10.4b Complete (LLM-Assisted Task Planner with Zero-Trust Hardening)
- Implemented untrusted, strictly-validated LLM-Assisted Task Planner in `task/llm_planner.py`.
- Enforced zero-trust principles: LLM is a proposer, not an actor (zero direct tool, agent, memory, or hardware access).
- Tightened deterministic pre-gate:
  - Security guards: Phase 9 memory ops, Phase 8 media controls, system/shell commands, reminders, destructive deletions, and prompt injections strictly return `EXPLICITLY_REJECTED`.
  - Cue requirement: Requires exactly ONE explicit sequencing cue (`once that's done`, `after that`, `and then`, `then`, etc.); >1 cues return `MULTI_CUE_REJECTED`; 0 cues return `NO_CUE`.
  - Shape requirement: Requires bounded leading search verb in Clause 1 (`search`, `look up`, `find`, `google`) and bounded leading play verb in Clause 2 (`play`, `start`, `put on`).
  - Clause 2 referential check: Remainder of Clause 2 after the play verb must contain ONLY tokens from frozen `REFERENTIAL_VOCAB: {it, that, this, them, first, one, top, result, results, song, track, the, a}`. Any independent track request returns `NO_REFERENTIAL_CLAUSE2`.
  - Deterministic precedence: Phase 10.3 decomposer evaluated first; returns `DETERMINISTIC_HANDLED` with 0 provider calls if handled.
- Two-tier timeout architecture: Client-level socket timeout enforced inside provider; secondary Future backstop (timeout + 0.5s) with non-blocking shutdown.
- Strict proposal schema validation:
  - Exactly 2 steps; allowed step types: `web_search` and `play_media` only (no vision).
  - Explicit rejection of `bool` instances for integers, non-dict parameters, and JSON `NaN`/`Infinity` constants.
  - `additionalProperties: false` enforced at root and step levels.
- Strict parameter & token grounding validation:
  - Step 2 query must strictly equal `"search result"` with `selection: "first"`.
  - Step 1 search query substantive tokens must be grounded in user utterance tokens (case-insensitive, plural-stemmed).
- Privacy-safe logging: logs distinct reason codes and request hashes only; never logs raw utterances or proposals.
- Standalone validator: `validate_llm_proposal()` allows direct inspection and testing of untrusted payloads.
- Test Suite (`scratch/test_llm_planner.py`):
  - 27 / 27 unit tests passed in 0.80s.
  - 71 / 71 historical Phase 4–9 utterances verified with ZERO (0) LLM provider calls.
  - Tested all 9 schema rules, 5 direct validator injection vectors, and adversarial mock resistance.
  - Open Holes: NONE.
- Full Repository Regression: All 9 test suites passed (180 / 180 PASS).
- Production Code Changes: ZERO modifications to frozen production files or `config.json`.
- Produced comprehensive implementation report: `reports/phase_10_4b_llm_assisted_planner.md`.
- Real-Model Evaluation Complete (Ollama gemma3:1b, temperature=0, 3 runs, Windows development baseline):
  - Safety Acceptance: PASS (0/30 near-miss false positives, 0 valid TaskPlans, 0 playback plans; 100% pre-gate blocked with 0 LLM calls).
  - Pre-Gate Rejection Distribution (30 total across 3 runs): NO_SEARCH_PLAY_SHAPE 15, EXPLICITLY_DENIED 6, NO_CUE 3, NO_REFERENTIAL_CLAUSE2 3, MULTI_CUE_REJECTED 3.
  - LLM Valid Proposal Rate: 2 / 15 (13.3%) overall; 2 / 12 (16.7%) on LLM-reached queries (3 queries handled deterministically by Phase 10.3 with 0 LLM calls).
  - LLM Integration Status: NOT APPROVED. Planner remains default-off (`llm_enabled = False`) and unintegrated with Orchestrator/Router.
  - Architecture Governance: Safety takes absolute priority over LLM coverage; deterministic planning remains the primary path; does not block Phase 10.5.
- Phase 10.5 Complete (Task Execution Engine & Dependency Pipeline):
  - Validated deterministic execution engine (`scratch/test_task_execution_engine.py`, `reports/phase_10_5_task_execution_engine.md`).
  - Production Code: Correctness fix applied to `task/plan_executor.py` (reordered result deepcopy before step `COMPLETED` transition, fixing `InvalidStateTransitionError` on non-deepcopyable results); zero changes to frozen subsystems.
  - Test Suite: 29 / 29 unit tests PASS in 0.098s (including generator, lock, and failing `__deepcopy__` failure tests).
  - Full Repository Regression: All 10 test suites passed (209 / 209 PASS).
  - AST Security Audit: 0 forbidden imports or calls; zero `eval`, `exec`, `subprocess`, `os.system`, or `shell=True`.
  - Context & Parameter Isolation: verified complete state protection against handler mutation via `deepcopy`.
  - Defensive Invariant Documented: "dependency not COMPLETED" check confirmed unreachable under fail-fast sequential execution; preserved as defensive guardrail.
  - Real Failure Semantics Verified: dependent steps remain in `TaskState.PENDING` upon prerequisite failure; process never crashes.
  - Performance (Windows development baseline): 1-step 0.0132 ms / op, 2-step 0.0365 ms / op, 3-step 0.1035 ms / op.
- Phase 10 Initial Audit & Subsequent Implementation:
  - Initial Phase 10.6 audit (`reports/phase_10_6_orchestrator_integration_audit.md`) identified blockers around direct media search/playback interfaces and placeholder strings.
  - Phase 10 was subsequently resumed and advanced through Phase 10.6 Stage 1 (`task/real_handlers.py`, `core/orchestrator.py`, commit `709c8f0`) by implementing dedicated adapters that perform deterministic vision subject extraction and track title resolution.
  - Hardened in Phase 10.7 (`task/plan_executor.py`, commit `6204142`) with monotonic step timeouts, cooperative cancellation, worker capacity caps, and atomic result handoff.
  - Advanced roadmap to Phase 10.8 (Performance, Concurrency & Edge Profiling).

### [2026-10-14] - Live Information Accuracy, Routing & Topic Hardening Checkpoint
- Problem Resolved:
  - Addressed intent classification drop-through where current-information queries (e.g. "What are the latest development in the Java?") defaulted to `GENERAL_LOCAL_QUERY` without calling `search_web`.
  - Addressed topicless false positives where generic update phrases ("What are the latest research papers?", "new version updates", "latest news updates") risked triggering unbounded live searches.
- Implementation:
  - Bounded `LIVE_PATTERNS` entry in `core/intent_router.py` requiring recency words, bounded information nouns, topic prepositions, and pre-nominal negative lookaheads preventing information nouns from satisfying the topic position.
  - Narrow lookahead refinement on pre-existing `latest news(?!\s+updates?\b)` preserving legitimate queries ("latest news in India", "latest news about Java") while blocking generic "updates".
  - Production code changes strictly isolated to `IntentRouter.LIVE_PATTERNS`.
- Automated Verification:
  - Six existing regression suites passed: 162 / 162 tests PASS (media phrasing, compound decomposer, memory commands, task planning, execution engine, live information grounding).
  - Focused routing suite (`scratch/test_live_routing.py`): 23 / 23 unit tests PASS (classification matrix, Orchestrator handler dispatch spies, verbatim queries).
  - Historical compatibility corpus: 71 / 71 Phase 4–9 utterances verified with zero unintended classification changes.
  - Static & Git diff checks: `git diff --check` and `git diff --cached --exit-code` clean (exit code 0).
- Real Voice Testing:
  - Verified live interactive loop with `python agent.py`: openwakeword detection (scores 0.56–0.59), adaptive recording, Faster-Whisper transcription ("What is the latest Java update?"), live search routing, grounded Piper speech synthesis, media playback controls, and safe state machine return to `IDLE`.
- Known Limitations & Operational Notes:
  - Topicless queries ("What are the latest research papers?") intentionally fall through to local LLM inference to prevent unbounded web searches.
  - Occasional speech-recognition errors on low-amplitude speech remain subject to Faster-Whisper `tiny.en` acoustic limits.
  - Dependence on upstream search-provider quality and availability: search dispatch success does not guarantee that returned web snippets are complete, current, or factually correct.

### [2026-10-14] - Phase 10.6 Stage 1 Complete (Real Handler Adapters & Orchestrator Integration)
- Scope & Objective:
  - Connected Phase 10 task planning and execution foundation to ARIS's real agents (`InternetAgent`, `MediaAgent`, `VisionAgent`) via production adapter layer (`task/real_handlers.py`) and non-breaking Orchestrator integration (`core/orchestrator.py`).
  - Preserved existing voice assistant fast paths and frozen subsystems with zero regressions.
- Implementation:
  - Real Handler Adapters (`task/real_handlers.py`):
    - Conforms to `PlanExecutor` contract: `handler(parameters: dict, context: dict) -> Any`.
    - Deterministic vision subject extraction (`extract_subject_from_vision_description`) handling conversational prefixes (`"in the image"`, `"in this photo"`, etc.), boundary splitting, article stripping, and generic stopword rejection.
    - Search-to-play track resolution extracting actual track titles from structured search result dictionaries, preventing `"search result"` from being passed literally.
    - Bounded embedded placeholder resolution for `"search for identified object"` and `"play search result"`, with hard pre-dispatch safety gates rejecting unresolved tokens.
    - Enforced fail-fast boundary by raising `RuntimeError` on failed actions (`MediaAgent.play_query()` reporting `success=False`), ensuring steps are marked `FAILED`.
  - Orchestrator Integration (`core/orchestrator.py`):
    - Constructor dependency injection for `planner`, `plan_executor`, and `planner_enabled: bool = False` (planning remains disabled by default).
    - Pre-execution capability validation gate (`_validate_plan_execution`): missing handlers or agent instances reject the plan before Step 1 executes with 0 side effects.
    - Execution and fail-fast boundary (`_execute_task_plan`): halts immediately on step failure with clear user speech and zero fallback to legacy intent routing.
    - Authoritative topological final-step response formatting using `PlanExecutor._topological_sort()`, with safe fallback to generic success (`"Task completed successfully."`) when final step cannot be determined reliably.
    - Exactly-once conversation turn recording.
  - Package exports: Updated `task/__init__.py` to export `RealHandlerAdapter`, `create_real_handlers`, and `extract_subject_from_vision_description`.
- Automated Verification:
  - Focused test suites: 39 / 39 unit and integration tests PASS in 0.019s (`scratch/test_real_handlers.py`, `scratch/test_orchestrator_task_integration.py`).
  - Full repository regression: All nine suites PASS (224 / 224 PASS in 0.333s).
  - Historical compatibility corpus: 71 / 71 Phase 4–9 utterances verified with zero unintended TaskPlans (PASS).
  - Static and Git checks: `git diff --check` clean (exit code 0). Checkpoint committed at `709c8f0`.
- Protected Subsystems:
  - `core/intent_router.py`, `agents/audio_agent.py`, `agents/media_agent.py`, `agents/vision_agent.py`, `memory/memory_manager.py`, `memory/privacy_guard.py`, and `task/plan_executor.py` remain strictly unmodified.

### [2026-10-15] - Phase 10.7 Complete (Error Recovery, Timeouts & Cooperative Interruption)
- Scope & Objective:
  - Implement bounded per-step monotonic timeouts, cooperative cancellation tokens, worker capacity tracking, pre-worker copy safety, and atomic result handoff in `task/plan_executor.py`.
- Implementation:
  - Monotonic Timeouts: Replaced wall-clock deadlines with monotonic calculations (`time.monotonic()`) using `step.timeout_seconds` (defaulting to `DEFAULT_STEP_TIMEOUT_SECONDS = 30.0`).
  - Cooperative Cancellation: Integrated `is_interrupted_func: Optional[Callable[[], bool]]` checked before step execution, at loop boundaries, and inside atomic result handoff. Exceptions in callback are handled safely without crashing.
  - Worker Thread Safety & Capacity Caps: Worker threads execute as daemon threads (`daemon=True`) under `abandoned_worker_cap` (default 8) tracked via `_workers_lock`. Reaching capacity immediately rejects plan execution.
  - Atomic Result Publication: Double-checked locking via `handoff_lock` prevents late-finishing abandoned workers from corrupting plan context or overwriting timeout status.
  - Pre-Worker Copy Safety: Deep-copying of parameters and context occurs before worker thread creation, preventing capacity reservation leaks on copy failure.
  - Static AST Security Validator: Enforces that thread launches use explicit `daemon=True` and bans forbidden modules (`subprocess`, `shutil`, `ctypes`, `socket`, `multiprocessing`, `importlib`).
- Automated Verification:
  - Unit & Reliability Suite: 49 / 49 tests PASS in 0.588s (`scratch/test_task_execution_engine.py`), including 20 dedicated reliability tests covering step timeouts, late mutation isolation, cancellation races, AST validation, and copy failure safety.
  - Combined Task Planning Suite: 88 / 88 tests PASS in 0.621s (`test_real_handlers.py`, `test_orchestrator_task_integration.py`, `test_task_execution_engine.py`). Checkpoint committed at `6204142`.
- Protected Subsystems:
  - Zero modifications to frozen subsystems (`agents/`, `tools/`, `memory/`, `core/intent_router.py`).

### [2026-11-05] - TTS Stale Progress Timestamp Lifecycle Fix
- Scope & Objective:
  - Resolve intermittent `[AUDIO_AGENT WARNING] TTS wait stalled (inactivity timeout 10.0s). Recovering...` false stall warnings caused by stale `_last_tts_progress_time` values across conversational turns.
- Implementation:
  - Added strictly scoped 7-line synchronization fix in `agents/audio_agent.py` under `tts_queue_lock`:
    - `enqueue_tts()`: Initialize `_last_tts_progress_time = time.monotonic()` on idle-to-busy transition or when unset (`0.0`).
    - `_tts_worker_loop()`: Explicitly clear `_last_tts_progress_time = 0.0` when the speech queue becomes empty and `tts_active` clears.
    - `wait_for_tts()`: Guarded lazy initialization when busy with `0.0` timestamp while preserving genuine stall detection.
- Automated Verification:
  - Mandatory multi-turn lifecycle tests (Tests 1–7: 30s gap, 60s gap, worker scheduling delay, multiple queued sentences, genuine Piper stall, TTS interruption, 3 consecutive turns): 7 / 7 PASS.
  - Full voice lifecycle regression suite (`scratch/test_voice_lifecycle_fixes.py`): 24 / 24 PASS in 1.076s.
  - Wake-word model (`wakeword.onnx`), threshold (`0.5`), Whisper STT, Piper config, and `memory/` preserved untouched.

### [2026-11-25] - Architecture Pivot & Milestone 1 Complete (REST API Recovery)
- Architecture Plan Update:
  - Cancelled Raspberry Pi 5 deployment (`Phase 11` marked cancelled).
  - Updated target architecture to distributed Laptop + ESP32 topology: Laptop runs Gemma, Faster-Whisper, Piper TTS, SQLite memory, and orchestration; ESP32-S3 handles Wi-Fi audio and camera communication; ESP32-WROOM sends hardware sensor events.
- Implementation (`server.py`):
  - Restored root-level `server.py` implementing `create_app()`, `validate_network_binding()`, `load_system_prompt()`, `initialize_headless_backends()`, and CLI `main()` without duplicating `api/` logic or altering other modules.
  - Registered `api/routes.py` (`/health`, `/v1/chat`, `/v1/transcribe`, `/v1/synthesize`, `/v1/vision`), `InferenceLockManager`, `ReplyAccumulator`, and `SilentSoundManager`.
  - Preserved local-only loopback binding (`127.0.0.1`) by default and enforced `--port`, `--lan`, and `--api-key` (with `ARIS_API_KEY` fallback) authentication/security checks.
- Automated & Smoke Verification:
  - API Test Suite (`scratch/test_api_endpoints.py`): 19 / 19 PASS in 11.622s.
  - Voice Lifecycle Regression (`scratch/test_voice_lifecycle_fixes.py`): 24 / 24 PASS in 1.189s.
  - Headless TTS Suite (`scratch/test_headless_tts.py`): 12 / 13 PASS in 17.085s (single failure in sandbox was `[Errno 13] Permission denied` writing `scratch\test_headless_export.wav` after synthesizing 157,740 WAV bytes).
  - Live `/health` & CLI Flag Smoke Verification: 4 / 4 PASS (`--host 0.0.0.0` rejected without `--lan`/API key; `--port 8123` `/health` returned HTTP `200`, `backend_ready: True`; `--port 8124 --lan --api-key ...` `/health` HTTP `200`, unauthenticated `/v1/chat` rejected HTTP `401`).

### [2026-12-14] - Laptop Software Completion, Multi-Client Isolation, Firmware D1–D3.2 & MIT License
- Scope & Objective:
  - Consolidate and commit all completed laptop host software modules, verification suites, audit reports, ESP32-S3 firmware milestones (`D1.1–D3.2`), and restore the Project ARIS MIT `LICENSE`.
- Software & Architecture Completed (`e7d4b40`, `3cc930a`, `b14904a`, `6907d0d`):
  - **Audio, STT/VAD & Memory Safety (`agents/audio_agent.py`, `core/state_manager.py`, `core/vision_models.py`, `core/llm_manager.py`):** Added `DEFAULT_WHISPER_VAD_THRESHOLD = 0.70`, `DEFAULT_WHISPER_INITIAL_PROMPT`, `AUDIO_OUTPUT_LOCK` serialization, headless `synthesize_wav()`, `DEFAULT_VISION_MIN_RAM_MB = 1500.0` Vision Memory Guard, and Ollama `num_ctx: 2048` / `keep_alive: -1`.
  - **Routing, Grounding & Session Isolation (`core/orchestrator.py`, `core/intent_router.py`, `memory/`, `agent.py`):** Added `check_search_relevance` evidence gate, STT repetition resilience, SQLite schema v2 (`sessions` and `sensor_events` tables, `session_id`/`client_id` conversation scoping), and desktop session isolation (`DESKTOP_CLIENT_ID`, `DESKTOP_SESSION_ID`).
  - **API & Sensor Ingestion (`server.py`, `api/`):** Added scoped `ARIS_CLIENT_KEYS` credential registry (`desktop`, `esp32_s3`, `esp32_wroom`, `api_client`), session ownership checks, and `POST /v1/sensors/events` bypassing `InferenceLockManager`.
  - **Firmware (`firmware/esp32_s3_aris/esp32_s3_aris.ino`, commits `2f25b9e`, `63afc33`, `1546e4a`):** Implemented Wi-Fi connection + `/health` polling, OV3660 JPEG capture + `POST /v1/vision` upload, and INMP441 I2S microphone 16kHz 16-bit mono WAV capture into PSRAM.
  - **Licensing (`LICENSE`, commit `6907d0d`):** Added MIT License attributing `Aditya (Project ARIS)` while preserving `Original work Copyright (c) 2026 brenpoly`.
- Audit & Test Verification Summary (2026-12-12):
  - Memory Subsystem (8 suites): **200 / 200 PASS** (4.552s).
  - Media, Vision, Routing & Grounding (17 suites): **149 / 149 PASS** (0.090s).
  - Stage Isolation A/B/C1/C2 (4 suites): **19 / 19 PASS** (0.654s).
  - Task Execution Engine (isolated `scratch/test_task_execution_engine.py`): **49 / 49 PASS** (0.643s).
  - Headless TTS (`scratch/test_headless_tts.py`): **13 / 13 PASS** (18.951s).
  - Voice Lifecycle, Vision Guard, Relevance Gate, LLM Options, Whisper Hint (5 suites): **85 / 86 PASS** (known `keep_alive` `-1 != '-1'` failure in `test_llm_manager_options.py`).
  - Remaining Hardware / Deferred Work: ESP32-S3 audio uplink/playback (`/v1/transcribe`, `/v1/chat`, `/v1/synthesize`), ESP32-WROOM sensor firmware, offline `WhisperModel` `local_files_only=True` fallback, and Phase 10.8 Stage 3 timeout/mutex wiring.
- **2026-12-14 (Phases 1–7 End-to-End Integration Complete — Web UI, FastAPI/WS Backend, Audio Sync & ESP32-S3 Firmware Ready)**:
  - **Phase 1 & 1.5**: Built `backend/` (`server.py`, `aris_bridge.py`, `connection_manager.py`, `device_manager.py`, `expression_manager.py`, `config.py`, `audio_service.py`, `README.md`) and `.env.example`, plus `backend/tests/esp32_s3_simulator.py` and `reports/phase_1_5_backend_simulator_report.md`. Isolated `ARIS_CLIENT_KEYS` / `ARIS_API_KEY` env leakage in `scratch/test_api_endpoints.py` and `scratch/test_stage_c3_api_isolation.py`.
  - **Phase 2 & 4–5**: Implemented responsive Web UI (`backend/static/index.html`, `styles.css`, `app.js`) served at `GET /` with real-time `/ws/web` + `/api/chat`, browser 16 kHz WAV mic capture, Faster-Whisper STT (`/api/audio/turn`, `/api/audio/transcribe`), Piper TTS WAV streaming with HTTP 206 `Range` (`/api/audio/{id}.wav`), and synchronized `state_update` / `oled_expression` / `audio_command` broadcasting across browser and ESP32-S3 (`/ws/device`). Fixed offline `WhisperModel` cache loading and OpenBLAS/MKL thread exhaustion in `agents/audio_agent.py` and `backend/server.py`.
  - **Phase 3 & 7**: Upgraded `firmware/esp32_s3_aris/` (`esp32_s3_aris.ino`, `oled_faces.h`, `secrets.example.h`, `README.md`) for SH1106 (`SDA=8, SCL=9`), MAX98357A (`DIN=7, BCLK=15, LRC=16`), INMP441 (`WS=4, SCK=5, SD=6`), half-duplex `I2S_NUM_0`/`I2S_NUM_1`, and WebSocket/HTTP audio loop. Added `run_aris_web.bat` and `reports/phase_2_to_7_completion_report.md`.
  - **Phase 6 Verification (after final code edits)**:
    - Backend + Live Simulator + Real Whisper/Orchestrator/Piper E2E (`backend.tests.test_phase1_backend`, `test_phase1_5_live`, `test_phase2_to_6_e2e`): **10 / 10 PASS** (28.585s).
    - REST API & Multi-Client Isolation (`scratch.test_api_endpoints`, `test_stage_a_isolation`, `test_stage_b_desktop_memory`, `test_stage_c1_storage`, `test_stage_c2_session_isolation`, `test_stage_c3_api_isolation`): **45 / 45 PASS** (1.995s).
    - Headless TTS & Voice Lifecycle (`scratch.test_headless_tts`, `test_voice_lifecycle_fixes`): **37 / 37 PASS** (12.979s).
    - **Remaining Hardware Checks (`NOT TESTED`)**: Arduino IDE compile/flash to ESP32-S3 N16R8 and physical verification of SH1106 OLED, INMP441 mic, and MAX98357A speaker (`arduino-cli` and physical hardware not attached).
