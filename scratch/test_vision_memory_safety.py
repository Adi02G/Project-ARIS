"""ARIS Stage 1.6F — Vision Memory Safety Guard Test Suite.

Verifies:
1. Low memory prevents Ollama inference call.
2. Sufficient memory permits normal inference call.
3. Memory query failure (None) follows documented safe fallback (fail-open).
4. User-facing response in Orchestrator correctly speaks that memory is too low.
5. Configurable threshold via parameter and ARIS_VISION_MIN_RAM_MB env var.
6. Real system memory query returns valid float or None without exceptions.
7. Existing error handling and routing paths remain preserved.
"""

import math
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.vision_models import (
    OllamaVisionModel,
    get_available_memory_mb,
    _resolve_min_ram_mb,
    DEFAULT_VISION_MIN_RAM_MB,
)
from agents.vision_agent import VisionAgent
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from tools.camera import CameraInterface


class DummyCamera(CameraInterface):
    """Mock camera that returns a dummy image path without accessing hardware."""

    def __init__(self, target_path: str):
        self.target_path = target_path

    def capture_frame(self, output_path=None) -> str:
        return self.target_path

    def is_available(self) -> bool:
        return True

    def release(self) -> None:
        pass


class TestVisionMemorySafetyGuard(unittest.TestCase):
    """Test suite for Vision Memory Safety Guard."""

    def setUp(self):
        # Create a tiny temporary dummy image file
        self.dummy_image = os.path.join(PROJECT_ROOT, "scratch", "dummy_test_image.jpg")
        with open(self.dummy_image, "wb") as f:
            f.write(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xdb")

    def tearDown(self):
        if os.path.exists(self.dummy_image):
            try:
                os.remove(self.dummy_image)
            except OSError:
                pass

    def test_low_memory_prevents_ollama_call(self):
        """Test 1: Low memory prevents the Ollama call and returns a distinct error."""
        model = OllamaVisionModel(
            min_ram_mb=1500.0,
            memory_checker=lambda: 800.0,  # 800 MB < 1500 MB threshold
        )
        model._client = MagicMock()

        result = model.analyze_image(self.dummy_image, "What can you see?")

        # Ollama chat API must NOT be called
        model._client.chat.assert_not_called()

        # Result must clearly indicate insufficient memory and start with Vision Error:
        self.assertTrue(result.startswith("Vision Error:"))
        self.assertIn("Insufficient memory for vision model", result)
        self.assertIn("800 MB available", result)
        self.assertIn("1500 MB required", result)

    def test_sufficient_memory_permits_normal_inference(self):
        """Test 2: Sufficient memory permits the normal inference path."""
        model = OllamaVisionModel(
            min_ram_mb=1500.0,
            memory_checker=lambda: 3000.0,  # 3000 MB >= 1500 MB threshold
        )
        model._client = MagicMock()
        model._client.chat.return_value = {
            "message": {"content": "I observe a person standing in the room."}
        }

        result = model.analyze_image(self.dummy_image, "What can you see?")

        # Ollama chat API MUST be called
        model._client.chat.assert_called_once()
        self.assertEqual(result, "I observe a person standing in the room.")

    def test_memory_query_failure_follows_safe_fallback(self):
        """Test 3: Memory-query failure (None) follows documented safe fallback (fail-open)."""
        model = OllamaVisionModel(
            min_ram_mb=1500.0,
            memory_checker=lambda: None,  # Memory cannot be determined
        )
        model._client = MagicMock()
        model._client.chat.return_value = {
            "message": {"content": "Fallback inference completed successfully."}
        }

        result = model.analyze_image(self.dummy_image, "What can you see?")

        # Safe fallback allows inference to proceed without crashing
        model._client.chat.assert_called_once()
        self.assertEqual(result, "Fallback inference completed successfully.")

    def test_user_facing_response_indicates_memory_low(self):
        """Test 4: User-facing speech mapping correctly formats insufficient memory error."""
        from core.orchestrator import Orchestrator
        from core.state_manager import StateManager

        state_mgr = StateManager()
        model = OllamaVisionModel(
            min_ram_mb=1500.0,
            memory_checker=lambda: 650.0,
        )
        model._client = MagicMock()
        model.is_available = MagicMock(return_value=True)

        camera = DummyCamera(self.dummy_image)
        vision_agent = VisionAgent(camera=camera, vision_model=model)

        spoken_messages = []
        orchestrator = Orchestrator(
            state_manager=state_mgr,
            llm_manager=MagicMock(),
            system_prompt="Test system prompt",
            vision_agent=vision_agent,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=lambda msg: spoken_messages.append(msg),
        )

        orchestrator._handle_vision_request("What do you see?")

        # Verify orchestrator spoke the clean, natural language error
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(
            spoken_messages[-1],
            "I cannot analyze the image because available system memory is too low.",
        )

    def test_threshold_configuration_and_validation(self):
        """Test 5: Threshold is configurable via parameter and env var, with validation."""
        # 1. Explicit parameter
        m1 = OllamaVisionModel(min_ram_mb=2048.0)
        self.assertEqual(m1.min_ram_mb, 2048.0)

        # 2. Environment variable
        with patch.dict(os.environ, {"ARIS_VISION_MIN_RAM_MB": "1800.5"}):
            self.assertEqual(_resolve_min_ram_mb(None), 1800.5)

        # 3. Invalid environment variables fall back to default
        with patch.dict(os.environ, {"ARIS_VISION_MIN_RAM_MB": "invalid_num"}):
            self.assertEqual(_resolve_min_ram_mb(None), DEFAULT_VISION_MIN_RAM_MB)

        with patch.dict(os.environ, {"ARIS_VISION_MIN_RAM_MB": "-500"}):
            self.assertEqual(_resolve_min_ram_mb(None), DEFAULT_VISION_MIN_RAM_MB)

        with patch.dict(os.environ, {"ARIS_VISION_MIN_RAM_MB": "nan"}):
            self.assertEqual(_resolve_min_ram_mb(None), DEFAULT_VISION_MIN_RAM_MB)

        with patch.dict(os.environ, {"ARIS_VISION_MIN_RAM_MB": "inf"}):
            self.assertEqual(_resolve_min_ram_mb(None), DEFAULT_VISION_MIN_RAM_MB)

    def test_real_get_available_memory_mb(self):
        """Test 6: Real get_available_memory_mb executes without raising exceptions."""
        result = get_available_memory_mb()
        if sys.platform == "win32":
            self.assertIsNotNone(result)
            self.assertIsInstance(result, float)
            self.assertGreater(result, 0.0)

    def test_existing_vision_error_handling_preserved(self):
        """Test 7: Other vision error categories in orchestrator remain preserved."""
        from core.orchestrator import Orchestrator
        from core.state_manager import StateManager

        state_mgr = StateManager()
        spoken = []
        orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=MagicMock(),
            system_prompt="Test system prompt",
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=lambda msg: spoken.append(msg),
        )

        # Camera unavailable
        orch._speak_and_record = MagicMock()
        orch.vision_agent = MagicMock()
        orch.vision_agent.last_captured_path = None
        orch.vision_agent.camera = None
        orch.vision_agent.capture_and_analyze.return_value = "Vision Error: Camera is unavailable."
        orch._handle_vision_request("look")
        orch._speak_and_record.assert_called_with(
            "I tried to access the camera, but could not capture an image.",
            img_path=None,
        )

        # Vision model unavailable
        orch.vision_agent.last_captured_path = None
        orch.vision_agent.camera = None
        orch.vision_agent.capture_and_analyze.return_value = "Vision Error: Vision model is unavailable."
        orch._handle_vision_request("look")
        orch._speak_and_record.assert_called_with(
            "I cannot analyze the image because my vision model is unavailable.",
            img_path=None,
        )


if __name__ == "__main__":
    unittest.main()
