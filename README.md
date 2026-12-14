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

### 3. ARIS 2.0 Physical Clients ([`firmware/`](firmware/))
* **ESP32-S3 Client ([`firmware/esp32_s3_aris/esp32_s3_aris.ino`](firmware/esp32_s3_aris/esp32_s3_aris.ino)):** Wi-Fi connectivity, `GET /health` polling, OV3660 JPEG capture & upload to `POST /v1/vision`, and INMP441 I2S microphone 16kHz 16-bit mono WAV capture into PSRAM (`D1.1–D3.2` implemented; `/v1/transcribe` -> `/v1/chat` -> `/v1/synthesize` + I2S speaker playback pending).
* **ESP32-WROOM Sensor Client:** Server-side ingestion (`POST /v1/sensors/events`), scoped `esp32_wroom` auth (`sensors:write`), and SQLite `sensor_events` storage are implemented; microcontroller firmware is pending.

---

## 📂 Project Structure

```text
be-more-agent/
├── agent.py                     # Desktop GUI + wake-word + voice lifecycle entry point
├── server.py                    # Headless FastAPI server entry point (ARIS 2.0)
├── config.json                  # Model, audio, search, and media settings
├── TRACKER.md                   # Single-source-of-truth phase roadmap, issues & changelog
├── requirements.txt             # Core Python dependencies
├── requirements-api.txt         # FastAPI / Uvicorn / python-multipart dependencies
├── run_aris_desktop.bat         # Windows desktop launcher
├── run_live_tests.bat           # Windows live microphone verification launcher
├── run_tests_B_and_C.bat        # Windows live microphone tests B & C launcher
├── run_hearing_diagnostic.bat   # Audio hearing quality diagnostic launcher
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

1. Target board: **ESP32-S3 N16R8** (16 MB Flash, OPI PSRAM) with OV3660 camera and INMP441 I2S microphone.
2. Create a local `firmware/esp32_s3_aris/secrets.h` (git-ignored by `firmware/esp32_s3_aris/.gitignore`) defining `WIFI_SSID`, `WIFI_PASSWORD`, and `ARIS_API_KEY`.
3. Update `ARIS_HEALTH_URL` and `ARIS_VISION_URL` in `esp32_s3_aris.ino` to your laptop's LAN IP, flash via Arduino IDE, and use Serial Monitor commands:
   * `c` — Capture a VGA JPEG frame and upload it to `POST /v1/vision`.
   * `m` — Record a 5-second 16kHz 16-bit mono WAV sample from the INMP441 mic to PSRAM and print audio diagnostics.

---

## 🧪 Testing & Diagnostics

Automated suites live in [`scratch/`](scratch/) and can be run with `unittest`:

```powershell
# Memory, Privacy & Fact Extraction
.\venv\Scripts\python.exe -m unittest scratch.test_memory_interface scratch.test_sqlite_memory scratch.test_memory_manager scratch.test_memory_commands scratch.test_fact_extraction scratch.test_memory_privacy scratch.test_orchestrator_memory_integration scratch.test_memory_stress

# API Endpoints & Multi-Client Isolation
.\venv\Scripts\python.exe -m unittest scratch.test_api_endpoints scratch.test_stage_a_isolation scratch.test_stage_b_desktop_memory scratch.test_stage_c1_storage scratch.test_stage_c2_session_isolation scratch.test_stage_c3_api_isolation

# Task Planning, Media, Vision, Routing & Safety
.\venv\Scripts\python.exe -m unittest scratch.test_task_execution_engine scratch.test_headless_tts scratch.test_voice_lifecycle_fixes scratch.test_vision_memory_safety scratch.test_search_relevance_gate
```

See [`TRACKER.md`](TRACKER.md) for full phase history, verified test counts, and known issues.

---

## 📄 License & Attribution

* **Software / Code:** Licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 Aditya (Project ARIS)` and `Original work Copyright (c) 2026 brenpoly`).
* **Text-to-Speech:** Powered by [Piper](https://github.com/rhasspy/piper) (MIT License) using `en_GB-semaine-medium`.
