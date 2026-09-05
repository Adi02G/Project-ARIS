# PROJECT ARIS — DEVELOPMENT TRACKER

> **ARIS**: Artificial Responsive Intelligence System  
> **Philosophy**: Local by Default, Internet When Necessary  
> **Target Hardware**: Raspberry Pi 5 (Development: PC/Laptop)  
> **Specification Reference**: Master Project Specification v1.0  

---

## 1. Project Status Overview

> **Automation Protocol**: This file is maintained automatically by the assistant. Every step, command execution, test result, code change, and phase progression will immediately be logged and updated here as the single source of truth.

| Attribute | Status / Value |
| :--- | :--- |
| **Current Phase** | **Phase 3 — Safe Modularization** |
| **Overall Progress** | `[~] In Progress (Phase 2 Completed -> Entering Phase 3)` |
| **Current Step** | Step 3.1 — Planning modular directory structure (`core/`, `agents/`, `tools/`, `memory/`) |
| **Next Action** | Safely extract `core/state_manager.py` (UI face states and audio feedback) with regression test |
| **Active Blockers** | None |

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

- [ ] **Phase 3: Safe Modularization**
  - [ ] Create core directory structure (`core/`, `agents/`, `tools/`, `memory/`, `models/`)
  - [ ] Extract `core/state_manager.py` (UI face states and sounds)
  - [ ] Extract `core/llm_manager.py` (Ollama / local backend abstraction)
  - [ ] Extract `core/orchestrator.py` (Central dispatch)
  - [ ] Slim down `agent.py` to pure entrypoint lifecycle loop
  - [ ] Regression test after each extraction

- [ ] **Phase 4: Internet Bridge**
  - [ ] Implement network connectivity checker (`agents/internet_agent.py`)
  - [ ] Add explicit offline detection and graceful fallback
  - [ ] Decouple web search into standalone tool (`tools/web_search.py`)
  - [ ] Ensure offline queries never trigger network calls

- [ ] **Phase 5: Intent Routing**
  - [ ] Create `core/intent_router.py`
  - [ ] Implement deterministic classification (offline query vs web search vs vision vs media)
  - [ ] Support local LLM-assisted fallback classification

- [ ] **Phase 6: Audio Agent**
  - [ ] Create `agents/audio_agent.py`
  - [ ] In-memory audio processing (minimize disk I/O)
  - [ ] Clean abstraction for STT and Piper TTS
  - [ ] Validate audio input/output devices

- [ ] **Phase 7: Vision Agent**
  - [ ] Create `agents/vision_agent.py`
  - [ ] Camera capture pipeline (OpenCV / Pi Camera)
  - [ ] Local vision model integration (`moondream`)
  - [ ] Voice-triggered vision queries ("What am I holding?", "Describe the scene")

- [ ] **Phase 8: Media Agent**
  - [ ] Create `agents/media_agent.py`
  - [ ] Integrate media lookup & `yt-dlp` streaming/playback
  - [ ] Voice controls (play, pause, stop, resume)

- [ ] **Phase 9: Memory System**
  - [ ] Create `memory/memory_manager.py`
  - [ ] Implement short-term session conversation buffer
  - [ ] Implement structured long-term memory (`long_term_memory.json`)
  - [ ] Add explicit memory retention/retrieval triggers

- [ ] **Phase 10: Task Planning**
  - [ ] Create `core/task_planner.py`
  - [ ] Deconstruct multi-step queries into tool execution plans
  - [ ] Error recovery and fallback handling

- [ ] **Phase 11: Raspberry Pi 5 Deployment & Optimization**
  - [ ] OS and hardware peripheral configuration on Pi 5
  - [ ] CPU and RAM profiling (Ollama + Moondream + Piper concurrency)
  - [ ] End-to-end testing in headless and desktop modes

---

## 3. Component Verification Matrix

| Component | Target Engine / Library | Base Repo File | Current Status | Notes |
| :--- | :--- | :--- | :---: | :--- |
| **Wake Word** | `openwakeword` (`wakeword.onnx`) | `agent.py` | `[x]` | Loaded and verified with `openwakeword` ONNX models |
| **Mic Input** | `sounddevice`, `scipy` | `agent.py` | `[x]` | Hardware Intel Smart Sound array verified & tested |
| **Speech-to-Text** | `faster-whisper` (`tiny.en`) | `agent.py` | `[x]` | Verified audio transcription with en detection |
| **Local LLM** | Ollama (`gemma3:1b`) | `agent.py`, `config.json` | `[x]` | Pulled and verified offline local inference |
| **Vision Model** | `moondream` (Ollama) | `agent.py`, `config.json` | `[x]` | Pulled & verified with live webcam image analysis |
| **Text-to-Speech** | `piper` (`en_GB-semaine-medium`) | `agent.py`, `config.json` | `[x]` | Synthesized speech & played via sounddevice |
| **Face Animation** | Tkinter + PIL (`faces/`) | `faces/`, `agent.py` | `[x]` | All 7 face states verified and animated |
| **Sound Effects** | WAV playback | `sounds/`, `agent.py` | `[x]` | Greeting, thinking, ack sound files verified |
| **Web Search** | `duckduckgo-search` | `agent.py` | `[x]` | Available in venv |
| **Memory** | JSON / Dictionary | `config.json` | `[x]` | `chat_memory: true` session & persistent tested |

---

## 4. Known Issues & Technical Notes

| Date | Item / Issue | Impact | Status | Resolution |
| :--- | :--- | :--- | :---: | :--- |
| 2026-09-04 | whisper.cpp binary missing | STT blocked | Resolved | Added graceful fallback to in-memory `faster-whisper` |
| 2026-09-04 | rpicam-still on PC | Camera error on non-Pi | Resolved | Added OpenCV fallback for PC while keeping Pi cam |
| 2026-09-04 | piper binary missing on PC | TTS blocked | Resolved | Downloaded model & linked piper.exe into `./piper/` |
| 2026-09-04 | select.select on sys.stdin | WinError 10093 on Windows | Resolved | Guarded with `sys.platform != "win32"` & `msvcrt` |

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
