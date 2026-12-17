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

## Transport Security & TLS Deployment (Step 7)

### A. Local Development (Default — No Certificates Required)
- Default binding is `127.0.0.1:8000` (`ARIS_ALLOW_LAN=false`, HTTP/WS on loopback).
- `app.js` automatically selects `ws://` on `http://` pages and `wss://` on `https://` pages.
- Cookies (`aris_client_token`, `aris_csrf_token`) omit the `Secure` attribute on cleartext loopback HTTP and automatically set `Secure` whenever HTTPS is active.

### B. LAN Deployment Option 1 — Reverse Proxy TLS Termination (Recommended)
Terminate HTTPS/WSS in front of ARIS using **Caddy** or **Nginx** while keeping the ARIS backend bound exclusively to loopback (`127.0.0.1:8000`):
1. In `.env`:
   - `ARIS_BACKEND_HOST=127.0.0.1`
   - `ARIS_ALLOW_LAN=false` (external clients hit the proxy, not Uvicorn directly)
   - `ARIS_BEHIND_TLS_PROXY=true`
   - `ARIS_ALLOWED_ORIGINS=https://<LAN-IP-OR-HOST>:8443`
   - Strong `ARIS_API_KEY` / `ARIS_CLIENT_KEYS` / `ARIS_DEVICE_KEYS`
2. Forward `Host`, `X-Forwarded-Proto https`, HTTP/1.1 WebSocket `Upgrade` headers to `http://127.0.0.1:8000`.

### C. LAN Deployment Option 2 — Native Uvicorn HTTPS / WSS
For direct LAN TLS without a reverse proxy:
1. Generate a local Root CA + server leaf certificate including the LAN IP/hostname in **SubjectAltName (SAN)** (e.g., via `mkcert` or OpenSSL `subjectAltName=IP:192.168.1.100,DNS:aris.local`).
2. Store PEM files outside version control (e.g., `certs/aris-server.crt`, `certs/aris-server.key`).
3. Configure `.env`:
   - `ARIS_BACKEND_HOST=0.0.0.0`
   - `ARIS_ALLOW_LAN=true`
   - `ARIS_REQUIRE_TLS_ON_LAN=true`
   - `ARIS_SSL_CERTFILE=certs/aris-server.crt`
   - `ARIS_SSL_KEYFILE=certs/aris-server.key`
   - `ARIS_ALLOWED_ORIGINS=https://192.168.1.100:8000`
4. Install the Root CA into Windows / client browser trust stores. Rotate and replace server certificates before expiry and restart the server. Never log or commit private keys.

### D. ESP32-S3 HTTPS / WSS Provisioning
1. In `firmware/esp32_s3_aris/secrets.h`, set `#define ARIS_USE_TLS 1` and `#define ARIS_ROOT_CA_PEM` to the same trusted Root CA PEM used to sign the backend/proxy certificate (must include SAN matching `ARIS_SERVER_HOST`).
2. The firmware verifies the server certificate against `ARIS_ROOT_CA_PEM` via `WiFiClientSecure::setCACert()` (`HTTPClient`) and `webSocket.beginSslWithCA()` (`WebSocketsClient`), refuses connections if `ARIS_ROOT_CA_PEM` is empty, and never uses `setInsecure()`.
