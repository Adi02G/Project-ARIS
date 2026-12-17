"""api/routes.py — Endpoint handlers for ARIS 2.0 API.

Implements:
- GET  /health          — Process liveness and non-invasive backend readiness
- POST /v1/chat         — Assistant chat execution via headless Orchestrator
- POST /v1/transcribe   — Audio transcription via AudioAgent
- POST /v1/synthesize   — Text-to-speech WAV synthesis via headless Piper helper
- POST /v1/vision       — Image analysis via VisionModel
"""

import logging
import socket
import time
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
import anyio

from api.schemas import (
    HealthResponse,
    ChatRequest,
    ChatResponse,
    SensorEventRequest,
    SensorEventResponse,
    SynthesizeRequest,
    TranscribeResponse,
    VisionResponse,
)
from agents.audio_agent import InvalidVoiceModelError, resolve_piper_voice_model
from api.adapters import (
    ClientIdentity,
    ForbiddenError,
    ReplyAccumulator,
    InferenceLockManager,
    require_scope,
    safe_upload_file,
    validate_audio_content,
    validate_image_content,
    APIError,
    MalformedInputError,
)
from memory.memory_interface import SessionOwnershipError
from memory.memory_manager import authorize_session

logger = logging.getLogger("aris_api")
router = APIRouter()


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------

def get_lock_manager(request: Request) -> InferenceLockManager:
    return request.app.state.lock_manager


def get_orchestrator(request: Request):
    return getattr(request.app.state, "orchestrator", None)


def get_audio_agent(request: Request):
    return getattr(request.app.state, "audio_agent", None)


def get_vision_model(request: Request):
    return getattr(request.app.state, "vision_model", None)


def get_synthesize_func(request: Request):
    return getattr(request.app.state, "synthesize_func", None)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/health", response_model=HealthResponse)
async def health(
    request: Request,
    lock_mgr: InferenceLockManager = Depends(get_lock_manager)
):
    """Report API process health and non-invasive backend readiness."""
    backend_ready = None

    # Non-invasive probe: check if Ollama port (11434) is open without loading models
    ollama_host = "127.0.0.1"
    ollama_port = 11434
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.3)
        res = sock.connect_ex((ollama_host, ollama_port))
        sock.close()
        backend_ready = (res == 0)
    except Exception:
        backend_ready = False

    return HealthResponse(
        status="ok",
        app="ARIS 2.0 API",
        version="2.0.0",
        backend_ready=backend_ready,
        single_client_active=lock_mgr.is_locked,
        notes="ARIS headless server for physical client integration (Phase 2 single-client)."
    )


@router.post("/v1/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    request: Request,
    client: ClientIdentity = Depends(require_scope("chat")),
    lock_mgr: InferenceLockManager = Depends(get_lock_manager),
    orchestrator=Depends(get_orchestrator)
):
    """Execute assistant chat request through the existing Orchestrator with session ownership."""
    if orchestrator is None:
        raise APIError(503, "backend_unavailable", "Orchestrator is not initialized on this server.")

    resolved_session_id = req.session_id if req.session_id else f"{client.client_id}:default"
    start_time = time.perf_counter()

    async with lock_mgr.acquire_timeout(timeout=10.0):
        mem_mgr = getattr(orchestrator, "memory_manager", None)
        if mem_mgr is not None and hasattr(mem_mgr, "get_session"):
            try:
                authorize_session(
                    mem_mgr,
                    session_id=resolved_session_id,
                    client_id=client.client_id,
                    client_type=client.client_type,
                    allow_create=True,
                )
            except SessionOwnershipError as exc:
                raise ForbiddenError(str(exc)) from exc

        def _run_orchestrator() -> str:
            accumulator = ReplyAccumulator()
            old_stream = orchestrator.stream_text_callback
            old_tts = orchestrator.tts_enqueue_callback

            orchestrator.stream_text_callback = accumulator.on_text_chunk
            orchestrator.tts_enqueue_callback = accumulator.on_tts_enqueue

            try:
                orchestrator.handle_request(
                    req.message,
                    session_id=resolved_session_id,
                    client_id=client.client_id,
                    client_type=client.client_type,
                    client_scopes=client.scopes,
                )
                return accumulator.get_reply()
            finally:
                orchestrator.stream_text_callback = old_stream
                orchestrator.tts_enqueue_callback = old_tts

        reply = await anyio.to_thread.run_sync(_run_orchestrator)

    duration_ms = (time.perf_counter() - start_time) * 1000.0

    return ChatResponse(
        reply=reply,
        session_id=resolved_session_id,
        duration_ms=round(duration_ms, 2)
    )


@router.post("/v1/transcribe", response_model=TranscribeResponse)
async def transcribe(
    request: Request,
    file: UploadFile = File(...),
    client: ClientIdentity = Depends(require_scope("transcribe")),
    lock_mgr: InferenceLockManager = Depends(get_lock_manager),
    audio_agent=Depends(get_audio_agent)
):
    """Transcribe uploaded audio file (WAV or MP3) using existing AudioAgent.

    Upload is streamed to disk outside the repo and size-capped (max 10MB) before
    the inference lock is acquired.
    """
    if audio_agent is None:
        raise APIError(503, "backend_unavailable", "AudioAgent is not initialized on this server.")

    max_audio_bytes = 10 * 1024 * 1024  # 10MB

    start_time = time.perf_counter()

    # Stream and validate outside lock
    async with safe_upload_file(file, max_bytes=max_audio_bytes, validator=validate_audio_content) as temp_path:
        # Acquire inference lock only for model execution
        async with lock_mgr.acquire_timeout(timeout=10.0):
            text = await anyio.to_thread.run_sync(audio_agent.transcribe, temp_path)

    duration_ms = (time.perf_counter() - start_time) * 1000.0

    return TranscribeResponse(
        text=text,
        duration_ms=round(duration_ms, 2)
    )


@router.post("/v1/synthesize")
async def synthesize(
    req: SynthesizeRequest,
    request: Request,
    client: ClientIdentity = Depends(require_scope("synthesize")),
    lock_mgr: InferenceLockManager = Depends(get_lock_manager),
    synthesize_func=Depends(get_synthesize_func)
):
    """Synthesize text into 16-bit 22.05kHz mono WAV audio bytes using headless Piper helper."""
    if synthesize_func is None:
        raise APIError(503, "backend_unavailable", "Speech synthesizer is not initialized on this server.")

    try:
        resolved_model = resolve_piper_voice_model(req.voice_model)
    except InvalidVoiceModelError as exc:
        raise APIError(400, "invalid_voice_model", str(exc)) from exc

    canonical_voice_model = f"piper/{resolved_model.name}"

    async with lock_mgr.acquire_timeout(timeout=10.0):
        try:
            if req.voice_model is not None:
                wav_bytes = await anyio.to_thread.run_sync(synthesize_func, req.text, canonical_voice_model)
            else:
                wav_bytes = await anyio.to_thread.run_sync(synthesize_func, req.text)
        except InvalidVoiceModelError as exc:
            raise APIError(400, "invalid_voice_model", str(exc)) from exc
        except Exception:
            logger.exception("Speech synthesis failed cleanly without leaking path details.")
            raise APIError(500, "synthesis_failed", "Speech synthesis failed.")

    if not wav_bytes:
        raise APIError(500, "synthesis_failed", "Synthesizer produced empty audio output.")

    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={"Content-Disposition": 'inline; filename="synthesized.wav"'}
    )


@router.post("/v1/vision", response_model=VisionResponse)
async def vision(
    request: Request,
    file: UploadFile = File(...),
    prompt: str = Form("Describe what you see in detail."),
    client: ClientIdentity = Depends(require_scope("vision")),
    lock_mgr: InferenceLockManager = Depends(get_lock_manager),
    vision_model=Depends(get_vision_model)
):
    """Analyze uploaded image (PNG, JPEG, WebP) using existing VisionModel.

    Upload is streamed to disk outside the repo and size-capped (max 5MB) before
    the inference lock is acquired.
    """
    if vision_model is None:
        raise APIError(503, "backend_unavailable", "Vision model is not initialized on this server.")

    clean_prompt = prompt.strip()
    if not clean_prompt:
        clean_prompt = "Describe what you see in detail."

    max_image_bytes = 5 * 1024 * 1024  # 5MB

    start_time = time.perf_counter()

    # Stream and validate outside lock
    async with safe_upload_file(file, max_bytes=max_image_bytes, validator=validate_image_content) as temp_path:
        # Acquire inference lock only for vision model inference
        async with lock_mgr.acquire_timeout(timeout=10.0):
            description = await anyio.to_thread.run_sync(vision_model.analyze_image, temp_path, clean_prompt)

    duration_ms = (time.perf_counter() - start_time) * 1000.0

    return VisionResponse(
        description=description,
        duration_ms=round(duration_ms, 2)
    )


@router.post("/v1/sensors/events", response_model=SensorEventResponse)
async def ingest_sensor_event(
    req: SensorEventRequest,
    request: Request,
    client: ClientIdentity = Depends(require_scope("sensors:write")),
    orchestrator=Depends(get_orchestrator),
):
    """Persist an authenticated hardware sensor event without acquiring the inference lock."""
    mem_mgr = getattr(orchestrator, "memory_manager", None) if orchestrator is not None else None
    if mem_mgr is None:
        mem_mgr = getattr(request.app.state, "memory_manager", None)
    if mem_mgr is None or not hasattr(mem_mgr, "record_sensor_event"):
        raise APIError(503, "backend_unavailable", "Memory storage is not initialized on this server.")

    event_id = await anyio.to_thread.run_sync(
        mem_mgr.record_sensor_event,
        client.client_id,
        req.sensor_type,
        req.payload,
        req.timestamp,
    )

    return SensorEventResponse(
        status="recorded",
        event_id=event_id,
        client_id=client.client_id,
        sensor_type=req.sensor_type,
    )
