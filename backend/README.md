# ARIS Phase 1 Backend Server (`backend/`)

FastAPI + WebSocket communication layer connecting the existing ARIS AI agent (`core/orchestrator.py`, `core/llm_manager.py`, `core/intent_router.py`, `core/state_manager.py`, `memory/`) to Web UI and ESP32-S3 clients.

## Architecture & Integration

```text
Web UI (/ws/web, REST) ──┐
                         ├──> backend/server.py (FastAPI + Uvicorn)
ESP32-S3 (/ws/device)  ──┘       │
                                 ├── ConnectionManager (isolated web & device sockets)
                                 ├── DeviceManager (heartbeat, OLED expression, audio hooks)
                                 ├── ExpressionManager (rule-based state -> expression)
                                 └── ARISBridge ──> existing Orchestrator
                                                      ├── LLMManager (Ollama gemma3:1b)
                                                      ├── IntentRouter
                                                      ├── MemoryManager (SQLiteMemoryStore)
                                                      └── StateManager (SilentSoundManager)
```

- **No duplicated chatbot or model loaders:** `ARISBridge` instantiates and invokes ARIS's existing `Orchestrator.handle_request()` headlessly with `SilentSoundManager` and `ReplyAccumulator` (reused from `api/adapters.py`).
- **Live state streaming:** `ARISBridge` registers a listener on `StateManager` so state changes (`THINKING`, `SEARCHING`, `SPEAKING`, `IDLE`, `ERROR`) emit `state_update` JSON events to `/ws/web` and OLED commands to `/ws/device`.
- **Coexistence:** Existing `agent.py` (desktop Tkinter app) and `server.py` / `api/` (Phase 2 HTTP `/v1/*` media upload endpoints) remain completely intact.

## Module Overview

- `backend/config.py`: Loads `ARIS_BACKEND_*` settings from environment / `.env` and configures `aris.backend` logging.
- `backend/expression_manager.py`: Maps ARIS states (`IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, `ERROR`) and response text into lightweight facial expressions (`neutral`, `listening`, `thinking`, `happy`, `sad`, `confused`, `surprised`, `speaking`, `error`, `sleeping`).
- `backend/connection_manager.py`: Thread/async-safe WebSocket tracking and fault-isolated broadcasting with send timeouts.
- `backend/device_manager.py`: Tracks ESP32-S3 connectivity, reconnect counts, heartbeats, future `audio_event` / `audio_command` hooks, and OLED expression updates.
- `backend/aris_bridge.py`: Headless adapter connecting FastAPI to ARIS `Orchestrator` and `MemoryManager`.
- `backend/audio_service.py`: Headless Faster-Whisper transcription and Piper TTS synthesis with bounded TTL `AudioCache`.
- `backend/static/`: Responsive ARIS Web UI (`index.html`, `styles.css`, `app.js`) served at `GET /`.
- `backend/server.py`: FastAPI REST (`/api/health`, `/api/status`, `/api/chat`, `/api/audio/transcribe`, `/api/audio/turn`, `/api/audio/{id}.wav`) and WebSocket (`/ws/web`, `/ws/device`) entry point.

## Running the Server

From the `be-more-agent` root:

```powershell
.\venv\Scripts\python.exe -m backend.server
```

Environment variables (see `.env.example` at repository root):
- `ARIS_BACKEND_HOST` (default `127.0.0.1`)
- `ARIS_BACKEND_PORT` (default `8000`)
- `ARIS_ALLOWED_ORIGINS` (comma-separated CORS origins)
- `ARIS_CONFIG_PATH` (default `config.json`)
- `ARIS_REQUEST_TIMEOUT` (default `60.0`)
- `ARIS_API_KEY` (optional shared key for HTTP `X-ARIS-API-Key` / WS header or `?api_key=`)

## Endpoints & WebSocket Protocol

### REST
- `GET /` (Responsive Web UI)
- `GET /api/health`
- `GET /api/status`
- `POST /api/chat` (`{"message": "Hello ARIS", "source": "web", "speak": true}`)
- `POST /api/audio/transcribe` (multipart WAV/MP3 -> Whisper transcript)
- `POST /api/audio/turn` (multipart WAV/MP3 -> Whisper -> ARIS Orchestrator -> Piper TTS + Web/ESP32 sync)
- `GET /api/audio/{audio_id}.wav` (bounded chunked WAV streaming with HTTP `Range` support)

### WebSockets
- `ws://<host>:<port>/ws/web`
  - Incoming: `{"type": "chat", "message": "Hello ARIS", "source": "web"}` or `{"type": "ping"}`
  - Outgoing: `state_update`, `assistant_response`, `device_status`, `pong`, `error`
- `ws://<host>:<port>/ws/device?device_id=esp32-s3-1`
  - Incoming: `{"type": "heartbeat", "rssi": -55}`, `{"type": "audio_event", ...}`, `{"type": "chat", ...}`, `{"type": "ping"}`
  - Outgoing: `oled_expression`, `state_update`, `assistant_response`, `heartbeat_ack`, `audio_event_ack`, `pong`, `error`

## Running Phase 1 & Phase 1.5 Tests

```powershell
# Phase 1 unit/integration + Phase 1.5 live server & ESP32-S3 simulator suite
.\venv\Scripts\python.exe -m unittest discover -s backend/tests -v

# Standalone ESP32-S3 WebSocket simulator (against a running backend.server)
.\venv\Scripts\python.exe -m backend.tests.esp32_s3_simulator --host 127.0.0.1 --port 8000
```
