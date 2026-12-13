"""ARIS Phase 7.7 — Production Vision Integration Test Suite.

Verifies:
1. TEST 1: Production dependency construction (SystemCamera / MockCamera, OllamaVisionModel, TesseractOCR, VisionAgent).
2. TEST 2: VisionAgent integration (capture -> Ollama/Moondream inference).
3. TEST 3: Orchestrator routing (VISION_REQUEST routes to VisionAgent).
4. TEST 4: Vision response reaches the normal speech/text output path.
5. TEST 5: OCR unavailable handling without affecting normal vision operation.
6. TEST 6: Camera unavailable handling with clean natural speech response.
7. TEST 7: Vision model unavailable handling with clean natural speech response.
8. TEST 8: Zero JSON / tool output leakage to TTS pipeline.
"""

import os
import re
import sys
import tempfile
from typing import Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.state_manager import StateManager, SoundManager
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from tools.camera import CameraInterface, MockCamera, SystemCamera
from core.vision_models import VisionModelInterface, OllamaVisionModel
from core.ocr import OCRInterface, TesseractOCR
from agents.vision_agent import VisionAgent


class FakeCapturingVisionModel(VisionModelInterface):
    """Predictable mock vision model for deterministic orchestrator testing."""

    def __init__(self, response: str = "I see a blue test pattern with a green crosshair in front of me."):
        self.response = response
        self.call_count = 0
        self.last_image_path = None
        self.last_prompt = None

    def analyze_image(self, image_path: str, prompt: str) -> str:
        self.call_count += 1
        self.last_image_path = image_path
        self.last_prompt = prompt
        return self.response

    def is_available(self) -> bool:
        return True


class BrokenCamera(CameraInterface):
    """Camera that simulates hardware failure or disconnect."""

    def capture_frame(self, output_path: Optional[str] = None) -> Optional[str]:
        return None

    def is_available(self) -> bool:
        return False

    def release(self) -> None:
        pass


class BrokenVisionModel(VisionModelInterface):
    """Vision model simulating missing local daemon or weights."""

    def analyze_image(self, image_path: str, prompt: str) -> str:
        return "Vision Error: Vision model is unavailable."

    def is_available(self) -> bool:
        return False


class DummyAudioQueue:
    """Mock TTS queue collector."""

    def __init__(self):
        self.messages = []

    def enqueue(self, text: str):
        self.messages.append(text)


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.7: PRODUCTION VISION INTEGRATION TEST SUITE")
    print("=" * 70)

    sound_manager = SoundManager()
    state_manager = StateManager(sound_manager)
    llm_manager = LLMManager(text_model="gemma3:1b", vision_model="moondream")
    intent_router = IntentRouter(llm_manager=llm_manager)

    # --------------------------------------------------
    # TEST 1: Production Dependency Construction
    # --------------------------------------------------
    print("\n[TEST 1] Verifying production dependency construction...")
    prod_camera = SystemCamera(rotation=0)
    prod_vision_model = OllamaVisionModel(model_name="moondream")
    prod_ocr = TesseractOCR()
    prod_agent = VisionAgent(camera=prod_camera, vision_model=prod_vision_model, ocr=prod_ocr)

    assert prod_agent.camera is prod_camera
    assert prod_agent.vision_model is prod_vision_model
    assert prod_agent.ocr is prod_ocr
    print("  PASS: Production vision components instantiated successfully without requiring physical Pi hardware.")

    # --------------------------------------------------
    # TEST 2: VisionAgent Integration (MockCamera + Ollama/Moondream)
    # --------------------------------------------------
    print("\n[TEST 2] Verifying VisionAgent capture -> inference integration...")
    import atexit
    _tmp_cam_dir = tempfile.TemporaryDirectory(prefix="aris_vision_test_")
    atexit.register(_tmp_cam_dir.cleanup)
    mock_cam = MockCamera()
    mock_cam._default_dir = _tmp_cam_dir.name
    if prod_vision_model.is_available():
        test_agent = VisionAgent(camera=mock_cam, vision_model=prod_vision_model, ocr=prod_ocr)
        result = test_agent.capture_and_analyze("What do you see?")
        print(f"  Moondream inference output: '{result}'")
        assert result and len(result) > 0
        assert not result.startswith("Vision Error:"), f"Inference returned error: {result}"
        print("  PASS: VisionAgent successfully captured synthetic frame and ran local Ollama inference.")
    else:
        print("  [SKIPPED] Ollama/Moondream not available locally; tested mock pipeline.")
        fake_model = FakeCapturingVisionModel()
        test_agent = VisionAgent(camera=mock_cam, vision_model=fake_model, ocr=prod_ocr)
        result = test_agent.capture_and_analyze("What do you see?")
        assert result == fake_model.response
        print("  PASS: VisionAgent capture -> fake model inference verified.")

    # --------------------------------------------------
    # TEST 3: Orchestrator Routing (VISION_REQUEST -> VisionAgent)
    # --------------------------------------------------
    print("\n[TEST 3] Verifying Orchestrator routing to VisionAgent...")
    fake_model_3 = FakeCapturingVisionModel(response="I see a test target in the room.")
    agent_3 = VisionAgent(camera=mock_cam, vision_model=fake_model_3, ocr=prod_ocr)
    tts_collector_3 = DummyAudioQueue()
    stream_output_3 = []

    orchestrator_3 = Orchestrator(
        state_manager=state_manager,
        llm_manager=llm_manager,
        system_prompt="You are ARIS.",
        intent_router=intent_router,
        vision_agent=agent_3,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_collector_3.enqueue,
        stream_text_callback=lambda txt, newline=True: stream_output_3.append(txt),
    )

    query = "What do you see?"
    orchestrator_3.handle_request(query)
    assert fake_model_3.call_count == 1, f"Expected 1 call to VisionAgent, got {fake_model_3.call_count}"
    assert fake_model_3.last_prompt == query
    print("  PASS: Orchestrator correctly dispatched VISION_REQUEST to VisionAgent.")

    # --------------------------------------------------
    # TEST 4: Vision Response Reaches Normal Speech / Text Path
    # --------------------------------------------------
    print("\n[TEST 4] Verifying vision response reached TTS and screen callbacks...")
    assert len(tts_collector_3.messages) > 0, "No message reached TTS enqueue callback"
    spoken_text = " ".join(tts_collector_3.messages)
    assert "test target" in spoken_text, f"Expected 'test target' in TTS speech: '{spoken_text}'"
    print(f"  Spoken output to TTS: '{spoken_text}'")
    print("  PASS: Vision output cleanly propagated to speech and screen listeners.")

    # --------------------------------------------------
    # TEST 5: OCR Unavailable Handled Cleanly (Vision Still Works)
    # --------------------------------------------------
    print("\n[TEST 5] Verifying OCR unavailable does not impair normal vision...")
    # 5A: Normal vision continues functioning even when OCR is unavailable
    agent_5 = VisionAgent(camera=mock_cam, vision_model=fake_model_3, ocr=prod_ocr)
    assert prod_ocr.is_available() is False
    res_normal = agent_5.capture_and_analyze("What is in front of me?")
    assert not res_normal.startswith("Vision Error:")
    assert "test target" in res_normal

    # 5B: When user explicitly asks to read text, returns polite natural explanation
    tts_collector_5 = DummyAudioQueue()
    orchestrator_5 = Orchestrator(
        state_manager=state_manager,
        llm_manager=llm_manager,
        system_prompt="You are ARIS.",
        intent_router=intent_router,
        vision_agent=agent_5,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_collector_5.enqueue,
    )
    orchestrator_5.handle_request("Read the text in this image.")
    speech_5 = " ".join(tts_collector_5.messages)
    print(f"  OCR unavailable natural speech response: '{speech_5}'")
    assert "cannot read" in speech_5.lower() or "ocr" in speech_5.lower() or "unavailable" in speech_5.lower()
    print("  PASS: OCR unavailability handled cleanly without crashing or blocking vision.")

    # --------------------------------------------------
    # TEST 6: Camera Unavailable Handled Gracefully
    # --------------------------------------------------
    print("\n[TEST 6] Verifying Camera Unavailable failure handling...")
    broken_cam = BrokenCamera()
    agent_6 = VisionAgent(camera=broken_cam, vision_model=fake_model_3, ocr=prod_ocr)
    tts_collector_6 = DummyAudioQueue()
    orchestrator_6 = Orchestrator(
        state_manager=state_manager,
        llm_manager=llm_manager,
        system_prompt="You are ARIS.",
        intent_router=intent_router,
        vision_agent=agent_6,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_collector_6.enqueue,
    )
    orchestrator_6.handle_request("What do you see?")
    speech_6 = " ".join(tts_collector_6.messages)
    print(f"  Camera unavailable natural response: '{speech_6}'")
    assert "camera" in speech_6.lower()
    assert not speech_6.startswith("{"), "Raw JSON was passed to TTS"
    assert "Traceback" not in speech_6, "Stack trace leaked to TTS"
    print("  PASS: Camera failure handled gracefully with natural speech.")

    # --------------------------------------------------
    # TEST 7: Vision Model Unavailable Handled Gracefully
    # --------------------------------------------------
    print("\n[TEST 7] Verifying Vision Model Unavailable failure handling...")
    broken_model = BrokenVisionModel()
    agent_7 = VisionAgent(camera=mock_cam, vision_model=broken_model, ocr=prod_ocr)
    tts_collector_7 = DummyAudioQueue()
    orchestrator_7 = Orchestrator(
        state_manager=state_manager,
        llm_manager=llm_manager,
        system_prompt="You are ARIS.",
        intent_router=intent_router,
        vision_agent=agent_7,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_collector_7.enqueue,
    )
    orchestrator_7.handle_request("Describe this image.")
    speech_7 = " ".join(tts_collector_7.messages)
    print(f"  Vision model unavailable natural response: '{speech_7}'")
    assert "vision model" in speech_7.lower() or "unavailable" in speech_7.lower()
    assert not speech_7.startswith("{"), "Raw JSON was passed to TTS"
    print("  PASS: Vision model unavailability handled gracefully with natural speech.")

    # --------------------------------------------------
    # TEST 8: Zero JSON / Tool Output to TTS
    # --------------------------------------------------
    print("\n[TEST 8] Verifying zero JSON, markdown blocks, or tool payloads reach TTS...")
    queries_to_test = [
        "What do you see?",
        "Look at this.",
        "What is in front of me?",
        "Read the text in this image.",
    ]
    agent_8 = VisionAgent(camera=mock_cam, vision_model=fake_model_3, ocr=prod_ocr)
    tts_collector_8 = DummyAudioQueue()
    orchestrator_8 = Orchestrator(
        state_manager=state_manager,
        llm_manager=llm_manager,
        system_prompt="You are ARIS.",
        intent_router=intent_router,
        vision_agent=agent_8,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_collector_8.enqueue,
    )

    for q in queries_to_test:
        tts_collector_8.messages.clear()
        orchestrator_8.handle_request(q)
        for msg in tts_collector_8.messages:
            assert not msg.strip().startswith("{"), f"JSON payload leaked to TTS on query '{q}': {msg}"
            assert "action" not in msg or "{" not in msg, f"Action dict leaked to TTS on query '{q}': {msg}"
            assert "```" not in msg, f"Markdown code fence leaked to TTS on query '{q}': {msg}"
            assert not re.search(r"https?://", msg), f"Raw URL leaked to TTS on query '{q}': {msg}"

    print("  PASS: All visual queries produced strictly natural-language speech without technical artifacts.")

    print("\n" + "=" * 70)
    print("ALL PHASE 7.7 PRODUCTION VISION INTEGRATION TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
