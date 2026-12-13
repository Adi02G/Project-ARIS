"""server.py — Standalone headless FastAPI entry point for ARIS 2.0 API.

Exposes ARIS's existing AI capabilities to physical clients (ESP32-S3 over Wi-Fi).
Phase 2 Single-Client Policy: Supports one active API client at a time.

Key guarantees:
- Completely headless: Does not launch Tkinter, GUI loops, or open laptop speakers.
- Single-client inference locking: Serializes model-intensive requests.
- Secure network binding: Loopback (127.0.0.1) by default; LAN binding requires
  both explicit --lan opt-in and a non-empty ARIS_API_KEY environment variable (or --api-key).
- Privacy & security: Sanitized errors, no prompt/audio/image/secret logging.
"""

import argparse
from contextlib import asynccontextmanager
import json
import logging
import os
import secrets
import sys
import time
import uuid
from typing import Any, List, Optional, Tuple

import anyio
import uvicorn
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.adapters import (
    CLIENT_TYPE_DEFAULT_SCOPES,
    ClientIdentity,
    InferenceLockManager,
    LEGACY_API_SCOPES,
    APIError,
)
from api.routes import router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [ARIS_API] %(message)s",
)
logger = logging.getLogger("aris_api")


def _parse_client_keys_source(raw_keys: Any) -> List[Tuple[str, ClientIdentity]]:
    """Parse server-side client credential registry without logging secret values."""
    if raw_keys is None:
        return []
    if isinstance(raw_keys, str):
        stripped = raw_keys.strip()
        if not stripped:
            return []
        try:
            raw_keys = json.loads(stripped)
        except Exception as exc:
            raise ValueError("Invalid ARIS_CLIENT_KEYS JSON configuration.") from exc

    entries: List[Tuple[str, ClientIdentity]] = []
    if isinstance(raw_keys, dict):
        for k, meta in raw_keys.items():
            if not isinstance(meta, dict):
                raise ValueError("Each client key configuration entry must be an object.")
            if "api_key" in meta:
                secret_val = str(meta["api_key"] or "").strip()
                client_id = str(meta.get("client_id") or k).strip()
            else:
                secret_val = str(k or "").strip()
                client_id = str(meta.get("client_id") or "").strip()
            client_type = str(meta.get("client_type") or "api_client").strip()
            if not secret_val or not client_id:
                raise ValueError("Client credential entry requires non-empty key and client_id.")
            if client_type not in CLIENT_TYPE_DEFAULT_SCOPES and "scopes" not in meta:
                raise ValueError(f"Unknown client_type '{client_type}' without explicit scopes.")
            raw_scopes = meta.get("scopes")
            scopes = (
                frozenset(str(s).strip() for s in raw_scopes if str(s).strip())
                if raw_scopes is not None
                else CLIENT_TYPE_DEFAULT_SCOPES[client_type]
            )
            entries.append((secret_val, ClientIdentity(client_id=client_id, client_type=client_type, scopes=scopes)))
        return entries

    raise ValueError("ARIS_CLIENT_KEYS / client_keys must be a JSON object mapping.")


def load_client_registry(
    api_key: Optional[str] = None,
    client_keys: Optional[Any] = None,
) -> List[Tuple[str, ClientIdentity]]:
    """Build combined server-side credential registry preserving legacy ARIS_API_KEY."""
    source = client_keys if client_keys is not None else os.environ.get("ARIS_CLIENT_KEYS")
    registry = _parse_client_keys_source(source)
    if api_key and api_key.strip():
        registry.append((
            api_key.strip(),
            ClientIdentity(
                client_id="api_default",
                client_type="api_client",
                scopes=LEGACY_API_SCOPES,
            ),
        ))
    return registry


def validate_network_binding(
    host: str,
    allow_lan: bool,
    api_key: Optional[str],
    client_keys: Optional[Any] = None,
) -> None:
    """Validate host binding and security constraints before server startup."""
    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    if not is_loopback:
        if not allow_lan:
            raise ValueError(
                f"Binding to non-loopback address '{host}' requires explicit operator opt-in via the '--lan' CLI flag or ARIS_ALLOW_LAN=true."
            )
        has_legacy_key = bool(api_key and api_key.strip())
        has_client_keys = bool(load_client_registry(api_key=None, client_keys=client_keys))
        if not (has_legacy_key or has_client_keys):
            raise ValueError(
                f"Binding to non-loopback address '{host}' requires a non-empty ARIS_API_KEY or ARIS_CLIENT_KEYS environment variable. Refusing to start insecure server on LAN."
            )


async def shutdown_headless_backends(fastapi_app: FastAPI, timeout: float = 5.0) -> None:
    """Safely shut down Orchestrator, FactExtractor workers, and SQLite connections."""
    if getattr(fastapi_app.state, "backends_closed", False):
        return
    fastapi_app.state.backends_closed = True

    orch = getattr(fastapi_app.state, "orchestrator", None)
    if orch is None or not (hasattr(orch, "close") and callable(orch.close)):
        return

    lock_mgr = getattr(fastapi_app.state, "lock_manager", None)

    async def _close_orch():
        await anyio.to_thread.run_sync(orch.close)

    if lock_mgr is not None and hasattr(lock_mgr, "acquire_timeout"):
        try:
            async with lock_mgr.acquire_timeout(timeout=timeout):
                await _close_orch()
            return
        except Exception as lock_err:
            logger.warning(f"Shutdown lock wait warning; proceeding to close backends: {lock_err}")

    try:
        await _close_orch()
    except Exception as e:
        logger.error(f"Error closing orchestrator during API shutdown: {e}")


def create_app(
    orchestrator=None,
    audio_agent=None,
    vision_model=None,
    synthesize_func=None,
    api_key: Optional[str] = None,
    lock_manager: Optional[InferenceLockManager] = None,
    client_keys: Optional[Any] = None,
    memory_manager=None,
) -> FastAPI:
    """Factory creating and configuring the ARIS 2.0 FastAPI application."""
    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        fastapi_app.state.backends_closed = False
        try:
            yield
        finally:
            await shutdown_headless_backends(fastapi_app)

    app = FastAPI(
        title="ARIS 2.0 API Server",
        version="2.0.0",
        description="Headless API server exposing ARIS capabilities for physical clients.",
        lifespan=lifespan,
    )

    app.state.lock_manager = lock_manager or InferenceLockManager()
    app.state.orchestrator = orchestrator
    app.state.audio_agent = audio_agent
    app.state.vision_model = vision_model
    app.state.synthesize_func = synthesize_func
    app.state.api_key = api_key if (api_key and api_key.strip()) else None
    app.state.client_registry = load_client_registry(api_key=api_key, client_keys=client_keys)
    app.state.auth_enabled = len(app.state.client_registry) > 0
    app.state.memory_manager = memory_manager
    app.state.backends_closed = False

    @app.middleware("http")
    async def security_and_logging_middleware(request: Request, call_next):
        req_id = uuid.uuid4().hex[:8]
        start_time = time.perf_counter()

        path = request.url.path
        registry = request.app.state.client_registry
        auth_enabled = request.app.state.auth_enabled

        # Constant-time authentication guard (exempt /health liveness probe)
        if auth_enabled and path != "/health":
            provided_key = request.headers.get("X-ARIS-API-Key", "")
            matched_identity: Optional[ClientIdentity] = None
            if provided_key:
                for secret_val, identity in registry:
                    if secrets.compare_digest(provided_key, secret_val):
                        matched_identity = identity
            if matched_identity is None:
                logger.warning(f"[{req_id}] 401 Unauthorized: {request.method} {path}")
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"error": {"code": "unauthorized", "message": "Invalid or missing API key."}},
                )
            request.state.client = matched_identity
        elif not auth_enabled:
            request.state.client = ClientIdentity(
                client_id="api_default",
                client_type="api_client",
                scopes=LEGACY_API_SCOPES,
            )

        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            logger.error(
                f"[{req_id}] 500 Uncaught Exception: {request.method} {path} ({duration_ms:.1f}ms): {exc}",
                exc_info=True,
            )
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={"error": {"code": "internal_error", "message": "An internal server error occurred."}},
            )

        duration_ms = (time.perf_counter() - start_time) * 1000.0
        logger.info(f"[{req_id}] {request.method} {path} status={response.status_code} duration={duration_ms:.1f}ms")
        return response

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        msg = errors[0].get("msg", "Invalid request parameters.") if errors else "Invalid request parameters."
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"error": {"code": "validation_error", "message": msg}},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "HTTP request error."
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "http_error", "message": detail}},
        )

    app.include_router(router)
    return app


def load_system_prompt() -> str:
    """Load system prompt from config.json if available, or use default."""
    config_path = "config.json"
    default_prompt = (
        "You are ARIS (Artificial Responsive Intelligence System), an offline-first multimodal AI assistant. "
        "Personality: Helpful, intelligent, concise, responsive. Style: Clear and direct. Short sentences. "
        "Friendly and proactive. If no tool is needed, reply normally."
    )

    if os.path.exists(config_path):
        try:
            import json
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            prompt = cfg.get("system_prompt", default_prompt)
            extras = cfg.get("system_prompt_extras", "")
            if extras:
                prompt += f"\n\n{extras}"
            return prompt
        except Exception as e:
            logger.warning(f"Could not load system prompt from {config_path}: {e}")

    return default_prompt


def initialize_headless_backends():
    """Initialize real ARIS backends headlessly without Tkinter or audio hardware."""
    logger.info("Initializing headless ARIS components...")

    from core.state_manager import StateManager, SilentSoundManager
    from core.llm_manager import LLMManager, DEFAULT_OLLAMA_OPTIONS
    from memory.memory_manager import MemoryManager
    from memory.sqlite_memory import SQLiteMemoryStore
    from core.vision_models import OllamaVisionModel
    from core.intent_router import IntentRouter
    from core.orchestrator import Orchestrator
    from agents.audio_agent import AudioAgent, synthesize_wav

    sound_mgr = SilentSoundManager()
    state_mgr = StateManager(sound_manager=sound_mgr)

    llm_opts = {**DEFAULT_OLLAMA_OPTIONS, "keep_alive": -1}
    llm_mgr = LLMManager(options=llm_opts)

    memory_store = SQLiteMemoryStore()
    memory_mgr = MemoryManager(store=memory_store)

    vision_mdl = OllamaVisionModel()
    intent_rtr = IntentRouter(llm_manager=llm_mgr)
    system_prompt = load_system_prompt()

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt=system_prompt,
        intent_router=intent_rtr,
        memory_manager=memory_mgr,
        stream_text_callback=None,
        tts_enqueue_callback=None,
    )

    audio_agent = AudioAgent()

    logger.info("Headless ARIS components successfully initialized.")
    return orchestrator, audio_agent, vision_mdl, synthesize_wav


def main():
    """CLI entry point for starting the ARIS 2.0 API server."""
    parser = argparse.ArgumentParser(description="ARIS 2.0 Headless API Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument(
        "--lan",
        action="store_true",
        default=os.environ.get("ARIS_ALLOW_LAN", "").lower() in ("1", "true", "yes"),
        help="Allow binding to non-loopback LAN address (requires ARIS_API_KEY environment variable or --api-key)",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="API key for authenticating requests (falls back to ARIS_API_KEY environment variable)",
    )
    args = parser.parse_args()

    api_key = args.api_key if args.api_key is not None else os.environ.get("ARIS_API_KEY")

    try:
        validate_network_binding(args.host, args.lan, api_key)
    except ValueError as e:
        logger.error(f"Startup validation failed: {e}")
        sys.exit(1)

    try:
        orch, audio, vision, synth = initialize_headless_backends()
    except Exception as e:
        logger.error(f"Failed to initialize headless backends: {e}")
        sys.exit(1)

    app = create_app(
        orchestrator=orch,
        audio_agent=audio,
        vision_model=vision,
        synthesize_func=synth,
        api_key=api_key,
    )

    logger.info(f"Starting ARIS 2.0 server on http://{args.host}:{args.port} (Single-Client Phase 2)")
    uvicorn.run(app, host=args.host, port=args.port, workers=1, access_log=False)


if __name__ == "__main__":
    main()

