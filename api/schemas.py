"""api/schemas.py — Pydantic request and response schemas for ARIS 2.0 API.

Defines schemas for /health, /v1/chat, /v1/transcribe, /v1/synthesize, and /v1/vision.
Includes strict validation, conservative payload limits, and unified error structures.
"""

import json
import math
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field, field_validator

from agents.audio_agent import InvalidVoiceModelError, validate_piper_voice_model_input


class HealthResponse(BaseModel):
    """Liveness and non-invasive readiness status."""
    status: str = Field(default="ok", description="Process liveness status")
    app: str = Field(default="ARIS 2.0 API", description="Application identifier")
    version: str = Field(default="2.0.0", description="API version")
    backend_ready: Optional[bool] = Field(
        default=None,
        description="Non-invasive backend readiness flag (does not load models)"
    )
    single_client_active: bool = Field(
        default=False,
        description="Whether a request is currently executing under the inference lock"
    )
    notes: str = Field(
        default="ARIS headless server for physical client integration (Phase 2 single-client).",
        description="Operational context and constraints"
    )


class ChatRequest(BaseModel):
    """Chat message request."""
    message: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="User message text (1-2000 characters). Whitespace is stripped."
    )
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.:-]+$",
        description=(
            "Optional client session identifier (1-64 chars: A-Z, a-z, 0-9, _, ., :, -). "
            "Defaults to '{authenticated_client_id}:default'."
        ),
    )

    @field_validator("message")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Message cannot be empty or purely whitespace.")
        return stripped


class ChatResponse(BaseModel):
    """Chat assistant reply."""
    reply: str = Field(..., description="Assistant text response")
    session_id: Optional[str] = Field(
        default=None,
        description="Echoed session identifier if provided"
    )
    duration_ms: Optional[float] = Field(
        default=None,
        description="Request processing duration in milliseconds"
    )


class SynthesizeRequest(BaseModel):
    """Text-to-speech synthesis request."""
    text: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Text to synthesize to 16-bit 22.05kHz mono WAV audio (1-1000 characters)."
    )
    voice_model: Optional[str] = Field(
        default=None,
        max_length=256,
        description="Optional approved Piper ONNX voice model identifier. Defaults to system configured voice."
    )

    @field_validator("voice_model")
    @classmethod
    def validate_voice_model(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        try:
            filename = validate_piper_voice_model_input(v)
        except InvalidVoiceModelError as exc:
            raise ValueError(str(exc)) from exc
        return f"piper/{filename}"

    @field_validator("text")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Text cannot be empty or purely whitespace.")
        return stripped


class TranscribeResponse(BaseModel):
    """Audio transcription response."""
    text: str = Field(..., description="Transcribed speech text")
    duration_ms: Optional[float] = Field(
        default=None,
        description="Transcription processing duration in milliseconds"
    )


class VisionResponse(BaseModel):
    """Image analysis response."""
    description: str = Field(..., description="Vision model description of the image")
    duration_ms: Optional[float] = Field(
        default=None,
        description="Vision inference processing duration in milliseconds"
    )


class ErrorDetail(BaseModel):
    """Detailed error object."""
    code: str = Field(..., description="Machine-readable error code")
    message: str = Field(..., description="Sanitized human-readable explanation")


class ErrorResponse(BaseModel):
    """Unified error response model."""
    error: ErrorDetail


class SensorEventRequest(BaseModel):
    """IoT/hardware sensor event ingestion request (ESP32-WROOM)."""
    sensor_type: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Sensor type identifier (1-64 chars: A-Z, a-z, 0-9, _, ., -).",
    )
    payload: Dict[str, Any] = Field(
        default_factory=dict,
        description="Sensor payload JSON object (max 4096 bytes serialized).",
    )
    timestamp: Optional[float] = Field(
        default=None,
        gt=0,
        description="Optional positive Unix epoch timestamp; defaults to server time.",
    )

    @field_validator("payload")
    @classmethod
    def validate_payload_size(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        try:
            encoded = json.dumps(v, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Sensor payload must be valid JSON without NaN/Infinity: {exc}")
        if len(encoded.encode("utf-8")) > 4096:
            raise ValueError("Sensor payload exceeds maximum serialized size of 4096 bytes.")
        return v

    @field_validator("timestamp")
    @classmethod
    def validate_finite_timestamp(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and (math.isnan(v) or math.isinf(v) or v <= 0):
            raise ValueError("Timestamp must be a finite positive number.")
        return v


class SensorEventResponse(BaseModel):
    """Sensor event ingestion confirmation response."""
    status: str = Field(default="recorded", description="Ingestion status")
    event_id: int = Field(..., description="Assigned sensor event ID")
    client_id: str = Field(..., description="Authenticated originating client ID")
    sensor_type: str = Field(..., description="Recorded sensor type")
