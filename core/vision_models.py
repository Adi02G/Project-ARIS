"""ARIS Phase 7 — Vision Model Interface & Local Backends.

Hardware-agnostic and provider-independent abstraction for vision model backends.
Enables transparent swapping between local edge inference and cloud APIs.
"""

from abc import ABC, abstractmethod
from typing import Optional
import os
import ollama

DEFAULT_OLLAMA_OPTIONS = {
    "keep_alive": "-1",
    "num_thread": 4,
    "temperature": 0.7,
    "top_k": 40,
    "top_p": 0.9,
}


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
    ):
        """Initialize OllamaVisionModel.

        Args:
            model_name: Name of the Ollama vision model (default: "moondream").
            host: Optional Ollama daemon endpoint (e.g. "http://localhost:11434").
            timeout: Request timeout in seconds.
            options: Model inference parameters (temperature, num_thread, etc.).
        """
        self.model_name = model_name
        self.host = host
        self.timeout = timeout
        self.options = {**DEFAULT_OLLAMA_OPTIONS, **(options or {})}
        self._client = ollama.Client(host=self.host, timeout=self.timeout)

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
        """Analyze an image using local Ollama vision inference.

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

        # 2. Validate prompt
        clean_prompt = prompt.strip() if prompt else "Describe this image in detail."

        # 3. Call local Ollama chat API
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

            # 4. Extract and return text response
            msg_content = response.get("message", {}).get("content", "").strip()
            if not msg_content:
                return "Vision Error: Vision model returned an empty response."

            return msg_content

        except ollama.ResponseError as re:
            return f"Vision Error: Ollama response error: {re.error}"
        except Exception as e:
            return f"Vision Error: Could not process image with local vision model: {e}"
