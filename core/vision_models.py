"""ARIS Phase 7 — Vision Model Interface & Local Backends.

Hardware-agnostic and provider-independent abstraction for vision model backends.
Enables transparent swapping between local edge inference and cloud APIs.
"""

from abc import ABC, abstractmethod
from typing import Callable, Optional
import ctypes
import math
import os
import sys
import ollama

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
    ):
        """Initialize OllamaVisionModel with memory guard.

        Args:
            model_name: Name of the Ollama vision model (default: "moondream").
            host: Optional Ollama daemon endpoint (e.g. "http://localhost:11434").
            timeout: Request timeout in seconds.
            options: Model inference parameters (temperature, num_thread, etc.).
            min_ram_mb: Optional minimum physical RAM in MB required to run vision inference.
                        Defaults to ARIS_VISION_MIN_RAM_MB env var or 1500.0 MB.
            memory_checker: Optional callable returning available physical memory in MB.
                            Used for unit testing and dependency injection.
        """
        self.model_name = model_name
        self.host = host
        self.timeout = timeout
        self.options = {**DEFAULT_OLLAMA_OPTIONS, **(options or {})}
        self.min_ram_mb = _resolve_min_ram_mb(min_ram_mb)
        self._memory_checker = memory_checker or get_available_memory_mb
        self._client = ollama.Client(host=self.host, timeout=self.timeout)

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

    def is_available(self) -> bool:
        """Check if local Ollama daemon is reachable and the requested model is present locally.

        Does not pull or download models.

        Returns:
            bool: True if daemon is responsive and model is installed, False otherwise.
        """
        try:
            res = self._client.list()
            target = self.model_name.lower().split(":")[0]
            for m in res.models:
                installed_name = m.model.lower().split(":")[0]
                if installed_name == target:
                    return True
            return False
        except Exception:
            return False

    def analyze_image(self, image_path: str, prompt: str) -> str:
        """Analyze an image using local Ollama vision inference with memory guard.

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

        # 4. Call local Ollama chat API
        try:
            messages = [
                {
                    "role": "user",
                    "content": clean_prompt,
                    "images": [image_path],
                }
            ]

            response = self._client.chat(
                model=self.model_name,
                messages=messages,
                options=self.options,
            )

            # 5. Extract and return text response
            msg_content = response.get("message", {}).get("content", "").strip()
            if not msg_content:
                return "Vision Error: Vision model returned an empty response."

            return msg_content

        except ollama.ResponseError as re:
            return f"Vision Error: Ollama response error: {re.error}"
        except Exception as e:
            return f"Vision Error: Could not process image with local vision model: {e}"
