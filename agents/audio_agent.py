"""ARIS Audio Agent — Audio Input, Output, STT, and TTS Coordination.

Encapsulates:
1. Piper Text-to-Speech (real-time streamed playback via sounddevice)
2. Microphone input configuration and device querying
3. Audio capture (adaptive silence detection and PTT)
4. Speech-to-Text transcription (faster-whisper / whisper.cpp)
5. Wake-word detection (openwakeword)
"""

from collections import OrderedDict
import io
import json
import math
import ntpath
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from typing import Any, Callable, Iterable, List, Optional

import numpy as np
import scipy.signal
import sounddevice as sd

DEFAULT_WHISPER_INITIAL_PROMPT: str = (
    "ARIS assistant in Karnataka, Bengaluru, India. "
    "Topics: Chief Minister, North Dakota, biology, API."
)
DEFAULT_WHISPER_VAD_THRESHOLD: float = 0.70
DEFAULT_WHISPER_MODEL: str = "tiny.en"
DEFAULT_WHISPER_COMPUTE_TYPE: str = "int8"
DEFAULT_WHISPER_BEAM_SIZE: int = 5
ALLOWED_WHISPER_BEAM_SIZES: frozenset[int] = frozenset({1, 5})
MIN_WHISPER_CPU_THREADS: int = 1
MAX_WHISPER_CPU_THREADS: int = 8
_UNSET_PROMPT = object()


def default_whisper_cpu_threads(cpu_count: Optional[int] = None) -> int:
    """Return default Whisper CPU thread count: min(4, max(1, cpu_count or 2))."""
    count = os.cpu_count() if cpu_count is None else cpu_count
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        count = 2
    return min(4, max(1, count))


def resolve_whisper_cpu_threads(
    explicit: Any = None,
    *,
    cpu_count: Optional[int] = None,
) -> int:
    """Validate and resolve Faster-Whisper CPU thread count in [1, 8]."""
    default_val = default_whisper_cpu_threads(cpu_count)
    if explicit is not None:
        raw: Any = explicit
        source = "constructor argument 'whisper_cpu_threads'"
    else:
        env_raw = os.getenv("ARIS_WHISPER_CPU_THREADS")
        if env_raw is None or not env_raw.strip():
            return default_val
        raw = env_raw.strip()
        source = "environment variable 'ARIS_WHISPER_CPU_THREADS'"

    if isinstance(raw, bool):
        print(
            f"[AUDIO_AGENT WARNING] Invalid boolean value for {source}; using default cpu_threads={default_val}.",
            flush=True,
        )
        return default_val

    if isinstance(raw, int):
        parsed = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return default_val
        if not (text.isdigit() or (text.startswith("-") and text[1:].isdigit())):
            print(
                f"[AUDIO_AGENT WARNING] Invalid value {raw!r} for {source}; using default cpu_threads={default_val}.",
                flush=True,
            )
            return default_val
        parsed = int(text)
    else:
        print(
            f"[AUDIO_AGENT WARNING] Invalid type {type(raw).__name__} for {source}; using default cpu_threads={default_val}.",
            flush=True,
        )
        return default_val

    if parsed < MIN_WHISPER_CPU_THREADS or parsed > MAX_WHISPER_CPU_THREADS:
        print(
            f"[AUDIO_AGENT WARNING] Out-of-range value {parsed} for {source} "
            f"(allowed {MIN_WHISPER_CPU_THREADS}..{MAX_WHISPER_CPU_THREADS}); using default cpu_threads={default_val}.",
            flush=True,
        )
        return default_val

    return parsed


def resolve_whisper_beam_size(explicit: Any = None) -> int:
    """Validate and resolve Faster-Whisper beam_size (allowed: 5 default, 1 fast alternative)."""
    if explicit is not None:
        raw: Any = explicit
        source = "constructor argument 'whisper_beam_size'"
    else:
        env_raw = os.getenv("ARIS_WHISPER_BEAM_SIZE")
        if env_raw is None or not env_raw.strip():
            return DEFAULT_WHISPER_BEAM_SIZE
        raw = env_raw.strip()
        source = "environment variable 'ARIS_WHISPER_BEAM_SIZE'"

    if isinstance(raw, bool):
        print(
            f"[AUDIO_AGENT WARNING] Invalid boolean value for {source}; using default beam_size={DEFAULT_WHISPER_BEAM_SIZE}.",
            flush=True,
        )
        return DEFAULT_WHISPER_BEAM_SIZE

    if isinstance(raw, int):
        parsed = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return DEFAULT_WHISPER_BEAM_SIZE
        if not (text.isdigit() or (text.startswith("-") and text[1:].isdigit())):
            print(
                f"[AUDIO_AGENT WARNING] Invalid value {raw!r} for {source}; using default beam_size={DEFAULT_WHISPER_BEAM_SIZE}.",
                flush=True,
            )
            return DEFAULT_WHISPER_BEAM_SIZE
        parsed = int(text)
    else:
        print(
            f"[AUDIO_AGENT WARNING] Invalid type {type(raw).__name__} for {source}; using default beam_size={DEFAULT_WHISPER_BEAM_SIZE}.",
            flush=True,
        )
        return DEFAULT_WHISPER_BEAM_SIZE

    if parsed not in ALLOWED_WHISPER_BEAM_SIZES:
        print(
            f"[AUDIO_AGENT WARNING] Unsupported value {parsed} for {source} "
            f"(allowed: {sorted(ALLOWED_WHISPER_BEAM_SIZES)}); using default beam_size={DEFAULT_WHISPER_BEAM_SIZE}.",
            flush=True,
        )
        return DEFAULT_WHISPER_BEAM_SIZE

    return parsed


def _build_whisper_thread_candidates(configured_threads: int) -> tuple[int, ...]:
    """Return ordered fallback sequence from configured threads down through 2 and 1."""
    candidates: List[int] = [configured_threads]
    for fallback in (2, 1):
        if fallback < configured_threads and fallback not in candidates:
            candidates.append(fallback)
    return tuple(candidates)


def _is_thread_count_init_error(exc: Exception) -> bool:
    """Return True only when a Whisper initialization error appears thread-count related."""
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in ("cpu_threads", "num_threads", "openmp", "omp_", "pthread", "thread pool", "invalid thread", "threads")
    )


def _is_local_cache_miss_error(exc: Exception) -> bool:
    """Return True when local_files_only=True failed because the model is not cached locally."""
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in ("local_files_only", "cannot find", "not found in cache", "localentrynotfound", "unable to open file")
    )

_REPO_ROOT = Path(__file__).resolve().parent.parent
PIPER_MODELS_DIR: Path = (_REPO_ROOT / "piper").resolve()
DEFAULT_PIPER_VOICE_MODEL: str = "piper/en_GB-semaine-medium.onnx"
APPROVED_PIPER_VOICE_MODELS: frozenset[str] = frozenset(
    {
        "en_GB-semaine-medium.onnx",
    }
)


class InvalidVoiceModelError(ValueError):
    """Raised when a requested Piper voice model or companion config fails security validation."""


def validate_piper_voice_model_input(
    voice_model: Optional[str],
    *,
    dir_name: str = "piper",
    allowlist: Optional[Iterable[str]] = None,
) -> str:
    """Validate and canonicalize a Piper ONNX voice model identifier lexically.

    Accepts None (maps to DEFAULT_PIPER_VOICE_MODEL) or either a bare approved filename
    ('en_GB-semaine-medium.onnx') or 'piper/<approved>.onnx'. Rejects traversal ('..', '.'),
    UNC paths, Windows drive prefixes, colons, absolute paths, arbitrary directories, symlinks/special
    chars, non-.onnx extensions, and unapproved model names. Error messages never expose local paths.
    """
    allowed = frozenset(allowlist) if allowlist is not None else APPROVED_PIPER_VOICE_MODELS

    if voice_model is None:
        raw = DEFAULT_PIPER_VOICE_MODEL
    elif not isinstance(voice_model, str):
        raise InvalidVoiceModelError("Voice model must be a string identifier.")
    else:
        raw = voice_model.strip()

    if not raw:
        raise InvalidVoiceModelError("Voice model identifier cannot be empty.")

    if "\x00" in raw or any(ord(ch) < 32 for ch in raw):
        raise InvalidVoiceModelError("Voice model identifier contains invalid control characters.")

    if raw.startswith("\\\\") or raw.startswith("//"):
        raise InvalidVoiceModelError("Network/UNC voice model paths are not permitted.")

    drive, _ = ntpath.splitdrive(raw)
    if drive or ":" in raw:
        raise InvalidVoiceModelError("Drive-qualified voice model paths are not permitted.")

    if raw.startswith("/") or raw.startswith("\\") or os.path.isabs(raw) or Path(raw).is_absolute():
        raise InvalidVoiceModelError("Absolute voice model paths are not permitted.")

    if "%" in raw:
        raise InvalidVoiceModelError("Encoded characters are not permitted in voice model identifiers.")

    normalized = raw.replace("\\", "/")
    if normalized.endswith("/") or "//" in normalized:
        raise InvalidVoiceModelError("Malformed voice model path syntax.")

    parts = normalized.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InvalidVoiceModelError("Path traversal segments are not permitted in voice model identifiers.")

    if len(parts) == 1:
        filename = parts[0]
    elif len(parts) == 2 and parts[0] == dir_name:
        filename = parts[1]
    else:
        raise InvalidVoiceModelError("Voice model must reference a file inside the approved Piper directory.")

    if not filename.endswith(".onnx"):
        raise InvalidVoiceModelError("Voice model must be an approved .onnx file.")

    if filename not in allowed:
        raise InvalidVoiceModelError("Requested voice model is not in the approved server allowlist.")

    return filename


def resolve_piper_voice_model(
    voice_model: Optional[str] = None,
    *,
    models_dir: Optional[Path] = None,
    allowlist: Optional[Iterable[str]] = None,
) -> Path:
    """Resolve an approved Piper ONNX voice model path with strict containment and symlink checks."""
    base_dir = Path(models_dir) if models_dir is not None else PIPER_MODELS_DIR
    try:
        resolved_base = base_dir.resolve(strict=True)
    except OSError as exc:
        raise InvalidVoiceModelError("Approved Piper models directory is unavailable.") from exc

    if not resolved_base.is_dir():
        raise InvalidVoiceModelError("Approved Piper models location is not a directory.")

    filename = validate_piper_voice_model_input(
        voice_model,
        dir_name=base_dir.name if models_dir is not None else "piper",
        allowlist=allowlist,
    )

    candidate = resolved_base / filename
    try:
        resolved_candidate = candidate.resolve(strict=False)
    except OSError as exc:
        raise InvalidVoiceModelError("Unable to resolve requested voice model safely.") from exc

    if not resolved_candidate.is_relative_to(resolved_base) or resolved_candidate.parent != resolved_base:
        raise InvalidVoiceModelError("Voice model resolves outside the approved Piper directory.")

    if candidate.is_symlink():
        raise InvalidVoiceModelError("Symbolic links are not permitted for Piper voice models.")

    if not resolved_candidate.exists() or not resolved_candidate.is_file():
        raise InvalidVoiceModelError("Approved Piper voice model file is not present on disk.")

    return resolved_candidate


def resolve_piper_voice_config_path(
    voice_model: Optional[str] = None,
    *,
    models_dir: Optional[Path] = None,
    allowlist: Optional[Iterable[str]] = None,
) -> Optional[Path]:
    """Validate and resolve the companion .onnx.json config inside the approved Piper directory."""
    resolved_model = resolve_piper_voice_model(
        voice_model,
        models_dir=models_dir,
        allowlist=allowlist,
    )
    resolved_base = resolved_model.parent
    config_candidate = resolved_base / f"{resolved_model.name}.json"

    try:
        resolved_config = config_candidate.resolve(strict=False)
    except OSError as exc:
        raise InvalidVoiceModelError("Unable to resolve Piper voice configuration safely.") from exc

    if not resolved_config.is_relative_to(resolved_base) or resolved_config.parent != resolved_base:
        raise InvalidVoiceModelError("Voice configuration resolves outside the approved Piper directory.")

    if config_candidate.is_symlink():
        raise InvalidVoiceModelError("Symbolic links are not permitted for Piper voice configurations.")

    if not resolved_config.exists():
        return None
    if not resolved_config.is_file():
        raise InvalidVoiceModelError("Piper voice configuration path is not a regular file.")

    return resolved_config


try:
    from piper import PiperConfig as _PiperConfigRuntime
    from piper import PiperVoice as _PiperVoiceRuntime
    from piper.voice import ESPEAK_DATA_DIR as _PIPER_ESPEAK_DATA_DIR
    import onnxruntime as _ort_runtime

    _DEFAULT_PIPER_VOICE_CLASS = _PiperVoiceRuntime
    _DEFAULT_PIPER_LOAD_FN = getattr(_PiperVoiceRuntime.load, "__func__", _PiperVoiceRuntime.load)
except Exception:
    _PiperVoiceRuntime = None
    _PiperConfigRuntime = None
    _PIPER_ESPEAK_DATA_DIR = None
    _ort_runtime = None
    _DEFAULT_PIPER_VOICE_CLASS = None
    _DEFAULT_PIPER_LOAD_FN = None


def _load_piper_voice_instance(resolved_model: Path, resolved_config: Optional[Path]) -> Any:
    """Load PiperVoice with bounded ORT CPU memory arena to prevent multi-hundred-MB RSS creep."""
    current_load_fn = getattr(getattr(_PiperVoiceRuntime, "load", None), "__func__", getattr(_PiperVoiceRuntime, "load", None))
    if (
        _PiperVoiceRuntime is _DEFAULT_PIPER_VOICE_CLASS
        and current_load_fn is _DEFAULT_PIPER_LOAD_FN
        and _PiperConfigRuntime is not None
        and _ort_runtime is not None
        and _PIPER_ESPEAK_DATA_DIR is not None
        and resolved_config is not None
    ):
        with open(resolved_config, "r", encoding="utf-8") as cfg_fp:
            cfg_dict = json.load(cfg_fp)
        sess_opts = _ort_runtime.SessionOptions()
        sess_opts.enable_cpu_mem_arena = False
        sess_opts.enable_mem_pattern = True
        sess_opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))
        session = _ort_runtime.InferenceSession(
            str(resolved_model),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        return _PiperVoiceRuntime(
            config=_PiperConfigRuntime.from_dict(cfg_dict),
            session=session,
            espeak_data_dir=Path(_PIPER_ESPEAK_DATA_DIR),
            download_dir=resolved_model.parent,
        )

    return _PiperVoiceRuntime.load(
        str(resolved_model),
        config_path=str(resolved_config) if resolved_config is not None else None,
        use_cuda=False,
    )


class _CachedPiperVoice:
    """Thread-safe holder for a persistent in-process PiperVoice model."""

    def __init__(
        self,
        model_path: Path,
        sample_rate: int,
        voice: Any,
        mtime_ns: int,
        size: int,
    ) -> None:
        self.model_path = model_path
        self.sample_rate = sample_rate
        self.voice = voice
        self.mtime_ns = mtime_ns
        self.size = size
        self.infer_lock = threading.Lock()


class PiperSynthesizerPool:
    """Persistent, path-validated, bounded in-process Piper ONNX voice cache."""

    def __init__(self, max_voices: int = 4, max_pending: int = 8) -> None:
        self._max_voices = max(1, int(max_voices))
        self._max_pending = max(1, int(max_pending))
        self._lock = threading.RLock()
        self._queue_lock = threading.Lock()
        self._pending_count = 0
        self._voices: "OrderedDict[str, _CachedPiperVoice]" = OrderedDict()

    @property
    def cached_voice_count(self) -> int:
        with self._lock:
            return len(self._voices)

    def get_or_load_voice(
        self,
        voice_model: Optional[str] = None,
        *,
        models_dir: Optional[Path] = None,
        allowlist: Optional[Iterable[str]] = None,
    ) -> Optional[_CachedPiperVoice]:
        """Validate path every call, then return a cached or freshly loaded PiperVoice."""
        resolved_model = resolve_piper_voice_model(
            voice_model,
            models_dir=models_dir,
            allowlist=allowlist,
        )
        resolved_config = resolve_piper_voice_config_path(
            voice_model,
            models_dir=models_dir,
            allowlist=allowlist,
        )

        if _PiperVoiceRuntime is None:
            return None

        try:
            stat = resolved_model.stat()
            mtime_ns = int(stat.st_mtime_ns)
            size = int(stat.st_size)
        except OSError as exc:
            raise InvalidVoiceModelError("Approved Piper voice model file is unavailable.") from exc

        key = str(resolved_model)
        with self._lock:
            cached = self._voices.get(key)
            if cached is not None and cached.mtime_ns == mtime_ns and cached.size == size:
                self._voices.move_to_end(key)
                return cached

            sample_rate = AudioAgent.get_voice_model_sample_rate(
                voice_model,
                default_rate=22050,
                models_dir=models_dir,
                allowlist=allowlist,
            )
            voice_obj = _load_piper_voice_instance(resolved_model, resolved_config)
            entry = _CachedPiperVoice(
                model_path=resolved_model,
                sample_rate=sample_rate,
                voice=voice_obj,
                mtime_ns=mtime_ns,
                size=size,
            )
            self._voices[key] = entry
            self._voices.move_to_end(key)
            while len(self._voices) > self._max_voices:
                self._voices.popitem(last=False)
            return entry

    def synthesize_pcm(
        self,
        clean_text: str,
        voice_model: Optional[str] = None,
        *,
        timeout: float = 15.0,
        cancel_event: Optional[threading.Event] = None,
        models_dir: Optional[Path] = None,
        allowlist: Optional[Iterable[str]] = None,
    ) -> Optional[tuple[bytes, int]]:
        """Synthesize sanitized text into (pcm_int16_bytes, sample_rate) via cached PiperVoice."""
        entry = self.get_or_load_voice(
            voice_model,
            models_dir=models_dir,
            allowlist=allowlist,
        )
        if entry is None:
            return None

        if cancel_event is not None and cancel_event.is_set():
            return b"", entry.sample_rate

        with self._queue_lock:
            if self._pending_count >= self._max_pending:
                return b"", entry.sample_rate
            self._pending_count += 1

        try:
            deadline = time.monotonic() + max(0.5, float(timeout))
            acquired = False
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    return b"", entry.sample_rate
                wait_slice = min(0.05, max(0.005, deadline - time.monotonic()))
                if entry.infer_lock.acquire(timeout=wait_slice):
                    acquired = True
                    break

            if not acquired:
                return b"", entry.sample_rate

            try:
                pcm_parts = bytearray()
                for chunk in entry.voice.synthesize(clean_text):
                    if cancel_event is not None and cancel_event.is_set():
                        return b"", entry.sample_rate
                    if time.monotonic() > deadline:
                        return b"", entry.sample_rate
                    chunk_bytes = getattr(chunk, "audio_int16_bytes", b"")
                    if chunk_bytes:
                        pcm_parts.extend(chunk_bytes)
                return bytes(pcm_parts), entry.sample_rate
            finally:
                entry.infer_lock.release()
        finally:
            with self._queue_lock:
                self._pending_count = max(0, self._pending_count - 1)

    def clear(self) -> None:
        """Release all cached PiperVoice model sessions."""
        with self._lock:
            self._voices.clear()


_PIPER_POOL = PiperSynthesizerPool()


def preload_piper_voice(voice_model: Optional[str] = None) -> bool:
    """Validate and preload an approved Piper voice model into the persistent pool."""
    entry = _PIPER_POOL.get_or_load_voice(voice_model)
    return entry is not None


def shutdown_piper_pool() -> None:
    """Release cached persistent PiperVoice instances cleanly on shutdown."""
    _PIPER_POOL.clear()


class AudioAgent:
    """Manages all audio input/output, speech synthesis, transcription, and wake word detection."""

    def __init__(
        self,
        voice_model: str = "piper/en_GB-semaine-medium.onnx",
        wake_word_model: str = "./wakeword.onnx",
        wake_word_threshold: float = 0.5,
        input_device=None,
        input_sample_rate: Optional[int] = None,
        sound_manager=None,
        initial_prompt: Any = _UNSET_PROMPT,
        vad_threshold: Optional[float] = None,
        audio_output_lock: Optional[threading.Lock] = None,
        whisper_cpu_threads: Any = None,
        whisper_beam_size: Any = None,
    ):
        resolved_voice_model = resolve_piper_voice_model(voice_model)
        self.voice_model = f"piper/{resolved_voice_model.name}"
        self.wake_word_model_path = wake_word_model
        self.wake_word_model = wake_word_model
        self.wake_word_threshold = wake_word_threshold
        self.input_device = self.resolve_input_device(input_device)
        self.input_sample_rate = input_sample_rate
        self.sound_manager = sound_manager

        # Audio output serialization lock (shared with SoundManager to prevent concurrent PortAudio device collisions)
        if audio_output_lock is not None:
            self.audio_output_lock = audio_output_lock
        elif self.sound_manager and hasattr(self.sound_manager, "audio_lock"):
            self.audio_output_lock = self.sound_manager.audio_lock
        else:
            try:
                from core.state_manager import AUDIO_OUTPUT_LOCK
                self.audio_output_lock = AUDIO_OUTPUT_LOCK
            except Exception:
                self.audio_output_lock = threading.Lock()

        # TTS state
        self.current_audio_process: Optional[subprocess.Popen] = None
        self.tts_queue: List[str] = []
        self.tts_queue_lock = threading.Lock()
        self.tts_active = threading.Event()
        self.tts_thread: Optional[threading.Thread] = None
        self.tts_running = threading.Event()
        self.current_volume: int = 0
        self._last_tts_progress_time: float = 0.0

        # Interrupt flag callable
        self._external_interrupt_check: Optional[Callable[[], bool]] = None

        # STT model cache & thread-safe lifecycle
        self._whisper_model = None
        self.whisper_cpu_threads = resolve_whisper_cpu_threads(whisper_cpu_threads)
        self.whisper_beam_size = resolve_whisper_beam_size(whisper_beam_size)
        self._whisper_infer_lock = threading.Lock()
        self._whisper_lifecycle_lock = threading.Lock()
        self._whisper_cond = threading.Condition(self._whisper_lifecycle_lock)
        self._whisper_active_calls: int = 0
        self._whisper_closing: bool = False
        self._whisper_unloading: bool = False
        self._whisper_cli_available: Optional[bool] = None
        self._whisper_cli_path: str = "./whisper.cpp/build/bin/whisper-cli"

        # STT Initial Prompt Configuration
        # Precedence:
        # 1. Explicit constructor argument (if passed). Explicit initial_prompt=None disables hinting.
        # 2. Environment variable ARIS_WHISPER_INITIAL_PROMPT (if set). Disable values ('none', '0') map to None.
        # 3. DEFAULT_WHISPER_INITIAL_PROMPT (if omitted and env var is unset).
        # Note: Setting the environment variable after AudioAgent initialization does not dynamically reload;
        # the configuration is resolved at initialization time.
        if initial_prompt is not _UNSET_PROMPT:
            self.initial_prompt = self._normalize_initial_prompt(initial_prompt)
        else:
            env_val = os.getenv("ARIS_WHISPER_INITIAL_PROMPT")
            if env_val is not None:
                self.initial_prompt = self._normalize_initial_prompt(env_val)
            else:
                self.initial_prompt = DEFAULT_WHISPER_INITIAL_PROMPT

        # STT VAD Threshold Configuration (Candidate: 0.70)
        # Precedence:
        # 1. Explicit constructor argument vad_threshold (if supplied).
        # 2. Environment variable ARIS_WHISPER_VAD_THRESHOLD (if set).
        # 3. DEFAULT_WHISPER_VAD_THRESHOLD (0.70).
        # Fail-fast validation: Only finite numeric values strictly in (0.0, 1.0) are accepted.
        # Malformed strings, NaN, infinity, and out-of-range values raise ValueError.
        if vad_threshold is not None:
            self.vad_threshold = self._validate_vad_threshold(
                vad_threshold, source="constructor argument 'vad_threshold'"
            )
        else:
            env_vad = os.getenv("ARIS_WHISPER_VAD_THRESHOLD")
            if env_vad is not None:
                self.vad_threshold = self._validate_vad_threshold(
                    env_vad.strip(), source="environment variable 'ARIS_WHISPER_VAD_THRESHOLD'"
                )
            else:
                self.vad_threshold = DEFAULT_WHISPER_VAD_THRESHOLD

        # Wake word model
        self.oww_model = None

    @staticmethod
    def _validate_vad_threshold(val: Any, source: str = "vad_threshold") -> float:
        """Validate and return a VAD threshold value.

        Must be a finite numeric value strictly greater than 0.0 and strictly less than 1.0.
        Raises ValueError with an actionable message if invalid.
        """
        try:
            parsed = float(val)
        except (ValueError, TypeError) as e:
            raise ValueError(
                f"Invalid VAD threshold from {source}: {val!r}. "
                f"Expected a finite numeric value strictly between 0.0 and 1.0."
            ) from e

        if math.isnan(parsed) or math.isinf(parsed):
            raise ValueError(
                f"Invalid VAD threshold from {source}: {val!r}. "
                f"Threshold cannot be NaN or infinity; must be finite."
            )

        if not (0.0 < parsed < 1.0):
            raise ValueError(
                f"Invalid VAD threshold from {source}: {parsed}. "
                f"Threshold must be strictly greater than 0.0 and strictly less than 1.0 (exclusive)."
            )

        return parsed

    @staticmethod
    def _normalize_initial_prompt(val: Optional[str]) -> Optional[str]:
        """Normalize an initial_prompt value, mapping disable strings ('none', '0', empty) to None."""
        if val is None:
            return None
        trimmed = str(val).strip()
        if trimmed.lower() in ("none", "0", ""):
            return None
        return trimmed

    # =========================================================================
    # DEVICE RESOLUTION HELPERS
    # =========================================================================

    @staticmethod
    def resolve_input_device(requested):
        """Query sounddevice to match an input device by name or index."""
        if requested in (None, "", "default"):
            return None

        try:
            devices = sd.query_devices()
        except Exception as e:
            print(f"[AUDIO] Device query failed: {e}", flush=True)
            return None

        if isinstance(requested, int) or (isinstance(requested, str) and requested.isdigit()):
            index = int(requested)
            if 0 <= index < len(devices):
                return index
            print(f"[AUDIO] Input device index not found: {index}", flush=True)
            return None

        requested_lower = str(requested).lower()
        for idx, dev in enumerate(devices):
            if dev.get("max_input_channels", 0) > 0 and requested_lower in dev.get("name", "").lower():
                return idx

        print(f"[AUDIO] Input device name not found: {requested}", flush=True)
        return None

    def get_input_samplerate(self, preferred: Optional[int] = None) -> int:
        """Find a hardware-compatible input sample rate."""
        candidates = []
        if preferred or self.input_sample_rate:
            candidates.append(preferred or self.input_sample_rate)

        try:
            device_info = sd.query_devices(self.input_device)
            if "default_samplerate" in device_info:
                candidates.append(int(device_info["default_samplerate"]))
        except Exception:
            pass

        candidates.extend([48000, 44100, 32000, 16000])
        seen = set()
        for rate in candidates:
            if not rate or rate in seen:
                continue
            seen.add(rate)
            try:
                sd.check_input_settings(
                    device=self.input_device, samplerate=rate, channels=1, dtype="int16"
                )
                return rate
            except Exception:
                continue

        return int(candidates[0]) if candidates else 44100

    # =========================================================================
    # PIPER TTS & AUDIO PLAYBACK (STEP 3)
    # =========================================================================

    @staticmethod
    def get_voice_model_sample_rate(
        voice_model: Optional[str],
        default_rate: int = 22050,
        *,
        models_dir: Optional[Path] = None,
        allowlist: Optional[Iterable[str]] = None,
    ) -> int:
        """Read native sample rate from the validated Piper voice model config JSON if available."""
        config_path = resolve_piper_voice_config_path(
            voice_model,
            models_dir=models_dir,
            allowlist=allowlist,
        )
        if config_path is not None:
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                    return int(cfg.get("audio", {}).get("sample_rate", default_rate))
            except Exception:
                pass
        return default_rate

    @staticmethod
    def _find_piper_binary() -> str:
        """Locate the Piper TTS binary across platforms."""
        candidates = ["./piper/piper", "./piper/piper.exe", "piper"]
        for cand in candidates:
            if os.path.exists(cand):
                return cand
            found = shutil.which(cand)
            if found:
                return found
        return "piper"

    @staticmethod
    def _reap_process(proc: Optional[subprocess.Popen], timeout: float = 0.5):
        """Bounded termination and reaping of a subprocess without dangling handles."""
        if not proc:
            return
        try:
            if proc.stdout:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    print("[AUDIO_AGENT WARNING] Piper subprocess did not terminate; escalating to kill...", flush=True)
                    proc.kill()
                    try:
                        proc.wait(timeout=timeout)
                    except Exception as e:
                        print(f"[AUDIO_AGENT ERROR] Could not reap killed Piper subprocess: {e}", flush=True)
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Subprocess termination error: {e}", flush=True)

    def speak(
        self,
        text: str,
        interrupt_check: Optional[Callable[[], bool]] = None,
        volume_callback: Optional[Callable[[int], None]] = None,
    ) -> bool:
        """Synthesize text via Piper and stream raw PCM audio through sounddevice."""
        clean = re.sub(r"[^\w\s,.!?:-]", "", text)
        if not clean.strip():
            return False

        if self.sound_manager and hasattr(self.sound_manager, "stop_thinking_sound_loop"):
            self.sound_manager.stop_thinking_sound_loop()

        with self.audio_output_lock:
            resolved_model = resolve_piper_voice_model(self.voice_model)
            print(f"[AUDIO_AGENT] Piper speaking: '{clean}'", flush=True)

            try:
                pcm_result = _PIPER_POOL.synthesize_pcm(
                    clean,
                    voice_model=self.voice_model,
                    timeout=30.0,
                )
            except Exception:
                pcm_result = None

            if pcm_result is not None:
                pcm_bytes, _sample_rate = pcm_result
                if not pcm_bytes:
                    return False
                try:
                    try:
                        device_info = sd.query_devices(kind="output")
                        native_rate = int(device_info["default_samplerate"])
                    except Exception:
                        native_rate = 48000

                    PIPER_RATE = 22050
                    use_native_rate = False
                    try:
                        sd.check_output_settings(device=None, samplerate=PIPER_RATE)
                    except Exception:
                        use_native_rate = True

                    target_rate = native_rate if use_native_rate else PIPER_RATE
                    with sd.RawOutputStream(
                        samplerate=target_rate,
                        channels=1,
                        dtype="int16",
                        device=None,
                        latency="low",
                        blocksize=2048,
                    ) as stream:
                        offset = 0
                        chunk_bytes_len = 4096
                        while offset < len(pcm_bytes):
                            if interrupt_check and interrupt_check():
                                print("[AUDIO_AGENT] Speech playback interrupted.", flush=True)
                                break
                            if self._external_interrupt_check and self._external_interrupt_check():
                                print("[AUDIO_AGENT] External interrupt triggered.", flush=True)
                                break
                            slice_bytes = pcm_bytes[offset : offset + chunk_bytes_len]
                            offset += chunk_bytes_len
                            audio_chunk = np.frombuffer(slice_bytes, dtype=np.int16)
                            if len(audio_chunk) > 0:
                                vol = int(np.max(np.abs(audio_chunk)))
                                self.current_volume = vol
                                if volume_callback:
                                    volume_callback(vol)
                                if use_native_rate:
                                    num_samples = int(len(audio_chunk) * (native_rate / PIPER_RATE))
                                    audio_chunk = scipy.signal.resample(audio_chunk, num_samples).astype(np.int16)
                                stream.write(audio_chunk.tobytes())
                                with self.tts_queue_lock:
                                    self._last_tts_progress_time = time.monotonic()
                        time.sleep(0.3)
                    return True
                except Exception as e:
                    print(f"[AUDIO_AGENT ERROR] TTS playback failed: {e}", flush=True)
                    return False
                finally:
                    self.current_volume = 0
                    if volume_callback:
                        volume_callback(0)

            piper_bin = self._find_piper_binary()

            try:
                self.current_audio_process = subprocess.Popen(
                    [piper_bin, "--model", str(resolved_model), "--output-raw"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )

                if self.current_audio_process.stdin:
                    self.current_audio_process.stdin.write(clean.encode() + b"\n")
                    self.current_audio_process.stdin.close()

                try:
                    device_info = sd.query_devices(kind="output")
                    native_rate = int(device_info["default_samplerate"])
                except Exception:
                    native_rate = 48000

                PIPER_RATE = 22050
                use_native_rate = False

                try:
                    sd.check_output_settings(device=None, samplerate=PIPER_RATE)
                except Exception:
                    use_native_rate = True

                target_rate = native_rate if use_native_rate else PIPER_RATE

                with sd.RawOutputStream(
                    samplerate=target_rate,
                    channels=1,
                    dtype="int16",
                    device=None,
                    latency="low",
                    blocksize=2048,
                ) as stream:
                    while True:
                        if interrupt_check and interrupt_check():
                            print("[AUDIO_AGENT] Speech playback interrupted.", flush=True)
                            break

                        if self._external_interrupt_check and self._external_interrupt_check():
                            print("[AUDIO_AGENT] External interrupt triggered.", flush=True)
                            break

                        if not self.current_audio_process or not self.current_audio_process.stdout:
                            break

                        data = self.current_audio_process.stdout.read(4096)
                        if not data:
                            break

                        audio_chunk = np.frombuffer(data, dtype=np.int16)
                        if len(audio_chunk) > 0:
                            vol = int(np.max(np.abs(audio_chunk)))
                            self.current_volume = vol
                            if volume_callback:
                                volume_callback(vol)

                            if use_native_rate:
                                num_samples = int(len(audio_chunk) * (native_rate / PIPER_RATE))
                                audio_chunk = scipy.signal.resample(audio_chunk, num_samples).astype(np.int16)

                            stream.write(audio_chunk.tobytes())
                            with self.tts_queue_lock:
                                self._last_tts_progress_time = time.monotonic()
                        else:
                            self.current_volume = 0
                            if volume_callback:
                                volume_callback(0)

                    time.sleep(0.3)

                return True

            except Exception as e:
                print(f"[AUDIO_AGENT ERROR] TTS playback failed: {e}", flush=True)
                return False

            finally:
                self.current_volume = 0
                if volume_callback:
                    volume_callback(0)
                proc = self.current_audio_process
                self.current_audio_process = None
                if proc:
                    self._reap_process(proc)

    def synthesize_wav(
        self,
        text: str,
        output_path: Optional[str] = None,
        timeout: float = 15.0,
    ) -> bytes:
        """Synthesize text into WAV bytes headlessly using this AudioAgent's voice model.

        Does not open sounddevice, query PortAudio devices, or touch physical speakers.

        Args:
            text: Input text string to synthesize.
            output_path: Optional file path to write the generated WAV bytes to.
            timeout: Subprocess execution timeout in seconds.

        Returns:
            bytes: Valid WAV file bytes on success, or b"" if input is empty or synthesis fails.
        """
        return synthesize_wav(
            text=text,
            voice_model=self.voice_model,
            output_path=output_path,
            timeout=timeout,
        )

    # =========================================================================
    def is_tts_busy(self) -> bool:
        """Check if TTS queue has pending sentences or audio is actively playing."""
        with self.tts_queue_lock:
            return bool(self.tts_queue) or self.tts_active.is_set()

    def enqueue_tts(self, text: str):
        """Add text sentence to the background speech queue."""
        with self.tts_queue_lock:
            was_idle = not self.tts_queue and not self.tts_active.is_set()
            self.tts_queue.append(text)
            if was_idle or self._last_tts_progress_time == 0.0:
                self._last_tts_progress_time = time.monotonic()

    def start_tts_worker(self, interrupt_check: Optional[Callable[[], bool]] = None):
        """Start the background TTS consumer thread."""
        self._external_interrupt_check = interrupt_check
        self.tts_running.set()
        self.tts_thread = threading.Thread(target=self._tts_worker_loop, daemon=True)
        self.tts_thread.start()

    def stop_tts_worker(self):
        """Stop background TTS worker."""
        self.tts_running.clear()
        self.interrupt_tts()

    def interrupt_tts(self):
        """Cancel queued and currently speaking TTS."""
        with self.tts_queue_lock:
            self.tts_queue.clear()
            self.tts_active.clear()
            self._last_tts_progress_time = 0.0
        proc = self.current_audio_process
        self.current_audio_process = None
        if proc:
            self._reap_process(proc)

    def wait_for_tts(self, stall_timeout: float = 10.0, interrupt_check: Optional[Callable[[], bool]] = None):
        """Block until all queued TTS speech has completed playing.
        Times out if genuine playback progress stalls for longer than stall_timeout."""
        with self.tts_queue_lock:
            if not self.tts_queue and not self.tts_active.is_set():
                return
            if self._last_tts_progress_time == 0.0:
                self._last_tts_progress_time = time.monotonic()

        while True:
            if interrupt_check and interrupt_check():
                break

            with self.tts_queue_lock:
                busy = bool(self.tts_queue) or self.tts_active.is_set()
                last_progress = self._last_tts_progress_time
                if busy and last_progress == 0.0:
                    last_progress = self._last_tts_progress_time = time.monotonic()

            if not busy:
                break

            # Genuine progress check: elapsed time since last audio chunk was written or sentence was popped
            elapsed_since_progress = time.monotonic() - last_progress
            if elapsed_since_progress > stall_timeout:
                print(
                    f"[AUDIO_AGENT WARNING] TTS wait stalled (inactivity timeout {stall_timeout}s). Recovering...",
                    flush=True,
                )
                self.interrupt_tts()
                break

            time.sleep(0.05)

    def _tts_worker_loop(self):
        """Dedicated background consumer for synthesized speech queue."""
        while self.tts_running.is_set():
            text = None
            with self.tts_queue_lock:
                if self.tts_queue:
                    text = self.tts_queue.pop(0)
                    self.tts_active.set()
                    self._last_tts_progress_time = time.monotonic()
                else:
                    self.tts_active.clear()
                    self._last_tts_progress_time = 0.0

            if text:
                self.speak(text, interrupt_check=self._external_interrupt_check)
                with self.tts_queue_lock:
                    if not self.tts_queue:
                        self.tts_active.clear()
                        self._last_tts_progress_time = 0.0
            else:
                time.sleep(0.02)

    # =========================================================================
    # MICROPHONE RECORDING (STEP 4)
    # =========================================================================

    def record_voice_adaptive(
        self,
        filename: str = "input.wav",
        silence_threshold: float = 0.0015,
        silence_duration: float = 1.8,
        pre_speech_timeout: float = 6.0,
        max_record_time: float = 45.0,
        interrupt_check: Optional[Callable[[], bool]] = None,
    ) -> Optional[str]:
        """Record audio adaptively with ambient noise calibration and two-stage speech/silence detection.

        Allows the user up to pre_speech_timeout seconds to begin speaking, accommodates natural
        inter-clause pauses, and halts recording after trailing silence, max_record_time, or
        early cancellation via interrupt_check.
        """
        print("[AUDIO_AGENT] Recording (Adaptive)...", flush=True)
        time.sleep(0.3)
        samplerate = self.get_input_samplerate()

        buffer = []
        chunk_duration = 0.05
        chunk_size = int(samplerate * chunk_duration)

        trailing_silence_chunks = int(silence_duration / chunk_duration)
        pre_speech_chunks = int(pre_speech_timeout / chunk_duration)
        max_chunks = int(max_record_time / chunk_duration)
        min_speech_chunks = int(0.4 / chunk_duration)

        recorded_chunks = 0
        ambient_samples = []
        has_spoken = False
        speech_chunks = 0
        silent_chunks = 0
        recording_done = False

        dynamic_speech_thresh = 0.0020
        dynamic_silence_thresh = 0.0012

        active_interrupt_check = interrupt_check or self._external_interrupt_check

        def is_interrupted() -> bool:
            if active_interrupt_check:
                try:
                    return bool(active_interrupt_check())
                except Exception:
                    return False
            return False

        def callback(indata, frames, time_info, status):
            nonlocal recorded_chunks, has_spoken, speech_chunks, silent_chunks, recording_done
            nonlocal dynamic_speech_thresh, dynamic_silence_thresh

            if is_interrupted():
                recording_done = True
                return

            chunk = indata.copy()
            buffer.append(chunk)
            recorded_chunks += 1

            vol = np.linalg.norm(chunk) / np.sqrt(len(chunk))

            # Dynamic noise floor calibration over first 6 chunks (~300ms)
            if recorded_chunks <= 6:
                ambient_samples.append(vol)
                if recorded_chunks == 6:
                    ambient_rms = float(np.mean(ambient_samples))
                    dynamic_speech_thresh = max(0.0018, ambient_rms * 2.2)
                    dynamic_silence_thresh = max(0.0010, ambient_rms * 1.35)
                return

            if not has_spoken:
                # Stage 1: Waiting for speech onset
                if vol > dynamic_speech_thresh:
                    has_spoken = True
                    speech_chunks += 1
                    silent_chunks = 0
                elif recorded_chunks >= pre_speech_chunks:
                    # Timed out waiting for user speech
                    recording_done = True
            else:
                # Stage 2: Speech detected, monitor for trailing silence
                if vol >= dynamic_silence_thresh:
                    speech_chunks += 1
                    silent_chunks = 0
                else:
                    silent_chunks += 1
                    if silent_chunks >= trailing_silence_chunks and speech_chunks >= min_speech_chunks:
                        recording_done = True

        stream = None
        interrupted = False
        try:
            try:
                sd.stop()
            except Exception:
                pass
            time.sleep(0.1)

            stream = sd.InputStream(
                samplerate=samplerate,
                channels=1,
                callback=callback,
                device=self.input_device,
                blocksize=chunk_size,
            )
            with stream:
                while not recording_done and recorded_chunks < max_chunks:
                    if is_interrupted():
                        interrupted = True
                        recording_done = True
                        break
                    sd.sleep(int(chunk_duration * 1000))
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Adaptive Recording Failed: {e}", flush=True)
            return None
        finally:
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass

        if interrupted or is_interrupted():
            print("[AUDIO_AGENT] Adaptive recording cancelled by interrupt.", flush=True)
            return None

        return self.save_audio_buffer(buffer, filename, samplerate)

    def record_voice_ptt(
        self,
        recording_active_event: threading.Event,
        filename: str = "input.wav",
    ) -> Optional[str]:
        """Record audio while recording_active_event is set."""
        if self.is_tts_busy():
            print("[AUDIO_AGENT] Halting remaining speech for PTT recording...", flush=True)
            self.interrupt_tts()

        print("[AUDIO_AGENT] Recording (PTT)...", flush=True)
        samplerate = self.get_input_samplerate()

        buffer = []

        def callback(indata, frames, time_info, status):
            buffer.append(indata.copy())

        try:
            try:
                sd.stop()
            except Exception:
                pass
            time.sleep(0.05)

            with sd.InputStream(
                samplerate=samplerate,
                channels=1,
                callback=callback,
                device=self.input_device,
            ):
                while recording_active_event.is_set():
                    sd.sleep(50)
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] PTT Recording Failed: {e}", flush=True)
            return None

        return self.save_audio_buffer(buffer, filename, samplerate)

    def save_audio_buffer(self, buffer, filename: str, samplerate: int = 16000) -> Optional[str]:
        """Save captured in-memory audio buffer to standard WAV file with nominal gain normalization."""
        if not buffer:
            return None
        audio_data = np.concatenate(buffer, axis=0).flatten()
        audio_data = np.nan_to_num(audio_data, nan=0.0, posinf=0.0, neginf=0.0)

        if np.issubdtype(audio_data.dtype, np.floating):
            peak = np.max(np.abs(audio_data))
            if peak > 0 and peak < 0.35:
                boost = min(0.70 / peak, 8.0)
                audio_data = audio_data * boost
            audio_data = np.clip(audio_data, -1.0, 1.0)
            pcm_data = (audio_data * 32767).astype(np.int16)
        else:
            pcm_data = audio_data.astype(np.int16)

        with wave.open(filename, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(samplerate)
            wf.writeframes(pcm_data.tobytes())

        if self.sound_manager and hasattr(self.sound_manager, "play_ack"):
            self.sound_manager.play_ack()

        return filename

    # =========================================================================
    # SPEECH-TO-TEXT (STEP 4)
    # =========================================================================

    def _is_whisper_cli_available(self) -> bool:
        """Check whisper.cpp CLI binary existence once and cache the result thread-safely."""
        with self._whisper_lifecycle_lock:
            if self._whisper_cli_available is None:
                self._whisper_cli_available = os.path.exists(self._whisper_cli_path)
            return self._whisper_cli_available

    def _ensure_whisper_model_locked(self) -> Any:
        """Load Faster-Whisper (tiny.en, CPU, int8) with validated thread fallback. Caller holds _whisper_infer_lock."""
        if self._whisper_model is not None:
            return self._whisper_model

        os.environ.setdefault("MKL_DISABLE_FAST_MM", "1")
        from faster_whisper import WhisperModel

        print(
            f"[AUDIO_AGENT] Loading Faster-Whisper ({DEFAULT_WHISPER_MODEL}, cpu/{DEFAULT_WHISPER_COMPUTE_TYPE}, "
            f"cpu_threads={self.whisper_cpu_threads}, beam_size={self.whisper_beam_size})...",
            flush=True,
        )

        candidates = _build_whisper_thread_candidates(self.whisper_cpu_threads)
        last_err: Optional[Exception] = None

        for local_only in (True, False):
            cache_miss = False
            for threads in candidates:
                try:
                    model = WhisperModel(
                        DEFAULT_WHISPER_MODEL,
                        device="cpu",
                        compute_type=DEFAULT_WHISPER_COMPUTE_TYPE,
                        cpu_threads=threads,
                        local_files_only=local_only,
                    )
                    self._whisper_model = model
                    if threads != self.whisper_cpu_threads:
                        print(
                            f"[AUDIO_AGENT WARNING] Faster-Whisper loaded with fallback cpu_threads={threads} "
                            f"(requested {self.whisper_cpu_threads}).",
                            flush=True,
                        )
                    return model
                except Exception as exc:
                    self._whisper_model = None
                    last_err = exc
                    if _is_thread_count_init_error(exc) and threads != candidates[-1]:
                        print(
                            f"[AUDIO_AGENT WARNING] Faster-Whisper rejected cpu_threads={threads}: {exc}; "
                            f"trying lower thread count.",
                            flush=True,
                        )
                        continue
                    if local_only and _is_local_cache_miss_error(exc):
                        cache_miss = True
                        break
                    raise
            if not cache_miss:
                break

        if last_err is not None:
            raise last_err
        raise RuntimeError("Failed to initialize Faster-Whisper model.")

    def preload_whisper(self) -> bool:
        """Thread-safely preload the Faster-Whisper model so first turn avoids cold-load delay."""
        with self._whisper_cond:
            if self._whisper_closing:
                return False
            while self._whisper_unloading:
                self._whisper_cond.wait(timeout=0.5)
                if self._whisper_closing:
                    return False
            self._whisper_active_calls += 1

        try:
            if self._is_whisper_cli_available():
                return True
            with self._whisper_infer_lock:
                self._ensure_whisper_model_locked()
            return True
        finally:
            with self._whisper_cond:
                self._whisper_active_calls = max(0, self._whisper_active_calls - 1)
                if self._whisper_active_calls == 0:
                    self._whisper_cond.notify_all()

    def unload_whisper(self, timeout: float = 5.0, closing: bool = False) -> bool:
        """Safely wait for active STT calls and unload the Faster-Whisper model.

        Never unloads while transcription is still active. Safe to call repeatedly.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._whisper_cond:
            if closing:
                self._whisper_closing = True
            self._whisper_unloading = True
            try:
                while self._whisper_active_calls > 0:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.0:
                        print(
                            f"[AUDIO_AGENT WARNING] Skipping Whisper unload: "
                            f"{self._whisper_active_calls} transcription call(s) still active.",
                            flush=True,
                        )
                        return False
                    self._whisper_cond.wait(timeout=remaining)

                with self._whisper_infer_lock:
                    model = self._whisper_model
                    self._whisper_model = None
                if model is not None:
                    del model
                    print("[AUDIO_AGENT] Unloaded Faster-Whisper model.", flush=True)
                return True
            finally:
                self._whisper_unloading = False
                self._whisper_cond.notify_all()

    def transcribe(self, filename: str) -> str:
        """Transcribe an audio file using whisper.cpp (if compiled) or faster-whisper."""
        print(f"[AUDIO_AGENT] Transcribing '{filename}'...", flush=True)
        with self._whisper_cond:
            while self._whisper_unloading and not self._whisper_closing:
                self._whisper_cond.wait(timeout=0.5)
            if self._whisper_closing:
                print("[AUDIO_AGENT WARNING] Skipping transcription: AudioAgent STT is shutting down.", flush=True)
                return ""
            self._whisper_active_calls += 1

        try:
            if self._is_whisper_cli_available():
                result = subprocess.run(
                    [
                        self._whisper_cli_path,
                        "-m",
                        "./whisper.cpp/models/ggml-base.en.bin",
                        "-l",
                        "en",
                        "-t",
                        "4",
                        "-f",
                        filename,
                    ],
                    capture_output=True,
                    text=True,
                )
                transcription_lines = result.stdout.strip().split("\n")
                if transcription_lines and transcription_lines[-1].strip():
                    last_line = transcription_lines[-1].strip()
                    if "]" in last_line:
                        transcription = last_line.split("]")[1].strip()
                    else:
                        transcription = last_line
                else:
                    transcription = ""
                print(f"[AUDIO_AGENT] Heard (whisper.cpp): '{transcription}'", flush=True)
                return transcription.strip()
            else:
                with self._whisper_infer_lock:
                    model = self._ensure_whisper_model_locked()
                    vad_params = {"threshold": self.vad_threshold} if self.vad_threshold is not None else None
                    segments, _ = model.transcribe(
                        filename,
                        beam_size=self.whisper_beam_size,
                        condition_on_previous_text=False,
                        vad_filter=True,
                        vad_parameters=vad_params,
                        initial_prompt=self.initial_prompt,
                    )
                    transcription = " ".join(seg.text for seg in segments).strip()
                print(f"[AUDIO_AGENT] Heard (faster-whisper): '{transcription}'", flush=True)
                return transcription.strip()
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Transcription Error: {e}", flush=True)
            return ""
        finally:
            with self._whisper_cond:
                self._whisper_active_calls = max(0, self._whisper_active_calls - 1)
                if self._whisper_active_calls == 0:
                    self._whisper_cond.notify_all()

    def listen(
        self,
        mode: str = "adaptive",
        recording_active_event: Optional[threading.Event] = None,
        filename: str = "input.wav",
    ) -> str:
        """Convenience method: record speech from microphone and transcribe to text."""
        audio_file = None
        if mode == "ptt" and recording_active_event:
            audio_file = self.record_voice_ptt(recording_active_event, filename=filename)
        else:
            audio_file = self.record_voice_adaptive(filename=filename)

        if not audio_file:
            return ""
        return self.transcribe(audio_file)

    # =========================================================================
    # WAKE-WORD DETECTION (STEP 5)
    # =========================================================================

    @staticmethod
    def _resample_for_wakeword(audio_data: np.ndarray, target_chunk_size: int = 1280) -> np.ndarray:
        """Resample audio data to 16kHz target chunk size using band-limited Fourier filtering.

        Preserves amplitude range [-32768, 32767] and int16 dtype.
        If already target_chunk_size, returns without resampling.
        """
        if audio_data is None or len(audio_data) == 0:
            return np.zeros(0, dtype=np.int16)

        if len(audio_data) == target_chunk_size:
            return audio_data.astype(np.int16)

        resampled = scipy.signal.resample(audio_data.astype(np.float32), target_chunk_size)
        return np.clip(resampled, -32768.0, 32767.0).astype(np.int16)

    def load_wake_word(self) -> bool:
        """Load OpenWakeWord model."""
        if not os.path.exists(self.wake_word_model):
            print(f"[AUDIO_AGENT WARNING] Wake Word model '{self.wake_word_model}' not found.", flush=True)
            self.oww_model = None
            return False

        try:
            from openwakeword.model import Model
            self.oww_model = Model(wakeword_models=[self.wake_word_model], inference_framework="onnx")
            print("[AUDIO_AGENT] Wake Word Loaded (New API).", flush=True)
            return True
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Failed to load wake word model: {e}", flush=True)
            self.oww_model = None
            return False

    def wait_for_wake_word(self, ptt_event: Optional[threading.Event] = None) -> str:
        """Continuously capture audio and detect wake word."""
        if self.oww_model:
            self.oww_model.reset()

        if self.oww_model is None:
            if ptt_event:
                ptt_event.wait()
                ptt_event.clear()
                return "PTT"
            return "NO_MODEL"

        CHUNK_SIZE = 1280
        OWW_SAMPLE_RATE = 16000

        input_rate = self.get_input_samplerate(self.input_sample_rate)
        use_resampling = (input_rate != OWW_SAMPLE_RATE)
        input_chunk_size = int(CHUNK_SIZE * (input_rate / OWW_SAMPLE_RATE)) if use_resampling else CHUNK_SIZE

        stream_args = {
            "samplerate": input_rate,
            "channels": 1,
            "dtype": "int16",
            "blocksize": input_chunk_size,
            "device": self.input_device,
        }

        while True:
            try:
                if self.is_tts_busy():
                    self.wait_for_tts(stall_timeout=10.0)
                try:
                    sd.stop()
                except Exception:
                    pass
                time.sleep(0.1)
                return self._listen_loop(stream_args, input_chunk_size, CHUNK_SIZE, use_resampling, ptt_event)
            except StopIteration as si:
                return str(si)
            except Exception as e:
                if ptt_event and ptt_event.is_set():
                    ptt_event.clear()
                    return "PTT"
                print(f"[AUDIO_AGENT] Wake Word Stream error: {e}. Reopening stream in 0.5s...", flush=True)
                time.sleep(0.5)

    def _listen_loop(self, stream_args, input_chunk_size, target_chunk_size, use_resampling, ptt_event):
        dev_info = "default" if stream_args['device'] is None else stream_args['device']
        try:
            actual_dev = sd.query_devices(stream_args['device'], 'input') if stream_args['device'] is not None else sd.query_devices(kind='input')
            dev_name = f"{actual_dev['name']} (index {actual_dev['index']})"
        except Exception:
            dev_name = str(dev_info)

        with sd.InputStream(**stream_args) as stream:
            print(
                f"[AUDIO_AGENT] Wake Word Listening (rate={stream_args['samplerate']}, block={stream_args['blocksize']})",
                flush=True,
            )

            while True:
                if ptt_event and ptt_event.is_set():
                    ptt_event.clear()
                    raise StopIteration("PTT")

                read_size = input_chunk_size
                if stream_args.get("blocksize") == 0:
                    read_size = 1024

                try:
                    data, overflow = stream.read(read_size)
                    if overflow:
                        print("!", end="", flush=True)
                except Exception as e:
                    raise RuntimeError(f"Audio read failed: {e}")

                audio_data = np.frombuffer(data, dtype=np.int16)
                if audio_data.ndim > 1:
                    audio_data = audio_data.flatten()

                if use_resampling:
                    audio_data = self._resample_for_wakeword(audio_data, target_chunk_size=target_chunk_size)

                self.oww_model.predict(audio_data)
                for mdl in self.oww_model.prediction_buffer.keys():
                    score = list(self.oww_model.prediction_buffer[mdl])[-1]
                    if score > self.wake_word_threshold:
                        print(f"\n[AUDIO_AGENT WAKE] Triggered on '{mdl}' with score: {score:.2f}", flush=True)
                        self.oww_model.reset()
                        return "WAKE"

    # =========================================================================
    # RESOURCE MANAGEMENT & CLEANUP
    # =========================================================================

    def cleanup(self):
        """Release audio devices, subprocesses, and streams cleanly."""
        print("[AUDIO_AGENT] Cleaning up audio resources...", flush=True)
        self.stop_tts_worker()
        proc = self.current_audio_process
        self.current_audio_process = None
        if proc:
            self._reap_process(proc, timeout=1.0)

        try:
            sd.stop()
        except Exception:
            pass


# =============================================================================
# HEADLESS TTS SYNTHESIS (ARIS 2.0 / SERVER & TEST UTILITY)
# =============================================================================

def synthesize_wav(
    text: str,
    voice_model: str = "piper/en_GB-semaine-medium.onnx",
    output_path: Optional[str] = None,
    timeout: float = 15.0,
    cancel_event: Optional[threading.Event] = None,
    use_subprocess: bool = False,
) -> bytes:
    """Synthesize text via Piper into standard WAV bytes without opening audio hardware.

    Uses the persistent in-process Piper ONNX runtime when available to avoid per-turn
    subprocess and model-load overhead, with bounded validation-preserving subprocess fallback.
    """
    if not text or not isinstance(text, str):
        return b""

    clean = re.sub(r"[^\w\s,.!?:-]", "", text)
    if not clean.strip():
        return b""

    resolved_model = resolve_piper_voice_model(voice_model)
    sample_rate = AudioAgent.get_voice_model_sample_rate(voice_model, default_rate=22050)

    if cancel_event is not None and cancel_event.is_set():
        return b""

    stdout_data = b""
    used_inprocess = False
    if not use_subprocess:
        try:
            pcm_res = _PIPER_POOL.synthesize_pcm(
                clean,
                voice_model=voice_model,
                timeout=timeout,
                cancel_event=cancel_event,
            )
            if pcm_res is not None:
                stdout_data, sample_rate = pcm_res
                used_inprocess = True
        except InvalidVoiceModelError:
            raise
        except Exception as e:
            print(f"[AUDIO_AGENT WARNING] In-process Piper synthesis fallback to CLI: {e}", flush=True)

    if not used_inprocess:
        piper_bin = AudioAgent._find_piper_binary()
        if not os.path.exists(piper_bin) and not shutil.which(piper_bin):
            print(f"[AUDIO_AGENT ERROR] Piper binary not found at '{piper_bin}'", flush=True)
            return b""

        if cancel_event is not None and cancel_event.is_set():
            return b""

        cmd = [piper_bin, "--model", str(resolved_model), "--output-raw"]
        piper_env = os.environ.copy()
        piper_env.setdefault("OPENBLAS_NUM_THREADS", "1")
        piper_env.setdefault("OMP_NUM_THREADS", "1")
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=piper_env,
            )
            stdout_data, stderr_data = proc.communicate(
                input=clean.encode("utf-8") + b"\n",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            print(f"[AUDIO_AGENT WARNING] Piper synthesis timed out after {timeout}s", flush=True)
            if proc:
                AudioAgent._reap_process(proc, timeout=0.5)
            return b""
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Headless Piper execution failed: {e}", flush=True)
            if proc:
                AudioAgent._reap_process(proc, timeout=0.5)
            return b""
        finally:
            if proc and proc.poll() is None:
                AudioAgent._reap_process(proc, timeout=0.5)

        if proc.returncode != 0:
            err_msg = stderr_data.decode("utf-8", errors="replace").strip() if stderr_data else ""
            print(f"[AUDIO_AGENT ERROR] Piper exited with code {proc.returncode}: {err_msg}", flush=True)
            return b""

    if (cancel_event is not None and cancel_event.is_set()) or not stdout_data:
        return b""

    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(stdout_data)

    wav_bytes = wav_buffer.getvalue()

    if output_path and not (cancel_event is not None and cancel_event.is_set()):
        try:
            out_dir = os.path.dirname(os.path.abspath(output_path))
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
            with open(output_path, "wb") as f:
                f.write(wav_bytes)
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Failed to write WAV to '{output_path}': {e}", flush=True)

    return wav_bytes
