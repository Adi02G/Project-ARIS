"""api/adapters.py — Adapters, synchronization, and safe file helpers for ARIS 2.0 API.

Provides:
- ReplyAccumulator: Headless orchestrator callback adapter that captures text
  without sending audio to laptop speakers.
- InferenceLockManager: Process-wide single-client lock with acquisition timeout.
- safe_upload_file: Streaming temporary-file context manager with byte-size caps,
  magic-byte validation, and guaranteed cleanup outside the repository.
- Custom API exceptions with sanitized error representations.
"""

import asyncio
import os
import tempfile
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Callable, FrozenSet, Optional
from fastapi import Request, UploadFile


# ---------------------------------------------------------------------------
# Custom Exceptions
# ---------------------------------------------------------------------------

class APIError(Exception):
    """Base class for sanitized API errors."""
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class PayloadTooLargeError(APIError):
    def __init__(self, max_bytes: int):
        super().__init__(
            status_code=413,
            code="payload_too_large",
            message=f"Uploaded file exceeds maximum allowed size of {max_bytes} bytes."
        )


class UnsupportedMediaTypeError(APIError):
    def __init__(self, message: str = "Unsupported media format or invalid content header."):
        super().__init__(
            status_code=415,
            code="unsupported_media_type",
            message=message
        )


class MalformedInputError(APIError):
    def __init__(self, message: str = "Input data is malformed or corrupted."):
        super().__init__(
            status_code=400,
            code="malformed_input",
            message=message
        )


class ServerBusyError(APIError):
    def __init__(self, message: str = "Server is busy processing another request. Phase 2 supports one active client."):
        super().__init__(
            status_code=503,
            code="server_busy",
            message=message
        )


class InferenceTimeoutError(APIError):
    def __init__(self, message: str = "Inference processing timed out."):
        super().__init__(
            status_code=504,
            code="inference_timeout",
            message=message
        )


class ForbiddenError(APIError):
    def __init__(self, message: str = "You do not have permission to perform this action."):
        super().__init__(
            status_code=403,
            code="forbidden",
            message=message,
        )


# ---------------------------------------------------------------------------
# Client Identity & Endpoint Authorization (Stage C3)
# ---------------------------------------------------------------------------

DESKTOP_SCOPES: FrozenSet[str] = frozenset({
    "chat",
    "transcribe",
    "synthesize",
    "vision",
    "sensors:write",
    "sensors:read",
    "tools:time",
    "tools:search",
    "tools:media",
    "memory:read",
    "memory:write",
    "memory:clear",
})
ESP32_S3_SCOPES: FrozenSet[str] = frozenset({
    "chat",
    "transcribe",
    "synthesize",
    "vision",
    "tools:time",
    "tools:search",
    "tools:media",
    "memory:read",
    "memory:write",
    "memory:clear",
})
ESP32_WROOM_SCOPES: FrozenSet[str] = frozenset({
    "sensors:write",
})
LEGACY_API_SCOPES: FrozenSet[str] = frozenset({
    "chat",
    "transcribe",
    "synthesize",
    "vision",
    "tools:time",
    "tools:search",
    "tools:media",
    "memory:read",
    "memory:write",
})

CLIENT_TYPE_DEFAULT_SCOPES = {
    "desktop": DESKTOP_SCOPES,
    "esp32_s3": ESP32_S3_SCOPES,
    "esp32_wroom": ESP32_WROOM_SCOPES,
    "api_client": LEGACY_API_SCOPES,
}


@dataclass(frozen=True)
class ClientIdentity:
    """Server-resolved client identity and authorized endpoint scopes."""
    client_id: str
    client_type: str
    scopes: FrozenSet[str]


def require_scope(scope: str) -> Callable[[Request], ClientIdentity]:
    """Create a FastAPI dependency enforcing server-resolved client scope."""
    def _dependency(request: Request) -> ClientIdentity:
        client = getattr(request.state, "client", None)
        if client is None:
            if getattr(request.app.state, "auth_enabled", False):
                raise APIError(401, "unauthorized", "Authentication required.")
            return ClientIdentity(
                client_id="api_default",
                client_type="api_client",
                scopes=LEGACY_API_SCOPES,
            )
        if scope not in client.scopes:
            raise ForbiddenError(
                f"Client '{client.client_id}' is not authorized for '{scope}'."
            )
        return client

    return _dependency


# ---------------------------------------------------------------------------
# Headless Reply Accumulator
# ---------------------------------------------------------------------------

class ReplyAccumulator:
    """Thread-safe callback adapter for Orchestrator text capture without audio playback.

    The desktop Orchestrator invokes stream_text_callback for GUI streaming and
    tts_enqueue_callback for voice playback. This adapter accumulates stream chunks
    into a text reply while dropping tts_enqueue requests, ensuring zero audio hardware
    access and zero sound output.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._chunks: list[str] = []

    def on_text_chunk(self, chunk: str, newline: bool = False, *args, **kwargs) -> None:
        """Accumulate text chunks streamed by the LLM."""
        if not chunk:
            return
        with self._lock:
            self._chunks.append(chunk)

    def on_tts_enqueue(self, sentence: str) -> None:
        """Explicitly sink/drop TTS enqueue requests to prevent laptop speaker playback."""
        pass

    def on_status_change(self, status: str) -> None:
        """Status callback sink."""
        pass

    def get_reply(self) -> str:
        """Return the accumulated response text stripped of leading/trailing whitespace."""
        with self._lock:
            return "".join(self._chunks).strip()

    def reset(self) -> None:
        """Clear the accumulated chunks for reuse."""
        with self._lock:
            self._chunks.clear()


# ---------------------------------------------------------------------------
# Process-Wide Single-Client Inference Lock
# ---------------------------------------------------------------------------

class InferenceLockManager:
    """Process-wide lock that serializes model-intensive requests.

    Phase 2 supports ONE active API client at a time. This lock protects:
    - Ollama LLM / Vision model VRAM/RAM contention
    - Faster-Whisper CPU execution
    - Piper TTS synthesis

    Limitations:
    - Does NOT isolate SQLite conversation histories across multiple sessions.
    - Does NOT isolate state inside StateManager if modified concurrently.
    - Does NOT prevent host-wide memory pressure from non-API processes.
    """

    def __init__(self):
        self._lock = asyncio.Lock()

    @property
    def is_locked(self) -> bool:
        """Return True if the inference lock is currently held."""
        return self._lock.locked()

    @asynccontextmanager
    async def acquire_timeout(self, timeout: float = 10.0):
        """Acquire the lock with a bounded timeout, or raise ServerBusyError."""
        try:
            await asyncio.wait_for(self._lock.acquire(), timeout=timeout)
        except asyncio.TimeoutError:
            raise ServerBusyError(
                f"Server is busy processing another request (lock acquisition timeout: {timeout}s). "
                "Phase 2 supports one active client."
            )

        try:
            yield
        finally:
            self._lock.release()


# ---------------------------------------------------------------------------
# Content-Type and Magic-Byte Validators
# ---------------------------------------------------------------------------

def validate_audio_content(file_path: str) -> str:
    """Validate audio header magic bytes. Returns detected format or raises error."""
    try:
        with open(file_path, "rb") as f:
            header = f.read(32)
    except Exception as e:
        raise MalformedInputError(f"Failed to read audio file: {e}")

    if len(header) < 12:
        raise MalformedInputError("Audio file is empty or too short to contain a valid header.")

    # WAV validation: 'RIFF' .... 'WAVE'
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "wav"

    # MP3 validation: 'ID3' or MPEG sync frame
    if header.startswith(b"ID3"):
        return "mp3"
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        return "mp3"

    raise UnsupportedMediaTypeError(
        "Invalid audio format. File content does not match supported WAV or MP3 headers."
    )


def validate_image_content(file_path: str) -> str:
    """Validate image header magic bytes. Returns detected format or raises error."""
    try:
        with open(file_path, "rb") as f:
            header = f.read(32)
    except Exception as e:
        raise MalformedInputError(f"Failed to read image file: {e}")

    if len(header) < 8:
        raise MalformedInputError("Image file is empty or too short to contain a valid header.")

    # PNG validation: \x89PNG\r\n\x1a\n
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"

    # JPEG validation: \xff\xd8\xff
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"

    # WebP validation: 'RIFF' .... 'WEBP'
    if header.startswith(b"RIFF") and len(header) >= 12 and header[8:12] == b"WEBP":
        return "webp"

    raise UnsupportedMediaTypeError(
        "Invalid image format. Supported formats are PNG, JPEG, and WebP."
    )


# ---------------------------------------------------------------------------
# Safe Upload Streaming Context Manager
# ---------------------------------------------------------------------------

@asynccontextmanager
async def safe_upload_file(
    upload_file: UploadFile,
    max_bytes: int,
    validator: Optional[Callable[[str], str]] = None,
    chunk_size: int = 65536
):
    """Stream an UploadFile to a temporary file outside the repository with size enforcement.

    - Stores files in the operating system's temp directory outside the repository.
    - Streams in chunks to avoid unbounded RAM consumption.
    - Enforces max_bytes: deletes temp file immediately if exceeded and raises PayloadTooLargeError.
    - Validates magic bytes using validator callable if provided.
    - Guarantees temp file cleanup in finally block.
    """
    temp_dir = tempfile.gettempdir()
    fd, temp_path = tempfile.mkstemp(prefix="aris_api_upload_", dir=temp_dir)
    os.close(fd)

    total_bytes = 0
    try:
        with open(temp_path, "wb") as out_f:
            while True:
                read_res = upload_file.read(chunk_size)
                if asyncio.iscoroutine(read_res):
                    chunk = await read_res
                else:
                    chunk = read_res
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise PayloadTooLargeError(max_bytes)
                out_f.write(chunk)

        if total_bytes == 0:
            raise MalformedInputError("Uploaded file is empty (0 bytes).")

        if validator:
            validator(temp_path)

        yield temp_path
    finally:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except Exception:
            pass
