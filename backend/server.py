"""FastAPI + WebSocket backend server for ARIS (Phases 1–5)."""

import os

# Bound native BLAS/MKL thread arenas before importing numpy/scipy/ctranslate2
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("MKL_DISABLE_FAST_MM", "1")

import argparse
from contextlib import asynccontextmanager
from dataclasses import replace
import json
from pathlib import Path
import secrets
import sys
import time
from typing import Any, Dict, List, Optional

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
import uvicorn

from api.adapters import (
    APIError,
    ClientIdentity,
    safe_upload_file,
    validate_audio_content,
    validate_image_content,
)
from backend import __version__
from backend.aris_bridge import (
    ARISBridge,
    BridgeError,
    BridgeForbiddenError,
    BridgeNotFoundError,
    BridgeTimeoutError,
    BridgeUnavailableError,
    load_aris_runtime_config,
)
from backend.audio_service import AudioService
from backend.config import BackendConfig, configure_logging, validate_network_binding
from backend.connection_manager import ConnectionManager, DuplicateConnectionError
from backend.device_manager import DeviceManager, TelemetryValidationError
from backend.expression_manager import ExpressionManager, SystemState
from backend.security import (
    WEB_DEFAULT_SCOPES,
    WebSocketTicketStore,
    authorize_device_connection,
    build_auth_registries,
    match_secret,
    validate_device_id_format,
)


STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_AUDIO_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024   # 5 MB


class APIChatRequest(BaseModel):
    """Incoming REST chat payload."""

    message: str = Field(..., min_length=1, max_length=2000)
    source: str = Field(default="web", min_length=1, max_length=32)
    session_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    client_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    speak: bool = Field(default=True)

    @field_validator("message")
    @classmethod
    def _strip_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty or whitespace.")
        return cleaned


class APIChatResponse(BaseModel):
    """Outgoing REST chat response payload."""

    status: str
    user_message: str
    response: str
    state: str
    expression: str
    session_id: str
    conversation_id: Optional[int] = None
    audio_url: Optional[str] = None
    duration_ms: float


class AudioTurnResponse(BaseModel):
    """Outgoing REST voice-turn response payload."""

    status: str
    source: str
    transcript: str
    response: str
    state: str
    expression: str
    session_id: str
    conversation_id: Optional[int] = None
    audio_url: Optional[str] = None
    duration_ms: float


class MediaControlRequest(BaseModel):
    """Incoming Web UI media transport control payload."""

    action: str = Field(..., min_length=1, max_length=16)
    query: Optional[str] = Field(default=None, max_length=500)


class SessionHistoryResponse(BaseModel):
    """Response payload for authenticated session conversation history."""

    session_id: str
    owner_client_id: str
    turns: List[Dict[str, Any]]


def create_app(
    config: Optional[BackendConfig] = None,
    bridge: Optional[ARISBridge] = None,
    connection_manager: Optional[ConnectionManager] = None,
    device_manager: Optional[DeviceManager] = None,
    expression_manager: Optional[ExpressionManager] = None,
    audio_service: Optional[AudioService] = None,
    auto_initialize_bridge: bool = True,
) -> FastAPI:
    """Create and wire the ARIS FastAPI + WebSocket application."""
    cfg = config or BackendConfig.from_env()
    validate_network_binding(
        cfg.host,
        cfg.allow_lan,
        cfg.api_key,
        client_keys=cfg.client_keys,
        device_keys=cfg.device_keys,
    )
    logger = configure_logging(cfg.log_level)

    client_registry, device_registry = build_auth_registries(
        api_key=cfg.api_key,
        client_keys=cfg.client_keys,
        device_keys=cfg.device_keys,
    )
    auth_enabled = len(client_registry) > 0 or len(device_registry) > 0
    allowed_device_ids = tuple(cfg.allowed_device_ids)
    ticket_store = WebSocketTicketStore(ticket_ttl_seconds=cfg.ws_ticket_ttl_seconds)

    runtime_cfg = load_aris_runtime_config(cfg.aris_config_path)
    voice_model = str(runtime_cfg.get("voice_model") or "piper/en_GB-semaine-medium.onnx")

    expr_mgr = expression_manager or ExpressionManager()
    conn_mgr = connection_manager or ConnectionManager(send_timeout_seconds=cfg.ws_send_timeout_seconds)
    dev_mgr = device_manager or DeviceManager(
        connection_manager=conn_mgr,
        heartbeat_timeout_seconds=cfg.device_heartbeat_timeout_seconds,
    )
    aris_bridge = bridge or ARISBridge(
        config_path=cfg.aris_config_path,
        expression_manager=expr_mgr,
        request_timeout_seconds=cfg.request_timeout_seconds,
    )
    aud_svc = audio_service or AudioService(voice_model=voice_model)

    _PUBLIC_STATE_MESSAGES = {
        "IDLE": "Ready",
        "LISTENING": "Listening...",
        "THINKING": "Thinking...",
        "SPEAKING": "Speaking...",
        "ERROR": "Error",
    }

    async def _broadcast_state_and_expression(
        state: str,
        expression: str,
        status_message: Optional[str] = None,
    ) -> None:
        logger.info("Expression/state update: state=%s expression=%s", state, expression)
        normalized_state = str(state or "IDLE").upper()
        public_message = _PUBLIC_STATE_MESSAGES.get(normalized_state, "Ready")
        payload: Dict[str, Any] = {
            "type": "state_update",
            "state": normalized_state,
            "expression": expression,
            "timestamp": time.time(),
            "message": public_message,
        }
        await conn_mgr.broadcast_web(payload)
        await dev_mgr.send_state_update(state=normalized_state, expression=expression, message=public_message)

    aris_bridge.set_state_change_callback(_broadcast_state_and_expression)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info("Starting ARIS backend on %s:%d", cfg.host, cfg.port)
        if auto_initialize_bridge:
            try:
                aris_bridge.initialize()
                aud_svc.initialize()
            except Exception as exc:
                logger.exception("Failed to initialize ARIS backend components: %s", exc)
        yield
        logger.info("Shutting down ARIS backend...")
        aris_bridge.shutdown()

    app = FastAPI(
        title="ARIS Backend Server",
        version=__version__,
        description="FastAPI + WebSocket bridge connecting ARIS AI agent, Web UI, and ESP32-S3 hardware.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-ARIS-API-Key", "X-ARIS-Device-Token", "X-ARIS-Client-Token"],
    )

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    app.state.config = cfg
    app.state.logger = logger
    app.state.expression_manager = expr_mgr
    app.state.connection_manager = conn_mgr
    app.state.device_manager = dev_mgr
    app.state.aris_bridge = aris_bridge
    app.state.audio_service = aud_svc
    app.state.auth_enabled = auth_enabled
    app.state.ticket_store = ticket_store

    def _authenticate_http_request(request: Request) -> Optional[ClientIdentity]:
        """Resolve server-verified ClientIdentity from credentials or loopback principal token."""
        if auth_enabled:
            dev_tok = request.headers.get("X-ARIS-Device-Token", "")
            api_hdr = request.headers.get("X-ARIS-API-Key", "")
            matched = match_secret(dev_tok, device_registry)
            if matched is None:
                matched = match_secret(api_hdr, device_registry) or match_secret(api_hdr, client_registry)
            return matched

        # Loopback unauthenticated dev mode: resolve server-issued X-ARIS-Client-Token or cookie
        tok = request.headers.get("X-ARIS-Client-Token") or request.cookies.get("aris_client_token")
        return ticket_store.resolve_loopback_principal(tok)

    def _require_http_identity(request: Request, allow_mint_loopback: bool = False) -> ClientIdentity:
        """Return verified ClientIdentity or raise 401; in loopback dev mode optionally mint a principal."""
        existing = getattr(request.state, "client", None)
        if existing is not None:
            return existing
        if auth_enabled:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if allow_mint_loopback:
            tok = request.headers.get("X-ARIS-Client-Token") or request.cookies.get("aris_client_token")
            new_tok, ident = ticket_store.get_or_issue_loopback_principal(tok)
            request.state.client = ident
            request.state.minted_client_token = new_tok
            return ident
        raise HTTPException(status_code=401, detail="Client session token required.")

    @app.exception_handler(APIError)
    async def api_error_handler(_request: Request, exc: APIError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.middleware("http")
    async def auth_and_request_logging(request: Request, call_next):
        path = request.url.path
        is_public = path in ("/", "/api/health") or path.startswith("/static/")
        if not is_public:
            resolved = _authenticate_http_request(request)
            if resolved is not None:
                request.state.client = resolved
            elif auth_enabled:
                logger.warning("Unauthorized HTTP request: %s %s", request.method, path)
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Invalid or missing API key."},
                )

        start = time.perf_counter()
        response = await call_next(request)
        minted = getattr(request.state, "minted_client_token", None)
        if minted and not request.cookies.get("aris_client_token"):
            response.set_cookie(
                key="aris_client_token",
                value=minted,
                httponly=True,
                samesite="lax",
                path="/",
            )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        logger.info("HTTP %s %s -> %d (%.1fms)", request.method, path, response.status_code, elapsed_ms)
        return response

    async def _synthesize_audio_url(
        text: str,
        speak: bool = True,
        owner_client_id: str = "",
        session_id: Optional[str] = None,
    ) -> Optional[str]:
        if not speak or not text or not aud_svc.ready:
            return None
        try:
            cached = await aud_svc.synthesize_to_cache(
                text,
                owner_client_id=owner_client_id,
                session_id=session_id,
            )
            if cached is not None:
                return f"/api/audio/{cached.audio_id}.wav"
        except Exception as exc:
            logger.warning("TTS synthesis skipped after error: %s", exc)
        return None

    async def _broadcast_media_update() -> None:
        await conn_mgr.broadcast_web(
            {
                "type": "media_update",
                **aris_bridge.get_media_status(),
            }
        )

    async def _deliver_turn_outputs(
        response_event: Dict[str, Any],
        audio_url: Optional[str],
        expression: str,
        state: str,
        target_web_client_id: Optional[str] = None,
        target_device_id: Optional[str] = None,
    ) -> None:
        """Deliver private response/audio only to the originating client/device and broadcast public state."""
        if target_web_client_id:
            await conn_mgr.send_to_web(target_web_client_id, response_event)
        if target_device_id:
            await conn_mgr.send_to_device(target_device_id, response_event)
            if audio_url:
                await dev_mgr.send_audio_command(
                    action="play_url",
                    audio_url=audio_url,
                    device_id=target_device_id,
                )
        await dev_mgr.send_expression_update(expression=expression, state=state)

    async def _process_and_route_chat(
        message: str,
        source: str,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
        speak: bool = True,
        img_path: Optional[str] = None,
        target_web_client_id: Optional[str] = None,
        target_device_id: Optional[str] = None,
    ):
        logger.info("Incoming chat message: source=%s length=%d has_image=%s", source, len(message), bool(img_path))
        before_media = aris_bridge.get_media_status()
        result = await aris_bridge.process_message(
            message=message,
            source=source,
            session_id=session_id,
            client_id=client_id,
            img_path=img_path,
        )
        audio_url = await _synthesize_audio_url(
            result.response,
            speak=speak,
            owner_client_id=client_id or "",
            session_id=result.session_id,
        )

        response_event = {
            "type": "assistant_response",
            "status": result.status,
            "source": source,
            "user_message": result.user_message,
            "message": result.response,
            "state": result.state,
            "expression": result.expression,
            "session_id": result.session_id,
            "conversation_id": result.conversation_id,
            "audio_url": audio_url,
            "duration_ms": result.duration_ms,
        }
        await _deliver_turn_outputs(
            response_event=response_event,
            audio_url=audio_url,
            expression=result.expression,
            state=result.state,
            target_web_client_id=target_web_client_id,
            target_device_id=target_device_id,
        )
        after_media = aris_bridge.get_media_status()
        if after_media != before_media or after_media.get("state") in ("PLAYING", "PAUSED"):
            await _broadcast_media_update()
        return result, audio_url

    # -----------------------------------------------------------------------
    # Web UI Root
    # -----------------------------------------------------------------------

    @app.get("/")
    async def web_ui_index():
        index_path = STATIC_DIR / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="ARIS Web UI assets not found.")
        return FileResponse(str(index_path))

    # -----------------------------------------------------------------------
    # REST API Endpoints
    # -----------------------------------------------------------------------

    def _raise_bridge_http_error(exc: BridgeError) -> None:
        if isinstance(exc, BridgeForbiddenError):
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if isinstance(exc, BridgeNotFoundError):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if isinstance(exc, BridgeUnavailableError):
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if isinstance(exc, BridgeTimeoutError):
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    def _resolve_request_context(request: Request, clean_source: str) -> tuple[ClientIdentity, Optional[str]]:
        identity = _require_http_identity(request, allow_mint_loopback=True)
        if clean_source == "esp32" and identity.client_type not in ("esp32_s3", "device"):
            raise HTTPException(
                status_code=403,
                detail="Authenticated ESP32 device credentials are required for source='esp32'.",
            )
        target_device = identity.client_id if identity.client_type in ("esp32_s3", "device") else None
        return identity, target_device

    @app.get("/api/health")
    async def api_health() -> Dict[str, Any]:
        """Return backend liveness and agent initialization flag."""
        agent_status = aris_bridge.get_agent_status()
        return {
            "status": "ok",
            "service": "aris-backend",
            "version": __version__,
            "agent_initialized": agent_status["initialized"],
            "audio_ready": aud_svc.ready,
            "auth_required": auth_enabled,
            "timestamp": time.time(),
        }

    @app.post("/api/auth/ws-ticket")
    async def api_issue_ws_ticket(request: Request) -> Dict[str, Any]:
        """Issue a single-use short-lived WebSocket ticket bound to a verified client identity."""
        identity = _require_http_identity(request, allow_mint_loopback=True)
        ticket, ttl = ticket_store.issue_ws_ticket(identity)
        client_token = getattr(request.state, "minted_client_token", None) or request.headers.get(
            "X-ARIS-Client-Token"
        )
        resp: Dict[str, Any] = {
            "ticket": ticket,
            "client_id": identity.client_id,
            "client_type": identity.client_type,
            "expires_in": ttl,
            "auth_required": auth_enabled,
        }
        if not auth_enabled and client_token:
            resp["client_token"] = client_token
        return resp

    @app.get("/api/sessions/{session_id}/history", response_model=SessionHistoryResponse)
    async def api_get_session_history(
        session_id: str,
        request: Request,
        limit: int = 50,
    ) -> SessionHistoryResponse:
        """Return conversation history only for the authenticated session owner."""
        identity = _require_http_identity(request, allow_mint_loopback=False)
        bounded_limit = max(1, min(limit, 200))
        try:
            turns = await aris_bridge.get_session_history(
                session_id=session_id,
                client_id=identity.client_id,
                limit=bounded_limit,
            )
        except BridgeError as exc:
            _raise_bridge_http_error(exc)
        return SessionHistoryResponse(
            session_id=session_id.strip(),
            owner_client_id=identity.client_id,
            turns=turns,
        )

    @app.delete("/api/sessions/{session_id}")
    async def api_delete_session_history(session_id: str, request: Request) -> Dict[str, Any]:
        """Clear conversation turns only if owned by the authenticated caller."""
        identity = _require_http_identity(request, allow_mint_loopback=False)
        try:
            cleared = await aris_bridge.clear_session_history(
                session_id=session_id,
                client_id=identity.client_id,
            )
        except BridgeError as exc:
            _raise_bridge_http_error(exc)
        return {
            "status": "cleared",
            "session_id": session_id.strip(),
            "cleared_turns": cleared,
        }

    @app.get("/api/status")
    async def api_status() -> Dict[str, Any]:
        """Return backend, ARIS agent, Web UI client, ESP32 device, and interaction state."""
        web_ids = await conn_mgr.get_web_client_ids()
        device_status = dev_mgr.get_status()
        snap = expr_mgr.get_snapshot()
        return {
            "backend_status": "running",
            "version": __version__,
            "aris_agent": {
                **aris_bridge.get_agent_status(),
                "audio_ready": aud_svc.ready,
            },
            "web_clients": {
                "connected_count": len(web_ids),
                "client_ids": web_ids,
            },
            "esp32_devices": device_status,
            "interaction_state": snap.to_dict(),
            "media": aris_bridge.get_media_status(),
        }

    @app.get("/api/media/status")
    async def api_media_status() -> Dict[str, Any]:
        """Return current music playback status and active track metadata."""
        return aris_bridge.get_media_status()

    @app.post("/api/media/control")
    async def api_media_control(req: MediaControlRequest) -> Dict[str, Any]:
        """Execute a music play, pause, resume, or stop command and sync Web UI clients."""
        try:
            res = await aris_bridge.control_media(action=req.action, query=req.query)
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _broadcast_media_update()
        return res

    @app.post("/api/vision/analyze", response_model=APIChatResponse)
    async def api_vision_analyze(
        request: Request,
        file: UploadFile = File(...),
        prompt: str = Form("Describe what you see in detail."),
        source: str = Form("web"),
        session_id: Optional[str] = Form(None),
        client_id: Optional[str] = Form(None),
        speak: bool = Form(True),
    ) -> APIChatResponse:
        """Analyze an uploaded PNG/JPEG/WebP image with Moondream."""
        clean_prompt = (prompt or "").strip() or "Describe what you see in detail."
        clean_source = (source or "web").strip().lower() or "web"
        identity, target_device = _resolve_request_context(request, clean_source)

        async with safe_upload_file(
            file,
            max_bytes=MAX_IMAGE_UPLOAD_BYTES,
            validator=validate_image_content,
        ) as temp_path:
            try:
                result, audio_url = await _process_and_route_chat(
                    message=clean_prompt,
                    source=clean_source,
                    session_id=session_id,
                    client_id=identity.client_id,
                    speak=speak,
                    img_path=temp_path,
                    target_device_id=target_device,
                )
            except BridgeError as exc:
                _raise_bridge_http_error(exc)

        return APIChatResponse(
            status=result.status,
            user_message=result.user_message,
            response=result.response,
            state=result.state,
            expression=result.expression,
            session_id=result.session_id,
            conversation_id=result.conversation_id,
            audio_url=audio_url,
            duration_ms=result.duration_ms,
        )

    @app.post("/api/chat", response_model=APIChatResponse)
    async def api_chat(req: APIChatRequest, request: Request) -> APIChatResponse:
        """Forward a text message to the existing ARIS agent under authenticated identity."""
        clean_source = (req.source or "web").strip().lower() or "web"
        identity, target_device = _resolve_request_context(request, clean_source)
        try:
            result, audio_url = await _process_and_route_chat(
                message=req.message,
                source=clean_source,
                session_id=req.session_id,
                client_id=identity.client_id,
                speak=req.speak,
                target_device_id=target_device,
            )
        except BridgeError as exc:
            _raise_bridge_http_error(exc)

        return APIChatResponse(
            status=result.status,
            user_message=result.user_message,
            response=result.response,
            state=result.state,
            expression=result.expression,
            session_id=result.session_id,
            conversation_id=result.conversation_id,
            audio_url=audio_url,
            duration_ms=result.duration_ms,
        )

    @app.post("/api/audio/transcribe")
    async def api_audio_transcribe(file: UploadFile = File(...)) -> Dict[str, Any]:
        """Transcribe uploaded WAV/MP3 audio via existing Faster-Whisper AudioAgent."""
        start = time.perf_counter()
        async with safe_upload_file(
            file,
            max_bytes=MAX_AUDIO_UPLOAD_BYTES,
            validator=validate_audio_content,
        ) as temp_path:
            transcript = await aud_svc.transcribe_file(temp_path)
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return {"text": transcript, "duration_ms": duration_ms}

    @app.post("/api/audio/turn", response_model=AudioTurnResponse)
    async def api_audio_turn(
        request: Request,
        file: UploadFile = File(...),
        source: str = Form("web"),
        session_id: Optional[str] = Form(None),
        client_id: Optional[str] = Form(None),
        speak: bool = Form(True),
    ) -> AudioTurnResponse:
        """Complete voice turn: STT -> ARIS Orchestrator -> Piper TTS -> authenticated delivery."""
        start = time.perf_counter()
        clean_source = (source or "web").strip().lower() or "web"
        identity, target_device = _resolve_request_context(request, clean_source)

        snap_listen = expr_mgr.update(SystemState.LISTENING)
        await _broadcast_state_and_expression(
            snap_listen.state.value,
            snap_listen.expression.value,
            "Transcribing speech...",
        )

        async with safe_upload_file(
            file,
            max_bytes=MAX_AUDIO_UPLOAD_BYTES,
            validator=validate_audio_content,
        ) as temp_path:
            transcript = await aud_svc.transcribe_file(temp_path)

        clean_transcript = (transcript or "").strip()
        if not clean_transcript:
            fallback_msg = "I didn't catch that. Please try speaking again."
            snap_empty = expr_mgr.update(SystemState.IDLE, response_text="I am not sure what you said.")
            resolved_sid = (session_id or "").strip() or f"{identity.client_id}:default"
            audio_url = await _synthesize_audio_url(
                fallback_msg,
                speak=speak,
                owner_client_id=identity.client_id,
                session_id=resolved_sid,
            )
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            await _deliver_turn_outputs(
                response_event={
                    "type": "assistant_response",
                    "status": "empty_audio",
                    "source": clean_source,
                    "user_message": "",
                    "message": fallback_msg,
                    "state": snap_empty.state.value,
                    "expression": snap_empty.expression.value,
                    "session_id": resolved_sid,
                    "audio_url": audio_url,
                    "duration_ms": duration_ms,
                },
                audio_url=audio_url,
                expression=snap_empty.expression.value,
                state=snap_empty.state.value,
                target_device_id=target_device,
            )
            return AudioTurnResponse(
                status="empty_audio",
                source=clean_source,
                transcript="",
                response=fallback_msg,
                state=snap_empty.state.value,
                expression=snap_empty.expression.value,
                session_id=resolved_sid,
                audio_url=audio_url,
                duration_ms=duration_ms,
            )

        try:
            result, audio_url = await _process_and_route_chat(
                message=clean_transcript,
                source=clean_source,
                session_id=session_id,
                client_id=identity.client_id,
                speak=speak,
                target_device_id=target_device,
            )
        except BridgeError as exc:
            _raise_bridge_http_error(exc)

        total_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return AudioTurnResponse(
            status=result.status,
            source=clean_source,
            transcript=clean_transcript,
            response=result.response,
            state=result.state,
            expression=result.expression,
            session_id=result.session_id,
            conversation_id=result.conversation_id,
            audio_url=audio_url,
            duration_ms=total_ms,
        )

    @app.get("/api/audio/{audio_id}")
    async def api_get_audio(audio_id: str, request: Request):
        """Stream owner-bound cached Piper WAV audio in bounded chunks (requires auth)."""
        identity = _require_http_identity(request, allow_mint_loopback=False)
        cached = aud_svc.get_cached_audio(audio_id)
        if cached is None:
            raise HTTPException(status_code=404, detail="Audio clip not found or expired.")
        if not aud_svc.is_owner(cached, identity.client_id):
            raise HTTPException(status_code=403, detail="Access denied: audio belongs to another client.")

        data = cached.wav_bytes
        total_len = len(data)
        range_header = request.headers.get("range")

        if range_header and range_header.startswith("bytes="):
            try:
                spec = range_header[6:].split(",", 1)[0].strip()
                start_s, end_s = spec.split("-", 1)
                start_idx = int(start_s) if start_s else 0
                end_idx = int(end_s) if end_s else total_len - 1
                end_idx = min(end_idx, total_len - 1)
                if 0 <= start_idx <= end_idx < total_len:
                    slice_bytes = data[start_idx : end_idx + 1]
                    return Response(
                        content=slice_bytes,
                        status_code=206,
                        media_type="audio/wav",
                        headers={
                            "Content-Range": f"bytes {start_idx}-{end_idx}/{total_len}",
                            "Accept-Ranges": "bytes",
                            "Content-Length": str(len(slice_bytes)),
                        },
                    )
            except Exception:
                pass

        chunk_size = 4096

        def _iter_chunks():
            for offset in range(0, total_len, chunk_size):
                yield data[offset : offset + chunk_size]

        return StreamingResponse(
            _iter_chunks(),
            media_type="audio/wav",
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(total_len),
                "Content-Disposition": f'inline; filename="{cached.audio_id}.wav"',
            },
        )

    # -----------------------------------------------------------------------
    # WebSocket Endpoints
    # -----------------------------------------------------------------------

    @app.websocket("/ws/web")
    async def ws_web(websocket: WebSocket) -> None:
        """WebSocket channel for authenticated ARIS Web UI clients."""
        # Never accept permanent API keys or tokens in WebSocket URL query strings
        if websocket.query_params.get("api_key") or websocket.query_params.get("device_token"):
            await websocket.close(code=1008)
            return

        ticket = websocket.query_params.get("ticket")
        ws_identity: Optional[ClientIdentity] = None
        if ticket is not None:
            ws_identity = ticket_store.consume_ws_ticket(ticket)
            if ws_identity is None:
                await websocket.close(code=1008)
                return
        elif auth_enabled:
            header_key = websocket.headers.get("X-ARIS-API-Key", "")
            ws_identity = match_secret(header_key, client_registry)
            if ws_identity is None:
                await websocket.close(code=1008)
                return
        else:
            tok = websocket.headers.get("X-ARIS-Client-Token") or websocket.cookies.get("aris_client_token")
            ws_identity = ticket_store.resolve_loopback_principal(tok)
            if ws_identity is None:
                ws_identity = ClientIdentity(
                    client_id=f"web-{secrets.token_hex(8)}",
                    client_type="web",
                    scopes=WEB_DEFAULT_SCOPES,
                )

        if ws_identity.client_type in ("esp32_s3", "device"):
            await websocket.close(code=1008)
            return

        client_id = ws_identity.client_id
        try:
            await conn_mgr.connect_web(websocket, client_id=client_id, reject_duplicate=True)
        except DuplicateConnectionError:
            logger.warning("Rejected duplicate active WebSocket connection: client_id=%s", client_id)
            await websocket.close(code=1008)
            return

        try:
            snap = expr_mgr.get_snapshot()
            dev_status = dev_mgr.get_status()
            await conn_mgr.send_to_web(
                client_id,
                {
                    "type": "state_update",
                    "state": snap.state.value,
                    "expression": snap.expression.value,
                },
            )
            await conn_mgr.send_to_web(
                client_id,
                {
                    "type": "device_status",
                    "connected": dev_status["connected_count"] > 0,
                    "connected_count": dev_status["connected_count"],
                    "devices": dev_status["devices"],
                },
            )

            while True:
                raw_text = await websocket.receive_text()
                try:
                    data = json.loads(raw_text)
                    if not isinstance(data, dict):
                        raise ValueError("Payload must be a JSON object.")
                except Exception:
                    await conn_mgr.send_to_web(
                        client_id,
                        {"type": "error", "code": "invalid_json", "message": "Invalid JSON message."},
                    )
                    continue

                msg_type = str(data.get("type") or "").strip().lower()
                if msg_type == "ping":
                    await conn_mgr.send_to_web(client_id, {"type": "pong", "timestamp": time.time()})
                elif msg_type == "chat":
                    text_msg = str(data.get("message") or "").strip()
                    if not text_msg:
                        await conn_mgr.send_to_web(
                            client_id,
                            {"type": "error", "code": "empty_message", "message": "Chat message cannot be empty."},
                        )
                        continue
                    session_id = data.get("session_id")
                    speak_flag = bool(data.get("speak", True))
                    try:
                        await _process_and_route_chat(
                            message=text_msg,
                            source="web",
                            session_id=str(session_id) if session_id else None,
                            client_id=client_id,
                            speak=speak_flag,
                            target_web_client_id=client_id,
                        )
                    except BridgeForbiddenError as exc:
                        await conn_mgr.send_to_web(
                            client_id,
                            {"type": "error", "code": "forbidden", "message": str(exc)},
                        )
                    except BridgeError as exc:
                        await conn_mgr.send_to_web(
                            client_id,
                            {"type": "error", "code": "processing_error", "message": str(exc)},
                        )
                else:
                    await conn_mgr.send_to_web(
                        client_id,
                        {
                            "type": "error",
                            "code": "unsupported_type",
                            "message": f"Unsupported message type '{msg_type}'.",
                        },
                    )
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.warning("WebSocket /ws/web error for client_id=%s: %s", client_id, exc)
        finally:
            await conn_mgr.disconnect_web(client_id, websocket=websocket)

    @app.websocket("/ws/device")
    async def ws_device(websocket: WebSocket) -> None:
        """WebSocket channel for authenticated ESP32-S3 hardware clients."""
        if websocket.query_params.get("api_key") or websocket.query_params.get("device_token"):
            await websocket.close(code=1008)
            return

        dev_identity, reject_reason = authorize_device_connection(
            requested_device_id=websocket.query_params.get("device_id"),
            header_device_token=websocket.headers.get("X-ARIS-Device-Token"),
            header_api_key=websocket.headers.get("X-ARIS-API-Key"),
            auth_enabled=auth_enabled,
            client_registry=client_registry,
            device_registry=device_registry,
            allowed_device_ids=allowed_device_ids,
        )
        if dev_identity is None:
            logger.warning("Rejected /ws/device connection: %s", reject_reason)
            await websocket.close(code=1008)
            return

        device_id = dev_identity.client_id
        try:
            await conn_mgr.connect_device(websocket, device_id=device_id, reject_duplicate=True)
        except DuplicateConnectionError:
            logger.warning("Rejected duplicate active device connection: device_id=%s", device_id)
            await websocket.close(code=1008)
            return

        rec = dev_mgr.register_device(device_id)

        await conn_mgr.broadcast_web(
            {
                "type": "device_status",
                "connected": True,
                "device_id": device_id,
                "reconnect_count": rec.reconnect_count,
                "devices": dev_mgr.get_status()["devices"],
            }
        )

        try:
            snap = expr_mgr.get_snapshot()
            await dev_mgr.send_expression_update(
                expression=snap.expression.value,
                state=snap.state.value,
                device_id=device_id,
            )

            while True:
                raw_text = await websocket.receive_text()
                try:
                    data = json.loads(raw_text)
                    if not isinstance(data, dict):
                        raise ValueError("Payload must be a JSON object.")
                except Exception:
                    await conn_mgr.send_to_device(
                        device_id,
                        {"type": "error", "code": "invalid_json", "message": "Invalid JSON message."},
                    )
                    continue

                msg_type = str(data.get("type") or "").strip().lower()
                if msg_type == "heartbeat":
                    try:
                        updated = dev_mgr.record_heartbeat(device_id, data)
                    except TelemetryValidationError as exc:
                        await conn_mgr.send_to_device(
                            device_id,
                            {"type": "error", "code": "invalid_telemetry", "message": str(exc)},
                        )
                        continue
                    await conn_mgr.send_to_device(
                        device_id,
                        {
                            "type": "heartbeat_ack",
                            "device_id": device_id,
                            "timestamp": updated.last_heartbeat_at,
                        },
                    )
                elif msg_type == "audio_event":
                    try:
                        ack = dev_mgr.handle_audio_event(device_id, data)
                    except TelemetryValidationError as exc:
                        await conn_mgr.send_to_device(
                            device_id,
                            {"type": "error", "code": "invalid_telemetry", "message": str(exc)},
                        )
                        continue
                    await conn_mgr.send_to_device(device_id, ack)
                    event_name = ack["event"]
                    if event_name == "listening_start":
                        s = expr_mgr.update(SystemState.LISTENING)
                        await _broadcast_state_and_expression(s.state.value, s.expression.value, "ESP32 listening...")
                    elif event_name == "playback_start":
                        s = expr_mgr.update(SystemState.SPEAKING)
                        await _broadcast_state_and_expression(s.state.value, s.expression.value, "ESP32 speaking...")
                    elif event_name == "playback_end":
                        prev_expr = expr_mgr.get_snapshot().expression.value
                        s = expr_mgr.update(SystemState.IDLE)
                        # Preserve neutral after playback completes
                        await _broadcast_state_and_expression(s.state.value, s.expression.value, "Ready")
                        logger.debug("Completed device playback (previous expression=%s)", prev_expr)
                elif msg_type == "ping":
                    await conn_mgr.send_to_device(
                        device_id,
                        {"type": "pong", "device_id": device_id, "timestamp": time.time()},
                    )
                elif msg_type == "chat":
                    text_msg = str(data.get("message") or "").strip()
                    if not text_msg:
                        await conn_mgr.send_to_device(
                            device_id,
                            {"type": "error", "code": "empty_message", "message": "Chat message cannot be empty."},
                        )
                        continue
                    speak_flag = bool(data.get("speak", True))
                    try:
                        await _process_and_route_chat(
                            message=text_msg,
                            source="esp32",
                            session_id=str(data.get("session_id")) if data.get("session_id") else None,
                            client_id=device_id,
                            speak=speak_flag,
                            target_device_id=device_id,
                        )
                    except BridgeForbiddenError as exc:
                        await conn_mgr.send_to_device(
                            device_id,
                            {"type": "error", "code": "forbidden", "message": str(exc)},
                        )
                    except BridgeError as exc:
                        await conn_mgr.send_to_device(
                            device_id,
                            {"type": "error", "code": "processing_error", "message": str(exc)},
                        )
                else:
                    await conn_mgr.send_to_device(
                        device_id,
                        {
                            "type": "error",
                            "code": "unsupported_type",
                            "message": f"Unsupported message type '{msg_type}'.",
                        },
                    )
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.warning("WebSocket /ws/device error for device_id=%s: %s", device_id, exc)
        finally:
            removed = await conn_mgr.disconnect_device(device_id, websocket=websocket)
            if removed:
                dev_mgr.mark_disconnected(device_id)
                await conn_mgr.broadcast_web(
                    {
                        "type": "device_status",
                        "connected": False,
                        "device_id": device_id,
                        "devices": dev_mgr.get_status()["devices"],
                    }
                )

    return app


def main(argv: Optional[list[str]] = None) -> None:
    """CLI entry point for launching the ARIS backend server."""
    base_cfg = BackendConfig.from_env()
    parser = argparse.ArgumentParser(description="ARIS FastAPI + WebSocket Backend Server")
    parser.add_argument("--host", default=base_cfg.host, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=base_cfg.port, help="Bind port (default: 8000)")
    parser.add_argument(
        "--lan",
        action="store_true",
        default=base_cfg.allow_lan,
        help="Allow LAN binding (requires non-empty ARIS_API_KEY or --api-key)",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="API key override for LAN or protected mode (falls back to ARIS_API_KEY)",
    )
    args = parser.parse_args(argv)

    resolved_key = args.api_key.strip() if isinstance(args.api_key, str) and args.api_key.strip() else base_cfg.api_key
    cfg = replace(
        base_cfg,
        host=(args.host or "").strip() or "127.0.0.1",
        port=args.port,
        allow_lan=bool(args.lan),
        api_key=resolved_key,
    )

    logger = configure_logging(cfg.log_level)
    try:
        validate_network_binding(
            cfg.host,
            cfg.allow_lan,
            cfg.api_key,
            client_keys=cfg.client_keys,
            device_keys=cfg.device_keys,
        )
    except ValueError as exc:
        logger.error("Startup validation failed: %s", exc)
        sys.exit(1)

    app = create_app(config=cfg)
    uvicorn.run(
        app,
        host=cfg.host,
        port=cfg.port,
        workers=1,
        log_level=cfg.log_level.lower(),
    )


if __name__ == "__main__":
    main()
