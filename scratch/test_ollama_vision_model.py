"""ARIS Phase 7.4 — OllamaVisionModel Verification Test Suite.

Tests:
- TEST A: Interface Conformance (subclass and instance of VisionModelInterface).
- TEST B: Availability (is_available() returns True for installed local moondream).
- TEST C: Offline Vision Inference (MockCamera synthetic frame -> analyze_image()).
- TEST D: Missing Image Handling (graceful error string, no unhandled exceptions).
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.vision_models import VisionModelInterface, OllamaVisionModel
from tools.camera import MockCamera


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.4: OLLAMA VISION MODEL TEST SUITE")
    print("=" * 70)

    # --------------------------------------------------
    # TEST A: Interface Conformance
    # --------------------------------------------------
    print("\n[TEST A] Verifying Interface Conformance...")
    assert issubclass(OllamaVisionModel, VisionModelInterface), (
        "OllamaVisionModel must be a subclass of VisionModelInterface"
    )
    model = OllamaVisionModel(model_name="moondream")
    assert isinstance(model, VisionModelInterface), (
        "Instance of OllamaVisionModel must be an instance of VisionModelInterface"
    )
    print("  PASS: OllamaVisionModel successfully conforms to VisionModelInterface.")

    # --------------------------------------------------
    # TEST B: Availability
    # --------------------------------------------------
    print("\n[TEST B] Checking local model availability (is_available())...")
    is_avail = model.is_available()
    print(f"  Ollama local model '{model.model_name}' available: {is_avail}")
    if not is_avail:
        print("  [ENVIRONMENT WARNING] Local Ollama daemon is unreachable or 'moondream' model is not pulled.")
        print("  Please ensure Ollama is running and 'ollama pull moondream' has been executed.")
    assert is_avail is True, "Expected is_available() to return True for local moondream model"
    print("  PASS: is_available() confirmed local daemon and moondream model are ready.")

    # --------------------------------------------------
    # TEST C: Offline Vision Inference with MockCamera
    # --------------------------------------------------
    print("\n[TEST C] Testing offline vision inference on MockCamera frame...")
    camera = MockCamera(default_resolution=(640, 480), rotation=0)
    test_frame_path = os.path.join(PROJECT_ROOT, "scratch", "test_ollama_frame.jpg")
    if os.path.exists(test_frame_path):
        os.remove(test_frame_path)

    frame = camera.capture_frame(output_path=test_frame_path)
    assert frame is not None and os.path.exists(frame), "MockCamera failed to capture frame"

    prompt = "Describe this test frame."
    print(f"  Sending local inference request for: {frame}")
    print(f"  Prompt: '{prompt}'")

    response = model.analyze_image(frame, prompt)

    assert isinstance(response, str), f"Expected response to be str, got {type(response)}"
    assert len(response.strip()) > 0, "Response must not be empty"
    assert not response.startswith("Vision Error:"), f"Inference failed with error: {response}"

    print(f"\n  --- MODEL RESPONSE (Moondream) ---")
    print(f"  \"{response}\"")
    print(f"  ----------------------------------")
    print("  PASS: Local Moondream model successfully described synthetic test image offline.")

    # --------------------------------------------------
    # TEST D: Missing Image Handling
    # --------------------------------------------------
    print("\n[TEST D] Testing missing image error handling...")
    nonexistent_path = os.path.join(PROJECT_ROOT, "scratch", "does_not_exist_987654.jpg")
    error_resp = model.analyze_image(nonexistent_path, "What do you see?")

    assert isinstance(error_resp, str), f"Expected str, got {type(error_resp)}"
    assert len(error_resp.strip()) > 0, "Error response must not be empty"
    assert "Vision Error" in error_resp or "not found" in error_resp.lower(), (
        f"Expected descriptive error string, got: '{error_resp}'"
    )
    print(f"  Graceful error response: \"{error_resp}\"")
    print("  PASS: Missing image was caught and handled gracefully without raising exceptions.")

    print("\n" + "=" * 70)
    print("ALL TESTS (A, B, C, D) PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
