"""ARIS Phase 7.5 — VisionAgent Verification Test Suite.

Verifies:
1. TEST 1: Constructor initialization and component references.
2. TEST 2: Capture + Analyze flow with MockCamera and fake model.
3. TEST 3: Analyze Existing Image with MockCamera generated frame.
4. TEST 4: Camera Unavailable handling without crash.
5. TEST 5: Vision Model Unavailable handling without crash.
6. TEST 6: Vision Model Failure handling without crash.
7. TEST 7: Real Integration with OllamaVisionModel ("moondream") if available.
"""

import os
import sys
from typing import Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.camera import CameraInterface, MockCamera
from core.vision_models import VisionModelInterface, OllamaVisionModel
from agents.vision_agent import VisionAgent


class FakeVisionModel(VisionModelInterface):
    """Predictable mock vision model for unit testing."""

    def __init__(self, response: str = "Test scene description: synthetic target detected."):
        self.last_image_path: Optional[str] = None
        self.last_prompt: Optional[str] = None
        self.fake_response: str = response
        self.call_count: int = 0

    def analyze_image(self, image_path: str, prompt: str) -> str:
        self.call_count += 1
        self.last_image_path = image_path
        self.last_prompt = prompt
        return self.fake_response

    def is_available(self) -> bool:
        return True


class UnavailableCamera(CameraInterface):
    """Camera mock that simulates hardware disconnection / failure."""

    def capture_frame(self, output_path: Optional[str] = None) -> Optional[str]:
        return None

    def is_available(self) -> bool:
        return False

    def release(self) -> None:
        pass


class UnavailableVisionModel(VisionModelInterface):
    """Vision model mock simulating an unreachable service or missing weights."""

    def analyze_image(self, image_path: str, prompt: str) -> str:
        return "Should not be executed"

    def is_available(self) -> bool:
        return False


class ControlledErrorVisionModel(VisionModelInterface):
    """Vision model mock that returns an explicit error string."""

    def analyze_image(self, image_path: str, prompt: str) -> str:
        return "Vision Error: Simulated backend timeout during inference."

    def is_available(self) -> bool:
        return True


class CrashingVisionModel(VisionModelInterface):
    """Vision model mock that throws an unhandled exception."""

    def analyze_image(self, image_path: str, prompt: str) -> str:
        raise RuntimeError("Simulated internal GPU failure")

    def is_available(self) -> bool:
        return True


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.5: VISION AGENT TEST SUITE")
    print("=" * 70)

    # --------------------------------------------------
    # TEST 1: Constructor
    # --------------------------------------------------
    print("\n[TEST 1] Verifying VisionAgent constructor...")
    mock_cam = MockCamera()
    fake_model = FakeVisionModel()
    agent = VisionAgent(camera=mock_cam, vision_model=fake_model)
    assert agent.camera is mock_cam, "Camera attribute not assigned correctly"
    assert agent.vision_model is fake_model, "Vision model attribute not assigned correctly"
    assert agent.is_ready() is True, "Expected is_ready() to be True"
    print("  PASS: VisionAgent constructed and dependencies initialized.")

    # --------------------------------------------------
    # TEST 2: Capture + Analyze
    # --------------------------------------------------
    print("\n[TEST 2] Verifying capture_and_analyze()...")
    fake_model_2 = FakeVisionModel(response="Target identified: calibration crosshair.")
    agent_2 = VisionAgent(camera=mock_cam, vision_model=fake_model_2)
    test_prompt = "What is visible in this frame?"
    response_2 = agent_2.capture_and_analyze(test_prompt)

    assert fake_model_2.call_count == 1, f"Expected 1 model call, got {fake_model_2.call_count}"
    assert fake_model_2.last_image_path is not None, "Image path was not recorded"
    assert os.path.exists(fake_model_2.last_image_path), f"Captured file does not exist: {fake_model_2.last_image_path}"
    assert os.path.getsize(fake_model_2.last_image_path) > 0, "Captured image file is empty"
    assert fake_model_2.last_prompt == test_prompt, f"Expected prompt '{test_prompt}', got '{fake_model_2.last_prompt}'"
    assert response_2 == "Target identified: calibration crosshair.", f"Unexpected response: {response_2}"

    # Clean up captured test image
    if os.path.exists(fake_model_2.last_image_path):
        os.remove(fake_model_2.last_image_path)
    print("  PASS: capture_and_analyze() successfully captured frame and routed to model.")

    # --------------------------------------------------
    # TEST 3: Analyze Existing Image
    # --------------------------------------------------
    print("\n[TEST 3] Verifying analyze_image()...")
    test_existing_path = os.path.join(PROJECT_ROOT, "scratch", "test_phase7_5_existing.jpg")
    if os.path.exists(test_existing_path):
        os.remove(test_existing_path)

    created_path = mock_cam.capture_frame(output_path=test_existing_path)
    assert created_path == test_existing_path
    assert os.path.exists(created_path)

    fake_model_3 = FakeVisionModel(response="Existing image verified successfully.")
    agent_3 = VisionAgent(camera=mock_cam, vision_model=fake_model_3)
    existing_prompt = "Inspect existing frame for anomalies."
    response_3 = agent_3.analyze_image(image_path=created_path, prompt=existing_prompt)

    assert fake_model_3.last_image_path == created_path, "Image path mismatch in analyze_image()"
    assert fake_model_3.last_prompt == existing_prompt, "Prompt mismatch in analyze_image()"
    assert response_3 == "Existing image verified successfully."

    # Test non-existent image path validation
    missing_response = agent_3.analyze_image("scratch/non_existent_image_123.jpg", "prompt")
    assert "Vision Error:" in missing_response, f"Expected error for missing file, got: {missing_response}"

    if os.path.exists(created_path):
        os.remove(created_path)
    print("  PASS: analyze_image() validated and passed image path and prompt accurately.")

    # --------------------------------------------------
    # TEST 4: Camera Unavailable
    # --------------------------------------------------
    print("\n[TEST 4] Verifying Camera Unavailable handling...")
    unavail_cam = UnavailableCamera()
    fake_model_4 = FakeVisionModel()
    agent_4 = VisionAgent(camera=unavail_cam, vision_model=fake_model_4)

    assert agent_4.is_ready() is False, "Expected is_ready() to be False when camera is unavailable"
    err_response_4 = agent_4.capture_and_analyze("Any objects?")
    assert "Vision Error:" in err_response_4, f"Expected 'Vision Error:', got: {err_response_4}"
    assert "camera" in err_response_4.lower(), f"Expected camera mention in error: {err_response_4}"
    assert fake_model_4.call_count == 0, "Model should not be called when camera is unavailable"
    print(f"  PASS: Camera failure cleanly handled without crash: '{err_response_4}'")

    # --------------------------------------------------
    # TEST 5: Vision Model Unavailable
    # --------------------------------------------------
    print("\n[TEST 5] Verifying Vision Model Unavailable handling...")
    unavail_model = UnavailableVisionModel()
    agent_5 = VisionAgent(camera=mock_cam, vision_model=unavail_model)

    assert agent_5.is_ready() is False, "Expected is_ready() to be False when model is unavailable"
    err_response_5 = agent_5.capture_and_analyze("Describe scene.")
    assert "Vision Error:" in err_response_5, f"Expected 'Vision Error:', got: {err_response_5}"
    assert "vision model" in err_response_5.lower() or "model" in err_response_5.lower(), (
        f"Expected model mention in error: {err_response_5}"
    )

    # Verify analyze_image directly also handles unavailable model cleanly
    temp_img = mock_cam.capture_frame()
    err_analyze_5 = agent_5.analyze_image(temp_img, "Describe scene.")
    assert "Vision Error:" in err_analyze_5
    if temp_img and os.path.exists(temp_img):
        os.remove(temp_img)
    print(f"  PASS: Model unavailability handled cleanly: '{err_response_5}'")

    # --------------------------------------------------
    # TEST 6: Model Failure (Controlled Error & Exception)
    # --------------------------------------------------
    print("\n[TEST 6] Verifying Vision Model Failure handling...")
    # Part A: Controlled error string returned by model
    controlled_model = ControlledErrorVisionModel()
    agent_6a = VisionAgent(camera=mock_cam, vision_model=controlled_model)
    res_6a = agent_6a.capture_and_analyze("Analyze frame.")
    assert res_6a == "Vision Error: Simulated backend timeout during inference.", f"Unexpected: {res_6a}"

    # Part B: Unhandled exception raised by model
    crashing_model = CrashingVisionModel()
    agent_6b = VisionAgent(camera=mock_cam, vision_model=crashing_model)
    res_6b = agent_6b.capture_and_analyze("Analyze frame.")
    assert "Vision Error:" in res_6b, f"Expected 'Vision Error:', got: {res_6b}"
    assert "Simulated internal GPU failure" in res_6b, f"Expected exception detail in: {res_6b}"
    print("  PASS: Both controlled error returns and backend exceptions handled cleanly without crashing.")

    # --------------------------------------------------
    # TEST 7: Real Integration (Ollama + Moondream)
    # --------------------------------------------------
    print("\n[TEST 7] Checking Real Integration with Ollama + Moondream...")
    ollama_model = OllamaVisionModel(model_name="moondream")
    if not ollama_model.is_available():
        print("  [SKIPPED] Ollama daemon unreachable or 'moondream' model not found locally.")
        print("  (Skipped without failure as per test specification.)")
    else:
        print("  Ollama daemon and 'moondream' confirmed available.")
        real_agent = VisionAgent(camera=mock_cam, vision_model=ollama_model)
        assert real_agent.is_ready() is True

        real_prompt = "Describe this image briefly."
        print(f"  Sending MockCamera frame to Moondream with prompt: '{real_prompt}'...")
        real_response = real_agent.capture_and_analyze(real_prompt)

        print(f"  Moondream Response: '{real_response}'")
        assert real_response, "Received empty response from Moondream"
        assert not real_response.startswith("Vision Error:"), f"Inference failed with error: {real_response}"
        print("  PASS: End-to-end capture and inference with Ollama + Moondream succeeded!")

    print("\n" + "=" * 70)
    print("ALL PHASE 7.5 VISION AGENT TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
