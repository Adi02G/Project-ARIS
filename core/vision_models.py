"""ARIS Phase 7 — Vision Model Interface & Local Backends.

Hardware-agnostic and provider-independent abstraction for vision model backends.
Enables transparent swapping between local edge inference and cloud APIs.
"""

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional, Tuple
import ctypes
import logging
import math
import os
import sys
import threading
import time
import ollama

logger = logging.getLogger("aris.vision")

DEFAULT_OLLAMA_OPTIONS = {
    "keep_alive": -1,
    "num_thread": 4,
    "temperature": 0.7,
    "top_k": 40,
    "top_p": 0.9,
}

# Provisional safety threshold: 1500 MB (1.5 GB).
# Rationale: Moondream weighs ~1.7 GB on disk and allocates ~1.8-2.2 GB at inference.
# Combined with Whisper, OpenWakeWord, and Tkinter GUI buffers (1.15 MB DIB per frame),
# entering heavy vision inference with < 1.5 GB free RAM risks OS heap exhaustion and Tcl_Panic.
DEFAULT_VISION_MIN_RAM_MB: float = 1500.0

# Bounded TTL for caching successful Ollama availability checks (avoids ~75 ms list() per request).
DEFAULT_AVAILABILITY_TTL_SECONDS: float = 30.0

# Phrases that explicitly indicate a non-GPU failure and must NOT trigger CPU fallback.
_NON_GPU_ERROR_MARKERS = (
    "not found",
    "unauthorized",
    "forbidden",
    "invalid image",
    "failed to decode",
    "decode image",
    "corrupt",
    "unsupported image",
    "no such file",
    "connection refused",
    "malformed",
    "bad request",
)

# Phrases that indicate a genuine GPU/CUDA/VRAM allocation or OOM failure.
_GPU_ALLOC_ERROR_MARKERS = (
    "cuda out of memory",
    "cuda error",
    "cublas",
    "cudnn",
    "cudamalloc",
    "ggml_backend_cuda",
    "cuda_runtime",
    "hip out of memory",
    "rocm",
    "vram",
    "gpu memory",
    "failed to allocate",
    "unable to allocate",
    "error allocating",
    "insufficient memory to load",
    "out of memory",
)


def _resolve_availability_ttl(value: Optional[float]) -> float:
    """Validate availability cache TTL in seconds (0 disables caching)."""
    if value is None:
        return DEFAULT_AVAILABILITY_TTL_SECONDS
    if isinstance(value, bool):
        return DEFAULT_AVAILABILITY_TTL_SECONDS
    try:
        ttl = float(value)
        if ttl < 0.0 or math.isnan(ttl) or math.isinf(ttl):
            return DEFAULT_AVAILABILITY_TTL_SECONDS
        return ttl
    except (ValueError, TypeError):
        return DEFAULT_AVAILABILITY_TTL_SECONDS


def _prepare_chat_options(options: Dict[str, Any]) -> Tuple[Dict[str, Any], Any]:
    """Copy inference options and extract keep_alive as a top-level Ollama parameter."""
    clean_opts = dict(options or {})
    keep_alive = clean_opts.pop("keep_alive", None)
    if isinstance(keep_alive, str):
        stripped = keep_alive.strip()
        if stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit()):
            keep_alive = int(stripped)
        else:
            keep_alive = stripped
    return clean_opts, keep_alive


def _is_gpu_allocation_error(exc: Exception) -> bool:
    """Return True only for genuine GPU/CUDA/VRAM allocation or OOM failures."""
    if not isinstance(exc, ollama.ResponseError):
        # ConnectionError, TimeoutError, FileNotFoundError, ValueError, etc. are NOT GPU OOMs.
        return False

    status_code = getattr(exc, "status_code", None)
    if status_code in (401, 403, 404, 422):
        return False

    msg = str(getattr(exc, "error", None) or exc).lower()
    if any(marker in msg for marker in _NON_GPU_ERROR_MARKERS):
        return False

    return any(marker in msg for marker in _GPU_ALLOC_ERROR_MARKERS)


def _is_availability_invalidating_error(exc: Exception) -> bool:
    """Return True when an error suggests Ollama or the model may no longer be available."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    if isinstance(exc, ollama.ResponseError):
        status_code = getattr(exc, "status_code", None)
        if status_code in (404, 502, 503, 504):
            return True
        msg = str(getattr(exc, "error", None) or exc).lower()
        return any(
            marker in msg
            for marker in ("not found", "connection refused", "unreachable", "unavailable", "timed out")
        )
    msg = str(exc).lower()
    return any(marker in msg for marker in ("connection", "refused", "timed out", "unreachable"))


def _sanitize_error_reason(exc: Exception) -> str:
    """Return a concise, bounded error reason string safe for logs."""
    raw = str(getattr(exc, "error", None) or exc)
    single_line = " ".join(raw.split())
    if len(single_line) > 180:
        single_line = single_line[:177] + "..."
    return f"{type(exc).__name__}: {single_line}"


def get_available_memory_mb() -> Optional[float]:
    """Query the operating system for currently available physical RAM in megabytes (MB).

    Uses ctypes.windll.kernel32.GlobalMemoryStatusEx on Windows and /proc/meminfo on Linux.
    Returns:
        float: Available physical memory in megabytes (MB), or None if the
               query fails or is unsupported on the current platform.
    """
    try:
        if sys.platform == "win32":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return float(stat.ullAvailPhys) / (1024.0 * 1024.0)
            return None

        elif sys.platform.startswith("linux"):
            if os.path.exists("/proc/meminfo"):
                with open("/proc/meminfo", "r", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("MemAvailable:"):
                            parts = line.split()
                            if len(parts) >= 2:
                                return float(parts[1]) / 1024.0
            return None

        return None
    except Exception:
        # Safe fallback: return None on unexpected platform or permission errors
        return None


def _resolve_min_ram_mb(explicit: Optional[float]) -> float:
    """Resolve the minimum RAM safety threshold in MB with validation.

    Prioritizes explicit parameter, then ARIS_VISION_MIN_RAM_MB environment variable,
    falling back to DEFAULT_VISION_MIN_RAM_MB. Handles NaN, inf, and negative values.
    """
    if explicit is not None:
        try:
            val = float(explicit)
            if val < 0.0 or math.isnan(val) or math.isinf(val):
                return DEFAULT_VISION_MIN_RAM_MB
            return val
        except (ValueError, TypeError):
            return DEFAULT_VISION_MIN_RAM_MB

    env_val = os.environ.get("ARIS_VISION_MIN_RAM_MB")
    if env_val is not None:
        try:
            val = float(env_val.strip())
            if val < 0.0 or math.isnan(val) or math.isinf(val):
                return DEFAULT_VISION_MIN_RAM_MB
            return val
        except (ValueError, TypeError):
            return DEFAULT_VISION_MIN_RAM_MB

    return DEFAULT_VISION_MIN_RAM_MB


class VisionModelInterface(ABC):
    """Abstract base class defining the contract for all ARIS vision models."""

    @abstractmethod
    def analyze_image(self, image_path: str, prompt: str) -> str:
        """Analyze an image using the configured vision backend.

        Args:
            image_path: Path to the local image file to inspect.
            prompt: Text prompt or visual question describing what to look for.

        Returns:
            str: Descriptive text response or scene interpretation.
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Return whether the vision backend is available.

        Returns:
            bool: True if the backend is operational and ready to process requests,
                  False otherwise.
        """
        pass


class OllamaVisionModel(VisionModelInterface):
    """Local offline vision backend using Ollama and local multimodal models (e.g. Moondream)."""

    def __init__(
        self,
        model_name: str = "moondream",
        host: Optional[str] = None,
        timeout: float = 30.0,
        options: Optional[dict] = None,
        min_ram_mb: Optional[float] = None,
        memory_checker: Optional[Callable[[], Optional[float]]] = None,
        availability_ttl_seconds: float = DEFAULT_AVAILABILITY_TTL_SECONDS,
    ):
        """Initialize OllamaVisionModel with memory guard.

        Args:
            model_name: Name of the Ollama vision model (default: "moondream").
            host: Optional Ollama daemon endpoint (e.g. "http://localhost:11434").
            timeout: Request timeout in seconds.
            options: Model inference parameters (temperature, num_thread, keep_alive, etc.).
            min_ram_mb: Optional minimum physical RAM in MB required to run vision inference.
                        Defaults to ARIS_VISION_MIN_RAM_MB env var or 1500.0 MB.
            memory_checker: Optional callable returning available physical memory in MB.
                            Used for unit testing and dependency injection.
            availability_ttl_seconds: TTL in seconds for caching successful is_available() checks.
                                      0 disables caching.
        """
        self.model_name = model_name
        self.host = host
        self.timeout = timeout
        self.options = {**DEFAULT_OLLAMA_OPTIONS, **(options or {})}
        self.min_ram_mb = _resolve_min_ram_mb(min_ram_mb)
        self._memory_checker = memory_checker or get_available_memory_mb
        self._client = ollama.Client(host=self.host, timeout=self.timeout)
        self._availability_ttl = _resolve_availability_ttl(availability_ttl_seconds)
        self._availability_lock = threading.Lock()
        self._availability_cached: Optional[bool] = None
        self._availability_cached_at: float = 0.0
        self._fallback_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._inference_cond = threading.Condition(self._lifecycle_lock)
        self._active_inferences: int = 0
        self._model_loaded: bool = False
        self._closing: bool = False
        self.cpu_fallback_count: int = 0
        self._last_fallback_reason: Optional[str] = None

    def get_available_memory_mb(self) -> Optional[float]:
        """Return currently available memory in MB using the configured checker."""
        try:
            return self._memory_checker()
        except Exception:
            return None

    def has_sufficient_memory(self) -> bool:
        """Check whether available memory meets the safety threshold.

        Returns True if memory meets threshold or if memory status cannot
        be determined (documented fail-open fallback).
        """
        avail = self.get_available_memory_mb()
        if avail is None:
            return True
        return avail >= self.min_ram_mb

    def invalidate_availability_cache(self) -> None:
        """Clear any cached availability state so the next check re-queries Ollama."""
        with self._availability_lock:
            self._availability_cached = None
            self._availability_cached_at = 0.0

    def is_available(self, force_refresh: bool = False) -> bool:
        """Check if local Ollama daemon is reachable and the requested model is present locally.

        Caches only successful (True) results for a bounded TTL to avoid paying the
        ~75 ms list() round-trip on every vision request. Failed checks are never cached.
        Does not pull or download models.

        Args:
            force_refresh: If True, bypass the TTL cache and query Ollama directly.

        Returns:
            bool: True if daemon is responsive and model is installed, False otherwise.
        """
        ttl = self._availability_ttl

        # Serialize cache check & refresh so concurrent callers do not issue duplicate list() probes.
        with self._availability_lock:
            now = time.monotonic()
            if not force_refresh and ttl > 0.0 and self._availability_cached is True:
                if (now - self._availability_cached_at) < ttl:
                    return True

            try:
                res = self._client.list()
                target = self.model_name.lower().split(":")[0]
                found = False
                for m in res.models:
                    installed_name = m.model.lower().split(":")[0]
                    if installed_name == target:
                        found = True
                        break
                if found:
                    if ttl > 0.0:
                        self._availability_cached_at = time.monotonic()
                        self._availability_cached = True
                    return True
                self._availability_cached = None
                self._availability_cached_at = 0.0
                return False
            except Exception:
                self._availability_cached = None
                self._availability_cached_at = 0.0
                return False

    def unload(self, timeout: float = 2.0, force: bool = False, closing: bool = False) -> bool:
        """Unload only this vision model from Ollama via keep_alive=0.

        Waits up to `timeout` seconds for active inference calls to finish.
        Never unloads while an inference is still active. Safe to call repeatedly.

        Args:
            timeout: Maximum seconds to wait for in-flight inference to complete.
            force: If True, send keep_alive=0 even if this instance has not recorded a load.
            closing: If True, prevent new inferences from starting during/after unload.

        Returns:
            bool: True if unloaded or already unloaded; False if busy or unload failed.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._inference_cond:
            if closing:
                self._closing = True
            while self._active_inferences > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    logger.warning(
                        "Skipping unload for vision model '%s': %d inference(s) still active.",
                        self.model_name,
                        self._active_inferences,
                    )
                    return False
                self._inference_cond.wait(timeout=remaining)

            if not self._model_loaded and not force:
                return True

        try:
            self._client.generate(model=self.model_name, prompt="", keep_alive=0)
            with self._lifecycle_lock:
                self._model_loaded = False
            logger.info("Unloaded vision model '%s' via keep_alive=0.", self.model_name)
            return True
        except Exception as exc:
            logger.warning(
                "Failed to unload vision model '%s': %s",
                self.model_name,
                _sanitize_error_reason(exc),
            )
            return False

    def _invoke_chat(
        self,
        messages: list,
        options: Dict[str, Any],
        keep_alive: Any,
    ) -> Any:
        """Execute a single Ollama chat call with top-level keep_alive propagation."""
        kwargs: Dict[str, Any] = {"options": options}
        if keep_alive is not None:
            kwargs["keep_alive"] = keep_alive
        return self._client.chat(
            model=self.model_name,
            messages=messages,
            **kwargs,
        )

    def analyze_image(self, image_path: str, prompt: str) -> str:
        """Analyze an image using local Ollama vision inference with memory guard.

        Uses configured GPU settings by default (auto-offload when num_gpu is omitted).
        If a genuine GPU/VRAM allocation failure occurs on a GPU-enabled request,
        retries exactly once with CPU-only mode (num_gpu=0) without mutating the
        original configuration for subsequent requests.

        Args:
            image_path: Path to the local image file.
            prompt: Question or prompt describing what to observe.

        Returns:
            str: Natural language description from the model, or a descriptive
                 error message on failure. Never raises unhandled exceptions.
        """
        # 1. Validate image path
        if not image_path or not isinstance(image_path, str):
            return "Vision Error: No image path provided."

        if not os.path.exists(image_path):
            return f"Vision Error: Image file not found at '{image_path}'."

        if not os.path.isfile(image_path) or os.path.getsize(image_path) == 0:
            return f"Vision Error: Invalid or empty image file at '{image_path}'."

        # 2. Vision Memory Safety Guard (Stage 1.6F)
        avail_mb = self.get_available_memory_mb()
        if avail_mb is not None and avail_mb < self.min_ram_mb:
            print(
                f"[VISION MEMORY GUARD] Skipping vision model inference: "
                f"{avail_mb:.1f} MB available is below safety threshold of {self.min_ram_mb:.1f} MB",
                flush=True,
            )
            return (
                f"Vision Error: Insufficient memory for vision model "
                f"({avail_mb:.0f} MB available, {self.min_ram_mb:.0f} MB required)."
            )
        elif avail_mb is None:
            print(
                "[VISION MEMORY GUARD] Available memory could not be determined; "
                "proceeding with inference (fail-open fallback).",
                flush=True,
            )

        # 3. Validate prompt
        clean_prompt = prompt.strip() if prompt else "Describe this image in detail."

        # 4. Track inference lifecycle to prevent races with shutdown/unload
        with self._lifecycle_lock:
            if self._closing:
                return "Vision Error: Vision model is shutting down."
            self._active_inferences += 1

        # 5. Call local Ollama chat API (preserving self.options intact)
        try:
            messages = [
                {
                    "role": "user",
                    "content": clean_prompt,
                    "images": [image_path],
                }
            ]
            clean_opts, keep_alive = _prepare_chat_options(self.options)
            try:
                response = self._invoke_chat(messages, clean_opts, keep_alive)
                with self._lifecycle_lock:
                    self._model_loaded = True
            except ollama.ResponseError as primary_err:
                can_fallback = (
                    clean_opts.get("num_gpu") != 0
                    and _is_gpu_allocation_error(primary_err)
                )
                if not can_fallback:
                    if _is_availability_invalidating_error(primary_err):
                        self.invalidate_availability_cache()
                    return f"Vision Error: Ollama response error: {primary_err.error}"

                # Serialize CPU fallback attempts so concurrent GPU OOMs do not multiply RAM usage.
                reason = _sanitize_error_reason(primary_err)
                logger.warning(
                    "Vision model '%s' hit GPU allocation error (%s); retrying once on CPU (num_gpu=0).",
                    self.model_name,
                    reason,
                )
                with self._fallback_lock:
                    self.cpu_fallback_count += 1
                    self._last_fallback_reason = reason
                    cpu_opts = {**clean_opts, "num_gpu": 0}
                    try:
                        response = self._invoke_chat(messages, cpu_opts, keep_alive)
                        with self._lifecycle_lock:
                            self._model_loaded = True
                    except ollama.ResponseError as fallback_err:
                        if _is_availability_invalidating_error(fallback_err):
                            self.invalidate_availability_cache()
                        logger.warning(
                            "CPU fallback failed for vision model '%s': %s",
                            self.model_name,
                            _sanitize_error_reason(fallback_err),
                        )
                        return f"Vision Error: Ollama response error: {primary_err.error}"
                    except Exception as fallback_err:
                        if _is_availability_invalidating_error(fallback_err):
                            self.invalidate_availability_cache()
                        logger.warning(
                            "CPU fallback failed for vision model '%s': %s",
                            self.model_name,
                            _sanitize_error_reason(fallback_err),
                        )
                        return f"Vision Error: Ollama response error: {primary_err.error}"

            # 6. Extract and return text response
            msg_content = response.get("message", {}).get("content", "").strip()
            if not msg_content:
                return "Vision Error: Vision model returned an empty response."

            return msg_content

        except ollama.ResponseError as re_err:
            if _is_availability_invalidating_error(re_err):
                self.invalidate_availability_cache()
            return f"Vision Error: Ollama response error: {re_err.error}"
        except Exception as e:
            if _is_availability_invalidating_error(e):
                self.invalidate_availability_cache()
            return f"Vision Error: Could not process image with local vision model: {e}"
        finally:
            with self._inference_cond:
                self._active_inferences = max(0, self._active_inferences - 1)
                if self._active_inferences == 0:
                    self._inference_cond.notify_all()
