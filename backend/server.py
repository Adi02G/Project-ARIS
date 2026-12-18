"""FastAPI + WebSocket backend server for ARIS (Phases 1–5)."""

import os

# Bound native BLAS/MKL thread arenas before importing numpy/scipy/ctranslate2
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_DISABLE_FAST_MM", "1")

import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import inspect
import json
import logging
import math
from pathlib import Path
import secrets
import sys
import threading
import time
from typing import Any, Dict, FrozenSet, List, Optional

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
from backend.audio_service import AudioService, STTQueueFullError
from backend.config import (
    BackendConfig,
    LOOPBACK_HOSTS,
    configure_logging,
    validate_network_binding,
    validate_tls_config,
)
from backend.connection_manager import ConnectionManager, DuplicateConnectionError
from backend.device_manager import DeviceManager, TelemetryValidationError
from backend.expression_manager import ExpressionManager, SystemState
from backend.rate_limiter import SlidingWindowRateLimiter, extract_client_ip
from backend.security import (
    WEB_DEFAULT_SCOPES,
    WebSocketTicketStore,
    authorize_device_connection,
    build_allowed_origin_set,
    build_auth_registries,
    extract_origin_from_referer,
    is_allowed_origin,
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

    @field_validator("action")
    @classmethod
    def _validate_action(cls, value: str) -> str:
        clean = (value or "").strip().lower()
        if clean not in ("play", "pause", "resume", "stop"):
            raise ValueError("Action must be one of: play, pause, resume, stop.")
        return clean


class SessionHistoryResponse(BaseModel):
    """Response payload for authenticated session conversation history."""

    session_id: str
    owner_client_id: str
    turns: List[Dict[str, Any]]


def _resolve_preload_stt(raw: Optional[str], default: bool = True) -> bool:
    """Validate ARIS_PRELOAD_STT boolean string safely (default: True)."""
    if raw is None or not str(raw).strip():
        return default
    clean = str(raw).strip().lower()
    if clean in ("1", "true", "yes", "on"):
        return True
    if clean in ("0", "false", "no", "off"):
        return False
    logging.getLogger("aris.backend").warning(
        "Invalid ARIS_PRELOAD_STT value ignored; using default=%s.",
        default,
    )
    return default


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
    native_tls_active = validate_tls_config(
        host=cfg.host,
        allow_lan=cfg.allow_lan,
        tls_enabled=cfg.tls_enabled,
        ssl_certfile=cfg.ssl_certfile,
        ssl_keyfile=cfg.ssl_keyfile,
        ssl_ca_certs=cfg.ssl_ca_certs,
        behind_tls_proxy=cfg.behind_tls_proxy,
        require_tls_on_lan=cfg.require_tls_on_lan,
    )
    effective_tls = bool(native_tls_active or cfg.behind_tls_proxy)
    logger = configure_logging(cfg.log_level)

    is_loopback_bind = (cfg.host or "").strip() in LOOPBACK_HOSTS
    if (cfg.allow_lan or not is_loopback_bind) and not effective_tls:
        logger.warning(
            "SECURITY WARNING: Non-loopback/LAN mode started without TLS (cleartext HTTP/WS). "
            "Configure ARIS_SSL_CERTFILE+ARIS_SSL_KEYFILE or ARIS_BEHIND_TLS_PROXY=true for encrypted LAN transport."
        )

    client_registry, device_registry = build_auth_registries(
        api_key=cfg.api_key,
        client_keys=cfg.client_keys,
        device_keys=cfg.device_keys,
    )
    auth_enabled = len(client_registry) > 0 or len(device_registry) > 0
    allowed_device_ids = tuple(cfg.allowed_device_ids)
    allowed_origin_set = build_allowed_origin_set(
        cfg.allowed_origins,
        port=cfg.port,
        tls_enabled=effective_tls,
    )
    ticket_store = WebSocketTicketStore(ticket_ttl_seconds=cfg.ws_ticket_ttl_seconds)
    rate_limiter = SlidingWindowRateLimiter()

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
                preload_stt = _resolve_preload_stt(os.environ.get("ARIS_PRELOAD_STT"), default=True)
                init_sig = inspect.signature(aud_svc.initialize)
                accepts_preload_stt = "preload_stt" in init_sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in init_sig.parameters.values()
                )
                if accepts_preload_stt:
                    aud_svc.initialize(preload_tts=True, preload_stt=preload_stt)
                else:
                    aud_svc.initialize(preload_tts=True)
            except Exception as exc:
                logger.exception("Failed to initialize ARIS backend components: %s", exc)
        yield
        logger.info("Shutting down ARIS backend...")
        if hasattr(aud_svc, "shutdown"):
            aud_svc.shutdown()
        aris_bridge.shutdown()

    app = FastAPI(
        title="ARIS Backend Server",
        version=__version__,
        description="FastAPI + WebSocket bridge connecting ARIS AI agent, Web UI, and ESP32-S3 hardware.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(allowed_origin_set),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-ARIS-API-Key",
            "X-ARIS-Device-Token",
            "X-ARIS-Client-Token",
            "X-ARIS-CSRF-Token",
        ],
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
    app.state.rate_limiter = rate_limiter

    def _is_request_https(request: Request) -> bool:
        """Determine whether the current request arrived over TLS (native or trusted proxy)."""
        if native_tls_active or request.url.scheme.lower() == "https":
            return True
        if cfg.behind_tls_proxy:
            forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
            if forwarded_proto == "https":
                return True
        return False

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

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, _exc: Exception):
        logger.exception("Unhandled error during %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    def _rate_limit_response(detail: str, retry_after: float) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": detail},
            headers={"Retry-After": str(max(1, int(math.ceil(retry_after))))},
        )

    @app.middleware("http")
    async def auth_and_request_logging(request: Request, call_next):
        path = request.url.path
        method = request.method.upper()
        client_ip = extract_client_ip(request)
        is_state_changing = method in ("POST", "PUT", "PATCH", "DELETE")

        if is_state_changing:
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                logger.warning("Blocked cross-site %s %s request (Sec-Fetch-Site).", method, path)
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-site state-changing request rejected."},
                )

            origin_hdr = request.headers.get("origin")
            if origin_hdr is not None and not is_allowed_origin(origin_hdr, allowed_origin_set):
                logger.warning("Blocked disallowed Origin on %s %s.", method, path)
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Origin not allowed for state-changing request."},
                )

            cookie_client_tok = request.cookies.get("aris_client_token")
            if cookie_client_tok is not None:
                if origin_hdr is None:
                    referer_hdr = request.headers.get("referer")
                    if referer_hdr is not None:
                        ref_origin = extract_origin_from_referer(referer_hdr)
                        if not is_allowed_origin(ref_origin, allowed_origin_set):
                            logger.warning("Blocked disallowed Referer on cookie-authenticated %s %s.", method, path)
                            return JSONResponse(
                                status_code=status.HTTP_403_FORBIDDEN,
                                content={"detail": "Referer not allowed for state-changing request."},
                            )

                header_api_or_dev = False
                if auth_enabled:
                    dev_tok = request.headers.get("X-ARIS-Device-Token", "")
                    api_hdr = request.headers.get("X-ARIS-API-Key", "")
                    header_api_or_dev = bool(
                        match_secret(dev_tok, device_registry)
                        or match_secret(api_hdr, device_registry)
                        or match_secret(api_hdr, client_registry)
                    )

                if not header_api_or_dev:
                    hdr_client_tok = request.headers.get("X-ARIS-Client-Token")
                    client_tok_ok = bool(
                        hdr_client_tok
                        and secrets.compare_digest(hdr_client_tok.strip(), cookie_client_tok.strip())
                    )
                    csrf_ok = ticket_store.verify_csrf_token(
                        request.cookies.get("aris_csrf_token"),
                        request.headers.get("X-ARIS-CSRF-Token"),
                    )
                    if not (client_tok_ok or csrf_ok):
                        logger.warning("Blocked cookie-authenticated %s %s missing anti-CSRF token.", method, path)
                        return JSONResponse(
                            status_code=status.HTTP_403_FORBIDDEN,
                            content={"detail": "CSRF validation failed for cookie-authenticated request."},
                        )

        is_public = path in ("/", "/api/health", "/api/auth/csrf") or path.startswith("/static/")
        resolved: Optional[ClientIdentity] = None
        if not is_public:
            if auth_enabled:
                auth_blocked, auth_retry = rate_limiter.is_limited(
                    f"auth_fail:ip:{client_ip}",
                    limit=cfg.auth_rate_limit_attempts,
                    window_seconds=cfg.auth_rate_limit_window_seconds,
                )
                if auth_blocked:
                    logger.warning("Throttled brute-force auth attempts: ip=%s path=%s", client_ip, path)
                    return _rate_limit_response(
                        "Too many failed authentication attempts. Please try again later.",
                        auth_retry,
                    )

            resolved = _authenticate_http_request(request)
            if resolved is not None:
                request.state.client = resolved
            elif auth_enabled:
                rate_limiter.record_event(
                    f"auth_fail:ip:{client_ip}",
                    window_seconds=cfg.auth_rate_limit_window_seconds,
                )
                blocked_now, auth_retry = rate_limiter.is_limited(
                    f"auth_fail:ip:{client_ip}",
                    limit=cfg.auth_rate_limit_attempts,
                    window_seconds=cfg.auth_rate_limit_window_seconds,
                )
                logger.warning("Unauthorized HTTP request: %s %s ip=%s", method, path, client_ip)
                if blocked_now:
                    return _rate_limit_response(
                        "Too many failed authentication attempts. Please try again later.",
                        auth_retry,
                    )
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Invalid or missing API key."},
                )

        if path.startswith("/api/auth/"):
            auth_rl_key = (
                f"auth_ep:client:{resolved.client_id}"
                if resolved is not None
                else f"auth_ep:ip:{client_ip}"
            )
            allowed_auth, retry_after = rate_limiter.check_and_record(
                auth_rl_key,
                limit=cfg.auth_rate_limit_attempts,
                window_seconds=cfg.auth_rate_limit_window_seconds,
            )
            if not allowed_auth:
                logger.warning("Auth endpoint rate limit exceeded: key=%s path=%s", auth_rl_key, path)
                return _rate_limit_response(
                    "Authentication rate limit exceeded. Please slow down.",
                    retry_after,
                )
        elif not is_public:
            http_rl_key = (
                f"http:client:{resolved.client_id}"
                if resolved is not None
                else f"http:ip:{client_ip}"
            )
            allowed_http, retry_after = rate_limiter.check_and_record(
                http_rl_key,
                limit=cfg.http_rate_limit_requests,
                window_seconds=cfg.http_rate_limit_window_seconds,
            )
            if not allowed_http:
                logger.warning("HTTP rate limit exceeded: key=%s path=%s", http_rl_key, path)
                return _rate_limit_response(
                    "Rate limit exceeded. Please slow down.",
                    retry_after,
                )

        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled exception while serving %s %s", method, path)
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={"detail": "Internal server error."},
            )
        minted = getattr(request.state, "minted_client_token", None)
        should_set_cookie = (
            minted
            and not request.cookies.get("aris_client_token")
            and (path == "/api/auth/ws-ticket" or request.headers.get("origin") is not None)
        )
        if should_set_cookie:
            response.set_cookie(
                key="aris_client_token",
                value=minted,
                httponly=True,
                secure=_is_request_https(request),
                samesite="lax",
                path="/",
            )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        logger.info("HTTP %s %s -> %d (%.1fms)", method, path, response.status_code, elapsed_ms)
        return response

    class _MaxBodySizeMiddleware:
        """Pure ASGI middleware bounding non-multipart HTTP request bodies without consuming FastAPI state."""

        def __init__(self, asgi_app, max_bytes: int) -> None:
            self.asgi_app = asgi_app
            self.max_bytes = max_bytes

        async def __call__(self, scope, receive, send) -> None:
            if scope.get("type") != "http" or scope.get("method", "").upper() not in ("POST", "PUT", "PATCH", "DELETE"):
                await self.asgi_app(scope, receive, send)
                return

            headers = {k.lower(): v for k, v in scope.get("headers", ())}
            ctype = headers.get(b"content-type", b"").decode("latin-1").lower()
            if "multipart/form-data" in ctype:
                await self.asgi_app(scope, receive, send)
                return

            req_path = scope.get("path", "")
            req_method = scope.get("method", "").upper()

            if b"content-length" in headers:
                raw_cl = headers[b"content-length"].decode("latin-1").strip()
                try:
                    parsed_cl = int(raw_cl)
                except ValueError:
                    parsed_cl = -1
                if parsed_cl < 0:
                    resp = JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Invalid Content-Length header."},
                    )
                    await resp(scope, receive, send)
                    return
                if parsed_cl > self.max_bytes:
                    logger.warning(
                        "Rejected oversized HTTP body: %s %s content_length=%d limit=%d",
                        req_method,
                        req_path,
                        parsed_cl,
                        self.max_bytes,
                    )
                    resp = JSONResponse(
                        status_code=413,
                        content={"detail": f"Request body exceeds maximum allowed size of {self.max_bytes} bytes."},
                    )
                    await resp(scope, receive, send)
                    return

            chunks: list[bytes] = []
            total = 0
            more_body = True
            while more_body:
                msg = await receive()
                if msg.get("type") == "http.disconnect":
                    return
                if msg.get("type") != "http.request":
                    continue
                body_part = msg.get("body", b"")
                total += len(body_part)
                if total > self.max_bytes:
                    logger.warning(
                        "Rejected oversized streamed HTTP body: %s %s limit=%d",
                        req_method,
                        req_path,
                        self.max_bytes,
                    )
                    resp = JSONResponse(
                        status_code=413,
                        content={"detail": f"Request body exceeds maximum allowed size of {self.max_bytes} bytes."},
                    )
                    await resp(scope, receive, send)
                    return
                chunks.append(body_part)
                more_body = bool(msg.get("more_body", False))

            full_body = b"".join(chunks)
            sent_body = False

            async def _replay_receive():
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": full_body, "more_body": False}
                return await receive()

            await self.asgi_app(scope, _replay_receive, send)

    app.add_middleware(_MaxBodySizeMiddleware, max_bytes=cfg.max_json_body_bytes)

    async def _synthesize_audio_url(
        text: str,
        speak: bool = True,
        owner_client_id: str = "",
        session_id: Optional[str] = None,
        request: Optional[Request] = None,
    ) -> Optional[str]:
        if not speak or not text or not aud_svc.ready:
            return None
        if request is not None:
            try:
                if await request.is_disconnected():
                    return None
            except Exception:
                pass
        cancel_ev = threading.Event()
        try:
            synth_kwargs: Dict[str, Any] = {
                "owner_client_id": owner_client_id,
                "session_id": session_id,
            }
            try:
                if "cancel_event" in inspect.signature(aud_svc.synthesize_to_cache).parameters:
                    synth_kwargs["cancel_event"] = cancel_ev
            except (TypeError, ValueError):
                pass
            cached = await aud_svc.synthesize_to_cache(
                text,
                **synth_kwargs,
            )
            if request is not None:
                try:
                    if await request.is_disconnected():
                        cancel_ev.set()
                        return None
                except Exception:
                    pass
            if cached is not None:
                return f"/api/audio/{cached.audio_id}.wav"
        except asyncio.CancelledError:
            cancel_ev.set()
            raise
        except Exception as exc:
            logger.warning("TTS synthesis skipped after error: %s", exc)
        return None

    async def _send_media_update(target_client_id: Optional[str]) -> None:
        """Deliver private media_update strictly to the owning Web client."""
        if not target_client_id:
            return
        await conn_mgr.send_to_web(
            target_client_id,
            {
                "type": "media_update",
                **aris_bridge.get_media_status(client_id=target_client_id),
            },
        )

    def _build_device_status_payload(
        scopes: FrozenSet[str],
        *,
        event_device_id: Optional[str] = None,
        connected_flag: Optional[bool] = None,
        reconnect_count: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Build scope-minimized device_status event without internal timing telemetry."""
        can_read_devices = "sensors:read" in scopes or "*" in scopes
        sanitized = dev_mgr.get_sanitized_status()
        payload: Dict[str, Any] = {
            "type": "device_status",
            "connected": connected_flag if connected_flag is not None else (sanitized["connected_count"] > 0),
            "connected_count": sanitized["connected_count"],
            "devices": sanitized["devices"] if can_read_devices else [],
        }
        if can_read_devices:
            if event_device_id is not None:
                payload["device_id"] = event_device_id
            if reconnect_count is not None:
                payload["reconnect_count"] = reconnect_count
        return payload

    async def _broadcast_device_status_scoped(
        *,
        event_device_id: str,
        connected_flag: bool,
        reconnect_count: Optional[int] = None,
    ) -> None:
        """Deliver scoped device_status updates per web client without leaking restricted details."""
        clients = await conn_mgr.get_web_client_scopes()
        for cid, scopes in clients:
            payload = _build_device_status_payload(
                scopes,
                event_device_id=event_device_id,
                connected_flag=connected_flag,
                reconnect_count=reconnect_count,
            )
            await conn_mgr.send_to_web(cid, payload)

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
        client_scopes: Optional[FrozenSet[str]] = None,
        request: Optional[Request] = None,
    ):
        logger.info("Incoming chat message: source=%s length=%d has_image=%s", source, len(message), bool(img_path))
        before_media = aris_bridge.get_media_status(client_id=client_id)
        result = await aris_bridge.process_message(
            message=message,
            source=source,
            session_id=session_id,
            client_id=client_id,
            img_path=img_path,
            client_scopes=client_scopes,
        )
        audio_url = await _synthesize_audio_url(
            result.response,
            speak=speak,
            owner_client_id=client_id or "",
            session_id=result.session_id,
            request=request,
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
        after_media = aris_bridge.get_media_status(client_id=client_id)
        if after_media != before_media or after_media.get("state") in ("PLAYING", "PAUSED"):
            await _send_media_update(client_id)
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
        logger.error("Bridge processing failed: %s", exc)
        raise HTTPException(status_code=500, detail="Internal ARIS processing error.") from exc

    def _require_scope(identity: ClientIdentity, scope: str) -> None:
        if scope not in identity.scopes and "*" not in identity.scopes:
            raise HTTPException(
                status_code=403,
                detail=f"Client '{identity.client_id}' lacks required scope '{scope}'.",
            )

    def _resolve_request_context(
        request: Request,
        clean_source: str,
        required_scope: Optional[str] = None,
    ) -> tuple[ClientIdentity, Optional[str]]:
        identity = _require_http_identity(request, allow_mint_loopback=True)
        if clean_source == "esp32" and identity.client_type not in ("esp32_s3", "device"):
            raise HTTPException(
                status_code=403,
                detail="Authenticated ESP32 device credentials are required for source='esp32'.",
            )
        if required_scope:
            _require_scope(identity, required_scope)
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
            "tls_enabled": effective_tls,
            "timestamp": time.time(),
        }

    @app.get("/api/auth/csrf")
    async def api_issue_csrf_token(request: Request, response: Response) -> Dict[str, Any]:
        """Issue a double-submit CSRF token for browser Web UI requests."""
        existing = request.cookies.get("aris_csrf_token")
        if existing and ticket_store.verify_csrf_token(existing, existing):
            csrf_token = existing
        else:
            csrf_token = ticket_store.issue_csrf_token()
            response.set_cookie(
                key="aris_csrf_token",
                value=csrf_token,
                httponly=False,
                secure=_is_request_https(request),
                samesite="lax",
                path="/",
            )
        return {"csrf_token": csrf_token}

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
    async def api_status(request: Request) -> Dict[str, Any]:
        """Return caller-scoped backend, ARIS agent, device, and media status without cross-client leaks."""
        identity = _require_http_identity(request, allow_mint_loopback=True)
        if (
            "chat" not in identity.scopes
            and "sensors:read" not in identity.scopes
            and "*" not in identity.scopes
        ):
            raise HTTPException(
                status_code=403,
                detail=f"Client '{identity.client_id}' lacks required scope for status inspection.",
            )

        web_ids = await conn_mgr.get_web_client_ids()
        if "sensors:read" in identity.scopes or "*" in identity.scopes:
            device_status = dev_mgr.get_sanitized_status()
        elif identity.client_type in ("esp32_s3", "device"):
            device_status = dev_mgr.get_sanitized_status(allowed_device_id=identity.client_id)
        else:
            raw_dev = dev_mgr.get_sanitized_status()
            device_status = {
                "connected_count": raw_dev["connected_count"],
                "devices": [],
            }

        snap = expr_mgr.get_snapshot()
        return {
            "backend_status": "running",
            "version": __version__,
            "aris_agent": {
                **aris_bridge.get_agent_status(client_id=identity.client_id),
                "audio_ready": aud_svc.ready,
            },
            "web_clients": {
                "connected_count": len(web_ids),
            },
            "esp32_devices": device_status,
            "interaction_state": snap.to_dict(),
            "media": aris_bridge.get_media_status(client_id=identity.client_id),
        }

    @app.get("/api/media/status")
    async def api_media_status(request: Request) -> Dict[str, Any]:
        """Return caller-scoped music playback status and active track metadata."""
        identity = _require_http_identity(request, allow_mint_loopback=True)
        _require_scope(identity, "tools:media")
        return aris_bridge.get_media_status(client_id=identity.client_id)

    @app.post("/api/media/control")
    async def api_media_control(req: MediaControlRequest, request: Request) -> Dict[str, Any]:
        """Execute an owner-verified music play, pause, resume, or stop command."""
        identity = _require_http_identity(request, allow_mint_loopback=True)
        _require_scope(identity, "tools:media")
        try:
            res = await aris_bridge.control_media(
                action=req.action,
                query=req.query,
                client_id=identity.client_id,
            )
        except BridgeForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _send_media_update(identity.client_id)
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
        identity, target_device = _resolve_request_context(request, clean_source, required_scope="vision")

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
                    client_scopes=identity.scopes,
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
        identity, target_device = _resolve_request_context(request, clean_source, required_scope="chat")
        try:
            result, audio_url = await _process_and_route_chat(
                message=req.message,
                source=clean_source,
                session_id=req.session_id,
                client_id=identity.client_id,
                speak=req.speak,
                target_device_id=target_device,
                client_scopes=identity.scopes,
                request=request,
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
    async def api_audio_transcribe(request: Request, file: UploadFile = File(...)) -> Dict[str, Any]:
        """Transcribe uploaded WAV/MP3 audio via existing Faster-Whisper AudioAgent."""
        identity = _require_http_identity(request, allow_mint_loopback=True)
        _require_scope(identity, "transcribe")
        start = time.perf_counter()
        try:
            async with safe_upload_file(
                file,
                max_bytes=MAX_AUDIO_UPLOAD_BYTES,
                validator=validate_audio_content,
            ) as temp_path:
                transcript = await aud_svc.transcribe_file(temp_path)
        except STTQueueFullError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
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
        identity, target_device = _resolve_request_context(request, clean_source, required_scope="transcribe")
        _require_scope(identity, "chat")

        snap_listen = expr_mgr.update(SystemState.LISTENING)
        await _broadcast_state_and_expression(
            snap_listen.state.value,
            snap_listen.expression.value,
            "Transcribing speech...",
        )

        try:
            async with safe_upload_file(
                file,
                max_bytes=MAX_AUDIO_UPLOAD_BYTES,
                validator=validate_audio_content,
            ) as temp_path:
                transcript = await aud_svc.transcribe_file(temp_path)
        except STTQueueFullError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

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
                request=request,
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
                client_scopes=identity.scopes,
                request=request,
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

    async def _send_ws_error(target_id: str, is_device: bool, payload: Dict[str, Any]) -> None:
        if is_device:
            await conn_mgr.send_to_device(target_id, payload)
        else:
            await conn_mgr.send_to_web(target_id, payload)

    def _map_ws_bridge_error(exc: BridgeError) -> Dict[str, Any]:
        if isinstance(exc, BridgeForbiddenError):
            return {"type": "error", "code": "forbidden", "message": str(exc)}
        if isinstance(exc, BridgeTimeoutError):
            return {"type": "error", "code": "timeout", "message": "ARIS request timed out."}
        if isinstance(exc, BridgeUnavailableError):
            return {"type": "error", "code": "unavailable", "message": "ARIS agent is not currently available."}
        logger.warning("WebSocket bridge processing failure: %s", exc)
        return {"type": "error", "code": "processing_error", "message": "Internal ARIS processing error."}

    async def _receive_ws_json_frame(
        websocket: WebSocket,
        *,
        identity_id: str,
        is_device: bool,
        violation_count: int,
    ) -> tuple[Optional[Dict[str, Any]], bool, int]:
        frame = await websocket.receive()
        if frame.get("type") == "websocket.disconnect":
            raise WebSocketDisconnect(int(frame.get("code") or 1000))

        raw_bytes = frame.get("bytes")
        if raw_bytes is not None:
            if len(raw_bytes) > cfg.max_ws_message_bytes:
                logger.warning(
                    "Closing WS connection due to oversized binary frame: target=%s size=%d limit=%d",
                    identity_id,
                    len(raw_bytes),
                    cfg.max_ws_message_bytes,
                )
                await _send_ws_error(
                    identity_id,
                    is_device,
                    {
                        "type": "error",
                        "code": "message_too_large",
                        "message": "WebSocket message exceeds maximum allowed size.",
                    },
                )
                await websocket.close(code=1009)
                return None, True, violation_count
            await _send_ws_error(
                identity_id,
                is_device,
                {
                    "type": "error",
                    "code": "invalid_message_type",
                    "message": "Text JSON frames are required.",
                },
            )
            return None, False, violation_count

        raw_text = frame.get("text")
        if raw_text is None:
            return None, False, violation_count

        payload_len = len(raw_text.encode("utf-8", errors="replace"))
        if payload_len > cfg.max_ws_message_bytes:
            logger.warning(
                "Closing WS connection due to oversized text frame: target=%s size=%d limit=%d",
                identity_id,
                payload_len,
                cfg.max_ws_message_bytes,
            )
            await _send_ws_error(
                identity_id,
                is_device,
                {
                    "type": "error",
                    "code": "message_too_large",
                    "message": "WebSocket message exceeds maximum allowed size.",
                },
            )
            await websocket.close(code=1009)
            return None, True, violation_count

        rl_key = f"ws:device:{identity_id}" if is_device else f"ws:web:{identity_id}"
        allowed, retry_after = rate_limiter.check_and_record(
            rl_key,
            limit=cfg.ws_rate_limit_messages,
            window_seconds=cfg.ws_rate_limit_window_seconds,
        )
        if not allowed:
            violation_count += 1
            logger.warning(
                "WebSocket rate limit exceeded: target=%s violations=%d",
                identity_id,
                violation_count,
            )
            await _send_ws_error(
                identity_id,
                is_device,
                {
                    "type": "error",
                    "code": "rate_limit_exceeded",
                    "message": "Too many WebSocket messages; please slow down.",
                    "retry_after": round(retry_after, 2),
                },
            )
            if violation_count >= 2:
                await websocket.close(code=1008)
                return None, True, violation_count
            return None, False, violation_count

        try:
            data = json.loads(raw_text)
            if not isinstance(data, dict):
                raise ValueError("Payload must be a JSON object.")
        except Exception:
            await _send_ws_error(
                identity_id,
                is_device,
                {"type": "error", "code": "invalid_json", "message": "Invalid JSON message."},
            )
            return None, False, violation_count

        return data, False, violation_count

    @app.websocket("/ws/web")
    async def ws_web(websocket: WebSocket) -> None:
        """WebSocket channel for authenticated ARIS Web UI clients."""
        ws_ip = extract_client_ip(websocket)
        if auth_enabled:
            auth_blocked, _ = rate_limiter.is_limited(
                f"auth_fail:ip:{ws_ip}",
                limit=cfg.auth_rate_limit_attempts,
                window_seconds=cfg.auth_rate_limit_window_seconds,
            )
            if auth_blocked:
                logger.warning("Rejected /ws/web due to repeated auth failures: ip=%s", ws_ip)
                await websocket.close(code=1008)
                return

        # Never accept permanent API keys or tokens in WebSocket URL query strings
        if any(
            websocket.query_params.get(p)
            for p in ("api_key", "device_token", "client_token", "csrf_token")
        ):
            await websocket.close(code=1008)
            return

        sec_fetch_site = (websocket.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            logger.warning("Rejected /ws/web connection (Sec-Fetch-Site=cross-site).")
            await websocket.close(code=1008)
            return

        origin_hdr = websocket.headers.get("origin")
        if origin_hdr is not None and not is_allowed_origin(origin_hdr, allowed_origin_set):
            logger.warning("Rejected /ws/web connection from disallowed Origin.")
            await websocket.close(code=1008)
            return

        ticket = websocket.query_params.get("ticket")
        ws_identity: Optional[ClientIdentity] = None
        if ticket is not None:
            ws_identity = ticket_store.consume_ws_ticket(ticket)
            if ws_identity is None:
                rate_limiter.record_event(
                    f"auth_fail:ip:{ws_ip}",
                    window_seconds=cfg.auth_rate_limit_window_seconds,
                )
                await websocket.close(code=1008)
                return
        elif auth_enabled:
            header_key = websocket.headers.get("X-ARIS-API-Key", "")
            ws_identity = match_secret(header_key, client_registry)
            if ws_identity is None:
                rate_limiter.record_event(
                    f"auth_fail:ip:{ws_ip}",
                    window_seconds=cfg.auth_rate_limit_window_seconds,
                )
                await websocket.close(code=1008)
                return
        else:
            hdr_tok = websocket.headers.get("X-ARIS-Client-Token")
            if origin_hdr is not None:
                # Browser connections with an Origin header must authenticate via single-use ticket or X-ARIS-Client-Token
                ws_identity = ticket_store.resolve_loopback_principal(hdr_tok)
                if ws_identity is None:
                    logger.warning("Rejected /ws/web browser connection without WS ticket or client token header.")
                    await websocket.close(code=1008)
                    return
            else:
                if websocket.cookies.get("aris_client_token") and not hdr_tok:
                    await websocket.close(code=1008)
                    return
                ws_identity = ticket_store.resolve_loopback_principal(hdr_tok)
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
            await conn_mgr.connect_web(
                websocket,
                client_id=client_id,
                reject_duplicate=True,
                scopes=ws_identity.scopes,
            )
        except DuplicateConnectionError:
            logger.warning("Rejected duplicate active WebSocket connection: client_id=%s", client_id)
            await websocket.close(code=1008)
            return

        try:
            snap = expr_mgr.get_snapshot()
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
                _build_device_status_payload(ws_identity.scopes),
            )

            ws_violations = 0
            while True:
                data, should_close, ws_violations = await _receive_ws_json_frame(
                    websocket,
                    identity_id=client_id,
                    is_device=False,
                    violation_count=ws_violations,
                )
                if should_close:
                    break
                if data is None:
                    continue

                msg_type = str(data.get("type") or "").strip().lower()
                if msg_type == "ping":
                    await conn_mgr.send_to_web(client_id, {"type": "pong", "timestamp": time.time()})
                elif msg_type == "chat":
                    if "chat" not in ws_identity.scopes and "*" not in ws_identity.scopes:
                        await conn_mgr.send_to_web(
                            client_id,
                            {"type": "error", "code": "forbidden", "message": "Client lacks 'chat' permission."},
                        )
                        continue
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
                            client_scopes=ws_identity.scopes,
                        )
                    except BridgeError as exc:
                        await conn_mgr.send_to_web(client_id, _map_ws_bridge_error(exc))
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
        ws_ip = extract_client_ip(websocket)
        if auth_enabled:
            auth_blocked, _ = rate_limiter.is_limited(
                f"auth_fail:ip:{ws_ip}",
                limit=cfg.auth_rate_limit_attempts,
                window_seconds=cfg.auth_rate_limit_window_seconds,
            )
            if auth_blocked:
                logger.warning("Rejected /ws/device due to repeated auth failures: ip=%s", ws_ip)
                await websocket.close(code=1008)
                return

        if any(
            websocket.query_params.get(p)
            for p in ("api_key", "device_token", "client_token", "csrf_token")
        ):
            await websocket.close(code=1008)
            return

        # Reject browser-originated WebSocket handshakes; hardware firmware omits Origin
        if websocket.headers.get("origin") is not None or (
            websocket.headers.get("sec-fetch-site") or ""
        ).strip().lower() == "cross-site":
            logger.warning("Rejected /ws/device connection carrying browser Origin/cross-site header.")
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
            rate_limiter.record_event(
                f"auth_fail:ip:{ws_ip}",
                window_seconds=cfg.auth_rate_limit_window_seconds,
            )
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

        await _broadcast_device_status_scoped(
            event_device_id=device_id,
            connected_flag=True,
            reconnect_count=rec.reconnect_count,
        )

        try:
            snap = expr_mgr.get_snapshot()
            await dev_mgr.send_expression_update(
                expression=snap.expression.value,
                state=snap.state.value,
                device_id=device_id,
            )

            dev_violations = 0
            while True:
                data, should_close, dev_violations = await _receive_ws_json_frame(
                    websocket,
                    identity_id=device_id,
                    is_device=True,
                    violation_count=dev_violations,
                )
                if should_close:
                    break
                if data is None:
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
                    if "chat" not in dev_identity.scopes and "*" not in dev_identity.scopes:
                        await conn_mgr.send_to_device(
                            device_id,
                            {"type": "error", "code": "forbidden", "message": "Device lacks 'chat' permission."},
                        )
                        continue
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
                            client_scopes=dev_identity.scopes,
                        )
                    except BridgeError as exc:
                        await conn_mgr.send_to_device(device_id, _map_ws_bridge_error(exc))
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
                await _broadcast_device_status_scoped(
                    event_device_id=device_id,
                    connected_flag=False,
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
    parser.add_argument(
        "--ssl-certfile",
        default=None,
        help="Path to PEM TLS server certificate for HTTPS/WSS (falls back to ARIS_SSL_CERTFILE)",
    )
    parser.add_argument(
        "--ssl-keyfile",
        default=None,
        help="Path to PEM TLS server private key for HTTPS/WSS (falls back to ARIS_SSL_KEYFILE)",
    )
    parser.add_argument(
        "--ssl-ca-certs",
        default=None,
        help="Optional CA bundle PEM path (falls back to ARIS_SSL_CA_CERTS)",
    )
    parser.add_argument(
        "--behind-tls-proxy",
        action="store_true",
        default=base_cfg.behind_tls_proxy,
        help="Trust HTTPS proxy forwarding headers from loopback reverse proxy (ARIS_BEHIND_TLS_PROXY)",
    )
    parser.add_argument(
        "--require-tls-on-lan",
        action="store_true",
        default=base_cfg.require_tls_on_lan,
        help="Refuse LAN binding unless TLS or behind-tls-proxy is configured (ARIS_REQUIRE_TLS_ON_LAN)",
    )
    args = parser.parse_args(argv)

    resolved_key = args.api_key.strip() if isinstance(args.api_key, str) and args.api_key.strip() else base_cfg.api_key
    cert_path = Path(args.ssl_certfile).resolve() if args.ssl_certfile else base_cfg.ssl_certfile
    key_path = Path(args.ssl_keyfile).resolve() if args.ssl_keyfile else base_cfg.ssl_keyfile
    ca_path = Path(args.ssl_ca_certs).resolve() if args.ssl_ca_certs else base_cfg.ssl_ca_certs
    tls_flag = base_cfg.tls_enabled or (cert_path is not None and key_path is not None)
    cfg = replace(
        base_cfg,
        host=(args.host or "").strip() or "127.0.0.1",
        port=args.port,
        allow_lan=bool(args.lan),
        api_key=resolved_key,
        tls_enabled=tls_flag,
        ssl_certfile=cert_path,
        ssl_keyfile=key_path,
        ssl_ca_certs=ca_path,
        behind_tls_proxy=bool(args.behind_tls_proxy),
        require_tls_on_lan=bool(args.require_tls_on_lan),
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
        native_tls_active = validate_tls_config(
            host=cfg.host,
            allow_lan=cfg.allow_lan,
            tls_enabled=cfg.tls_enabled,
            ssl_certfile=cfg.ssl_certfile,
            ssl_keyfile=cfg.ssl_keyfile,
            ssl_ca_certs=cfg.ssl_ca_certs,
            behind_tls_proxy=cfg.behind_tls_proxy,
            require_tls_on_lan=cfg.require_tls_on_lan,
        )
    except ValueError as exc:
        logger.error("Startup validation failed: %s", exc)
        sys.exit(1)

    app = create_app(config=cfg)
    uvicorn_kwargs: Dict[str, Any] = {
        "host": cfg.host,
        "port": cfg.port,
        "workers": 1,
        "log_level": cfg.log_level.lower(),
    }
    if native_tls_active:
        uvicorn_kwargs["ssl_certfile"] = str(cfg.ssl_certfile)
        uvicorn_kwargs["ssl_keyfile"] = str(cfg.ssl_keyfile)
        if cfg.ssl_ca_certs is not None:
            uvicorn_kwargs["ssl_ca_certs"] = str(cfg.ssl_ca_certs)
    uvicorn.run(app, **uvicorn_kwargs)


if __name__ == "__main__":
    main()
