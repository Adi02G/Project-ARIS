"""ARIS Local Language Model Manager.

Provides a unified, pluggable abstraction for local model inference.
Supports Ollama and can be extended to llama.cpp or GGUF runtimes.
"""

from abc import ABC, abstractmethod
import os
import ollama


DEFAULT_OLLAMA_OPTIONS = {
    "keep_alive": -1,
    "num_ctx": 2048,
    "num_thread": 4,
    "temperature": 0.7,
    "top_k": 40,
    "top_p": 0.9,
}


class BaseLLMBackend(ABC):
    """Abstract interface for local language model backends."""

    @abstractmethod
    def warm_up(self, model: str):
        """Preload model into memory."""
        pass

    @abstractmethod
    def unload(self, model: str):
        """Evict model from memory."""
        pass

    @abstractmethod
    def chat(self, model: str, messages: list, options: dict = None) -> str:
        """Run non-streaming chat completion."""
        pass

    @abstractmethod
    def chat_stream(self, model: str, messages: list, options: dict = None):
        """Yield chunks from streaming chat completion."""
        pass


class OllamaBackend(BaseLLMBackend):
    """Ollama implementation for local text and vision models."""

    def __init__(self, default_options: dict = None):
        self.default_options = {**DEFAULT_OLLAMA_OPTIONS, **(default_options or {})}

    def warm_up(self, model: str):
        try:
            opts = self.default_options.copy()
            keep_alive = opts.pop("keep_alive", -1)
            if isinstance(keep_alive, str) and (keep_alive.isdigit() or (keep_alive.startswith('-') and keep_alive[1:].isdigit())):
                keep_alive = int(keep_alive)
            ollama.generate(model=model, prompt="", keep_alive=keep_alive, options=opts)
            return True
        except Exception as e:
            print(f"[LLM] Failed to warm up {model}: {e}", flush=True)
            return False

    def unload(self, model: str):
        try:
            ollama.generate(model=model, prompt="", keep_alive=0)
            return True
        except Exception:
            return False

    def chat(self, model: str, messages: list, options: dict = None) -> str:
        opts = {**self.default_options, **(options or {})}
        keep_alive = opts.pop("keep_alive", None)
        kwargs = {"options": opts}
        if keep_alive is not None:
            kwargs["keep_alive"] = keep_alive
        response = ollama.chat(model=model, messages=messages, stream=False, **kwargs)
        return response["message"]["content"]

    def chat_stream(self, model: str, messages: list, options: dict = None):
        opts = {**self.default_options, **(options or {})}
        keep_alive = opts.pop("keep_alive", None)
        kwargs = {"options": opts}
        if keep_alive is not None:
            kwargs["keep_alive"] = keep_alive
        return ollama.chat(model=model, messages=messages, stream=True, **kwargs)


class LLMManager:
    """Central manager coordinating local LLM and vision inference."""

    def __init__(
        self,
        text_model: str = "gemma3:1b",
        vision_model: str = "moondream",
        backend: BaseLLMBackend = None,
        options: dict = None,
    ):
        self.text_model = text_model
        self.vision_model = vision_model
        self.backend = backend or OllamaBackend(options or DEFAULT_OLLAMA_OPTIONS)

    def warm_up(self):
        """Preload the primary text model into memory."""
        return self.backend.warm_up(self.text_model)

    def unload(self):
        """Unload models to free system RAM / VRAM."""
        self.backend.unload(self.text_model)
        self.backend.unload(self.vision_model)

    def chat(self, messages: list, model: str = None, options: dict = None) -> str:
        """Complete a chat conversation."""
        target_model = model or self.text_model
        return self.backend.chat(target_model, messages, options=options)

    def chat_stream(self, messages: list, model: str = None, options: dict = None):
        """Stream a chat conversation."""
        target_model = model or self.text_model
        return self.backend.chat_stream(target_model, messages, options=options)

    def query_vision(self, text: str, image_path: str, options: dict = None) -> str:
        """Run a multimodal vision query against the vision model."""
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Vision image not found: {image_path}")
        messages = [{"role": "user", "content": text, "images": [image_path]}]
        return self.backend.chat(self.vision_model, messages, options=options)
