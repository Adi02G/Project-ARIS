# Project ARIS 🤖

**Artificial Responsive Intelligence System — Offline-First Multimodal AI Assistant & Distributed Host**

![Python](https://img.shields.io/badge/Python-3.13-blue) ![Platform](https://img.shields.io/badge/Platform-Windows%20%2F%20Linux%20%2B%20ESP32-red) ![License](https://img.shields.io/badge/License-MIT-green)

**ARIS** (**A**rtificial **R**esponsive **I**ntelligence **S**ystem) is an offline-first, multimodal AI assistant built around the philosophy **"Local by Default, Internet When Necessary."** ARIS runs core conversation, speech recognition, vision analysis, text-to-speech, persistent memory, and media control locally on a laptop host, while selectively reaching out to the internet for live information or streaming media, and exposing a headless FastAPI server for ESP32 physical clients over Wi-Fi.

---

## ✨ Architecture & Features

### 1. Dual-Mode Host Runtime (`agent.py` & `server.py`)
* **Desktop Interactive Mode ([`agent.py`](agent.py)):** Fullscreen Tkinter animated face GUI (`800x480` across 7 states), OpenWakeWord hands-free activation (`./wakeword.onnx`), adaptive VAD & Push-to-Talk recording, PortAudio audio serialization (`AUDIO_OUTPUT_LOCK`), and local webcam capture.
* **Headless API Server Mode ([`server.py`](server.py) & [`api/`](api/)):** Standalone FastAPI + Uvicorn server exposing ARIS capabilities to Wi-Fi physical clients (ESP32-S3 / ESP32-WROOM) with zero GUI or laptop speaker playback (`ReplyAccumulator` + `SilentSoundManager`).

### 2. Core AI & Multimodal Subsystems
* **Local LLM Inference ([`core/llm_manager.py`](core/llm_manager.py)):** Powered by **Ollama** (`gemma3:1b` with `num_ctx: 2048`, `keep_alive: -1`).
* **Speech-to-Text ([`agents/audio_agent.py`](agents/audio_agent.py)):** **Faster-Whisper** (`tiny.en`, `int8` CPU, `vad_threshold=0.70`, `initial_prompt` domain hinting) with `whisper.cpp` fallback.
* **Neural Text-to-Speech ([`agents/audio_agent.py`](agents/audio_agent.py)):** **Piper TTS** (`piper/en_GB-semaine-medium.onnx`) for both local speaker streaming and headless WAV byte synthesis (`synthesize_wav()`).
* **Multimodal Vision & OCR ([`agents/vision_agent.py`](agents/vision_agent.py), [`core/vision_models.py`](core/vision_models.py), [`core/ocr.py`](core/ocr.py)):** Camera capture (`SystemCamera` via OpenCV / `rpicam-still`), **Moondream** via Ollama protected by a `1500.0 MB` physical RAM safety guard (`DEFAULT_VISION_MIN_RAM_MB`), and **Tesseract OCR**.
* **Intent Routing & Web Search ([`core/intent_router.py`](core/intent_router.py), [`agents/internet_agent.py`](agents/internet_agent.py), [`tools/web_search.py`](tools/web_search.py)):** Deterministic regex routing with local LLM fallback, socket-based offline detection, **Tavily AI Search** (primary) with **Brave Search** and keyless **`ddgs`** fallbacks, plus a deterministic evidence relevance gate (`check_search_relevance`).
* **Voice-Controlled Media ([`agents/media_agent.py`](agents/media_agent.py), [`tools/media_player.py`](tools/media_player.py)):** Native **LibVLC** (`python-vlc`) playback isolated from `sounddevice`, paired with decoupled YouTube search and audio-only stream resolution (`yt-dlp`, zero disk downloads).
* **Persistent Memory & Privacy Guard ([`memory/`](memory/)):** SQLite WAL database (`data/aris_memory.db`, schema v2) with session-scoped conversation history (`sessions` + `conversations`), explicit memory commands, background `FactExtractor`, isolated `sensor_events` storage, and a centralized `MemoryPrivacyGuard` blocking passwords, API keys, financial numbers, and government IDs.
* **Task Planning Foundation ([`task/`](task/)):** Deterministic 2-step `CompoundDecomposer`, `PlanExecutor` (monotonic timeouts, cooperative cancellation, worker caps), and `RealHandlerAdapter` (disabled by default via `planner_enabled=False`).

### 3. Web UI, Synchronized Backend & ESP32-S3 Client ([`backend/`](backend/), [`firmware/`](firmware/))
* **Unified Web UI & WebSocket Backend ([`backend/server.py`](backend/server.py), [`backend/static/`](backend/static/)):** Responsive browser UI at `GET /` with real-time `/ws/web` chat, animated 10-mood ARIS face, 16 kHz browser WAV microphone capture, Faster-Whisper STT (`/api/audio/turn`), Piper TTS streaming/Range playback (`/api/audio/{id}.wav`), and live ESP32-S3 device telemetry (`/ws/device`).
* **ESP32-S3 Client ([`firmware/esp32_s3_aris/`](firmware/esp32_s3_aris/)):** Upgraded firmware for SH1106 128x64 OLED (`SDA=8, SCL=9`) with 10 animated expressions, INMP441 I2S microphone (`WS=4, SCK=5, SD=6`, `16000 Hz`), MAX98357A I2S speaker (`DIN=7, BCLK=15, LRC=16`), half-duplex I2S audio turn upload (`/api/audio/turn`), streamed WAV playback, and `/ws/device` synchronization (software/simulator verified; physical hardware flash pending).
* **ESP32-WROOM Sensor Client:** Server-side ingestion (`POST /v1/sensors/events`), scoped `esp32_wroom` auth (`sensors:write`), and SQLite `sensor_events` storage are implemented; microcontroller firmware is pending.

---

## 📂 Project Structure

```text
be-more-agent/
├── agent.py                     # Desktop GUI + wake-word + voice lifecycle entry point
├── server.py                    # Headless REST API server entry point (ARIS 2.0)
├── config.json                  # Model, audio, search, and media settings
├── TRACKER.md                   # Single-source-of-truth phase roadmap, issues & changelog
├── requirements.txt             # Core Python dependencies
├── requirements-api.txt         # FastAPI / Uvicorn / python-multipart dependencies
├── run_aris_desktop.bat         # Windows desktop launcher
├── run_aris_web.bat             # Windows Web UI & ESP32-S3 backend launcher
├── run_live_tests.bat           # Windows live microphone verification launcher
├── run_tests_B_and_C.bat        # Windows live microphone tests B & C launcher
├── run_hearing_diagnostic.bat   # Audio hearing quality diagnostic launcher
├── backend/                     # Synchronized FastAPI + WebSocket backend, audio service & static Web UI
├── api/                         # FastAPI routes, Pydantic schemas, auth/lock adapters
├── agents/                      # AudioAgent, VisionAgent, MediaAgent, InternetAgent
├── core/                        # Orchestrator, IntentRouter, LLMManager, StateManager, OCR, VisionModel
├── memory/                      # SQLiteMemoryStore, MemoryManager, FactExtractor, MemoryPrivacyGuard
├── tools/                       # Camera, LibVLC player, media search/resolver, web search, audio diagnostic
├── task/                        # CompoundDecomposer, PlanExecutor, LLMPlanner, RealHandlerAdapter
├── firmware/esp32_s3_aris/      # ESP32-S3 Arduino sketch + local git-ignored secrets.h
├── faces/                       # Animated GUI PNG sequences (idle, listening, thinking, speaking, capturing, error, warmup)
├── sounds/                      # Audio feedback WAVs (greeting_sounds, ack_sounds, thinking_sounds)
├── piper/                       # Piper binary and en_GB-semaine-medium.onnx voice model
├── reports/                     # Architecture audits, benchmarks, and phase verification reports
└── scratch/                     # Automated unit/integration test suites and profiling scripts
```

---

## 🚀 Setup & Installation

### 1. Prerequisites
* **Python 3.13+** (recommended inside `venv`)
* **[Ollama](https://ollama.com)** running locally with required models pulled:
  ```bash
  ollama pull gemma3:1b
  ollama pull moondream
  ```
* **Piper TTS:** Place `piper.exe` (or Linux `piper` binary) and `en_GB-semaine-medium.onnx` + `en_GB-semaine-medium.onnx.json` inside `piper/`.
* **Wake Word:** Place your OpenWakeWord `.onnx` model at `./wakeword.onnx`.
* **Optional Tools:** [VLC](https://www.videolan.org/) (for `python-vlc` media playback) and Tesseract OCR (for OCR requests).

### 2. Python Environment
On Windows (PowerShell):
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-api.txt
```
*(Additional runtime packages used by specific subsystems if not already installed in your environment: `faster-whisper`, `requests`, `ddgs`, `opencv-python`, `pytesseract`.)*

On Linux (or check `setup.sh` for system package references):
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-api.txt
```

---

## ▶️ Running ARIS

### Desktop Assistant Mode
Launch via [`run_aris_desktop.bat`](run_aris_desktop.bat) (Windows) or directly:
```powershell
.\venv\Scripts\python.exe agent.py
```
**Controls:**
* Say the wake word (`"Hey ARIS"`) or press **`Enter`** (Push-to-Talk) to speak.
* Press **`Space`** to interrupt ARIS while speaking or thinking.
* Click anywhere on the face to toggle the HUD transcript overlay.
* Press **`F11`** to toggle fullscreen / windowed mode, and **`Esc`** to exit cleanly.

### Web UI & Synchronized ESP32-S3 Backend (`backend/server.py`)
Launch via [`run_aris_web.bat`](run_aris_web.bat) (Windows) or directly:
```powershell
.\venv\Scripts\python.exe -m backend.server
```
Open **`http://127.0.0.1:8000`** in Chrome/Edge for the ARIS Web UI (real-time text chat, browser 16 kHz microphone input, Piper audio responses, animated ARIS mood indicator, and live ESP32-S3 telemetry via `/ws/web` and `/ws/device`). See [`backend/README.md`](backend/README.md) for API and WebSocket details.

### Headless API Server Mode (`server.py`)
`server.py` binds to `127.0.0.1:8000` by default. Non-loopback LAN binding (`--host 0.0.0.0`) explicitly requires `--lan` (or `ARIS_ALLOW_LAN=true`) **and** a non-empty `ARIS_API_KEY` (or `--api-key` / `ARIS_CLIENT_KEYS`).

**Localhost only:**
```powershell
.\venv\Scripts\python.exe server.py --host 127.0.0.1 --port 8000
```

**LAN mode for ESP32 clients:**
```powershell
$env:ARIS_API_KEY = "your-secret-key"
.\venv\Scripts\python.exe server.py --host 0.0.0.0 --port 8000 --lan
```
For multi-client scoped credentials, configure `ARIS_CLIENT_KEYS` as a JSON mapping with `client_id` and `client_type` (`desktop`, `esp32_s3`, `esp32_wroom`, or `api_client`).

---

## 🌐 REST API Endpoints

All authenticated endpoints require the `X-ARIS-API-Key` HTTP header when authentication is enabled. Model-intensive endpoints serialize under `InferenceLockManager` (`10s` acquisition timeout, returning `503` if busy).

| Method & Path | Scope | Request | Response / Limits |
| :--- | :--- | :--- | :--- |
| `GET /health` | Public | None | `HealthResponse` (`status`, `backend_ready`, `single_client_active`) |
| `POST /v1/chat` | `chat` | JSON `{message, session_id?}` (`1–2000` chars) | `ChatResponse` (`reply`, `session_id`, `duration_ms`) |
| `POST /v1/transcribe` | `transcribe` | Multipart `file` (WAV or MP3, max `10 MB`) | `TranscribeResponse` (`text`, `duration_ms`) |
| `POST /v1/synthesize` | `synthesize` | JSON `{text, voice_model?}` (`1–1000` chars) | Binary `audio/wav` (16-bit mono PCM) |
| `POST /v1/vision` | `vision` | Multipart `file` (PNG/JPEG/WebP, max `5 MB`), `prompt` | `VisionResponse` (`description`, `duration_ms`) |
| `POST /v1/sensors/events` | `sensors:write` | JSON `{sensor_type, payload, timestamp?}` (max `4096` B) | `SensorEventResponse` (`status`, `event_id`, `client_id`, `sensor_type`); skips `InferenceLockManager` |

---

## ⚙️ Configuration (`config.json`)

```json
{
  "assistant_name": "ARIS",
  "full_name": "Artificial Responsive Intelligence System",
  "text_model": "gemma3:1b",
  "vision_model": "moondream",
  "voice_model": "piper/en_GB-semaine-medium.onnx",
  "chat_memory": true,
  "camera_rotation": 180,
  "system_prompt": "...",
  "system_prompt_extras": "",
  "input_device": null,
  "input_sample_rate": 44100,
  "tavily_api_key": "",
  "brave_api_key": "",
  "media_enabled": true,
  "media_source": "online"
}
```
* Search keys can also be set via `TAVILY_API_KEY` and `BRAVE_API_KEY` environment variables.
* Vision RAM guard threshold can be configured via `ARIS_VISION_MIN_RAM_MB` (default: `1500.0`).
* Whisper STT defaults can be overridden via `ARIS_WHISPER_VAD_THRESHOLD` (`0.70`) and `ARIS_WHISPER_INITIAL_PROMPT`.

---

## 🔌 ESP32-S3 Firmware ([`firmware/esp32_s3_aris/`](firmware/esp32_s3_aris/))

1. Target board: **ESP32-S3 N16R8** (`16MB` Flash, `OPI PSRAM`) with **SH1106 128x64 OLED** (`SDA=8, SCL=9`), **INMP441 mic** (`WS=4, SCK=5, SD=6`), and **MAX98357A speaker** (`DIN=7, BCLK=15, LRC=16`).
2. Copy [`firmware/esp32_s3_aris/secrets.example.h`](firmware/esp32_s3_aris/secrets.example.h) to local `firmware/esp32_s3_aris/secrets.h` (git-ignored) and set `WIFI_SSID`, `WIFI_PASSWORD`, `ARIS_SERVER_HOST` (your Windows PC LAN IP), `ARIS_SERVER_PORT` (`8000`), and `ARIS_DEVICE_ID`.
3. Follow the Arduino IDE board setup, library installation (`U8g2`, `WebSockets`, `ArduinoJson`), compile/upload steps, and serial monitor controls (`BOOT` / `r`, `e`, `t`, `h`) in [`firmware/esp32_s3_aris/README.md`](firmware/esp32_s3_aris/README.md).

---

## 🧪 Testing & Diagnostics

Automated suites live in [`scratch/`](scratch/) and can be run with `unittest`:

```powershell
# Memory, Privacy & Fact Extraction
.\venv\Scripts\python.exe -m unittest scratch.test_memory_interface scratch.test_sqlite_memory scratch.test_memory_manager scratch.test_memory_commands scratch.test_fact_extraction scratch.test_memory_privacy scratch.test_orchestrator_memory_integration scratch.test_memory_stress

# API Endpoints & Multi-Client Isolation
.\venv\Scripts\python.exe -m unittest scratch.test_api_endpoints scratch.test_stage_a_isolation scratch.test_stage_b_desktop_memory scratch.test_stage_c1_storage scratch.test_stage_c2_session_isolation scratch.test_stage_c3_api_isolation

# Web UI, Backend, ESP32-S3 Simulator & Real Audio/Agent E2E
.\venv\Scripts\python.exe -m unittest -v backend.tests.test_phase1_backend backend.tests.test_phase1_5_live backend.tests.test_phase2_to_6_e2e

# Task Planning, Media, Vision, Routing & Safety
.\venv\Scripts\python.exe -m unittest scratch.test_task_execution_engine scratch.test_headless_tts scratch.test_voice_lifecycle_fixes scratch.test_vision_memory_safety scratch.test_search_relevance_gate
```

See [`TRACKER.md`](TRACKER.md) for full phase history, verified test counts, and known issues.

---

## 📄 License & Attribution

* **Software / Code:** Licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 Aditya (Project ARIS)` and `Original work Copyright (c) 2026 brenpoly`).
* **Text-to-Speech:** Powered by [Piper](https://github.com/rhasspy/piper) (MIT License) using `en_GB-semaine-medium`.
