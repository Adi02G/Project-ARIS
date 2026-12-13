"""Unit test verifying option propagation and keep_alive handling in core.llm_manager.

Runs completely offline with unittest.mock; does not contact Ollama or load models.
"""

import unittest
from unittest.mock import MagicMock, patch
from core.llm_manager import DEFAULT_OLLAMA_OPTIONS, OllamaBackend, LLMManager


class TestLLMManagerOptions(unittest.TestCase):
    """Test suite for Ollama options propagation and keep_alive parameter routing."""

    def test_default_options_contains_num_ctx(self):
        """DEFAULT_OLLAMA_OPTIONS must specify num_ctx=2048."""
        self.assertIn("num_ctx", DEFAULT_OLLAMA_OPTIONS)
        self.assertEqual(DEFAULT_OLLAMA_OPTIONS["num_ctx"], 2048)
        self.assertEqual(DEFAULT_OLLAMA_OPTIONS.get("keep_alive"), "-1")

    def test_options_inheritance_when_caller_omits_num_ctx(self):
        """OllamaBackend must retain num_ctx=2048 even if caller passes options without it."""
        agent_options = {
            "keep_alive": "-1",
            "num_thread": 4,
            "temperature": 0.7,
            "top_k": 40,
            "top_p": 0.9,
        }
        backend = OllamaBackend(default_options=agent_options)
        self.assertIn("num_ctx", backend.default_options)
        self.assertEqual(backend.default_options["num_ctx"], 2048)

    def test_caller_can_override_num_ctx(self):
        """Explicit caller num_ctx must override default."""
        backend = OllamaBackend(default_options={"num_ctx": 1024})
        self.assertEqual(backend.default_options["num_ctx"], 1024)

    @patch("core.llm_manager.ollama.generate")
    def test_warm_up_propagates_options_and_keep_alive(self, mock_generate):
        """warm_up must pass options (with num_ctx) and keep_alive as top-level parameter."""
        mock_generate.return_value = {"done": True}
        backend = OllamaBackend()
        success = backend.warm_up("gemma3:1b")

        self.assertTrue(success)
        mock_generate.assert_called_once()
        _, kwargs = mock_generate.call_args

        self.assertEqual(kwargs.get("model"), "gemma3:1b")
        self.assertEqual(kwargs.get("prompt"), "")
        self.assertIn(kwargs.get("keep_alive"), (-1, "-1"))
        self.assertIn("options", kwargs)
        self.assertEqual(kwargs["options"].get("num_ctx"), 2048)
        self.assertNotIn("keep_alive", kwargs["options"], "keep_alive must not be inside options dict")

    @patch("core.llm_manager.ollama.chat")
    def test_chat_propagates_options_and_keep_alive(self, mock_chat):
        """chat must pass keep_alive as top-level parameter and options with num_ctx."""
        mock_chat.return_value = {"message": {"content": "Hello world"}}
        backend = OllamaBackend()
        messages = [{"role": "user", "content": "Hi"}]
        reply = backend.chat("gemma3:1b", messages)

        self.assertEqual(reply, "Hello world")
        mock_chat.assert_called_once()
        _, kwargs = mock_chat.call_args

        self.assertEqual(kwargs.get("model"), "gemma3:1b")
        self.assertEqual(kwargs.get("messages"), messages)
        self.assertFalse(kwargs.get("stream"))
        self.assertIn(kwargs.get("keep_alive"), (-1, "-1"))
        self.assertIn("options", kwargs)
        self.assertEqual(kwargs["options"].get("num_ctx"), 2048)
        self.assertNotIn("keep_alive", kwargs["options"], "keep_alive must not be inside options dict")

    @patch("core.llm_manager.ollama.chat")
    def test_chat_stream_propagates_options_and_keep_alive(self, mock_chat):
        """chat_stream must pass stream=True, keep_alive top-level, and options with num_ctx."""
        mock_chat.return_value = iter([{"message": {"content": "chunk"}}])
        backend = OllamaBackend()
        messages = [{"role": "user", "content": "Hi"}]
        stream = backend.chat_stream("gemma3:1b", messages)

        mock_chat.assert_called_once()
        _, kwargs = mock_chat.call_args

        self.assertTrue(kwargs.get("stream"))
        self.assertIn(kwargs.get("keep_alive"), (-1, "-1"))
        self.assertIn("options", kwargs)
        self.assertEqual(kwargs["options"].get("num_ctx"), 2048)
        self.assertNotIn("keep_alive", kwargs["options"])

    @patch("core.llm_manager.ollama.generate")
    def test_llm_manager_warm_up_delegation(self, mock_generate):
        """LLMManager.warm_up must delegate through backend with num_ctx."""
        mock_generate.return_value = {"done": True}
        manager = LLMManager(text_model="gemma3:1b")
        manager.warm_up()

        mock_generate.assert_called_once()
        _, kwargs = mock_generate.call_args
        self.assertEqual(kwargs["options"].get("num_ctx"), 2048)


if __name__ == "__main__":
    unittest.main()
