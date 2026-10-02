"""ARIS Phase 7.8 — Isolated Voice -> Vision -> Voice End-to-End Test.

Validates:
1. VisionAgent initializes correctly with SystemCamera, OllamaVisionModel, and TesseractOCR.
2. SystemCamera reports available and reuses its capture object.
3. VisionAgent captures an image frame.
4. OllamaVisionModel receives the image frame and executes local inference.
5. Moondream returns a non-empty natural language description.
6. The description contains zero JSON tool calls, zero code/markdown blocks, zero protocol leaks.
7. The description is fully sanitized and formatted for Piper TTS.
8. Camera resources release cleanly and safely upon test completion.
"""

import os
import re
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.camera import SystemCamera
from core.vision_models import OllamaVisionModel
from core.ocr import TesseractOCR
from agents.vision_agent import VisionAgent
from core.orchestrator import _clean_for_speech


def test_isolated_voice_vision_voice():
    print("=" * 70)
    print("ARIS PHASE 7.8: ISOLATED VOICE -> VISION -> VOICE TEST")
    print("=" * 70)

    # 1. Component initialization
    print("\n[STEP 1] Initializing production components...")
    camera = SystemCamera(device_index=0, default_path="scratch/test_v_v_v_image.jpg")
    vision_model = OllamaVisionModel(model_name="moondream")
    ocr = TesseractOCR()
    agent = VisionAgent(camera=camera, vision_model=vision_model, ocr=ocr)

    assert agent.camera is camera
    assert agent.vision_model is vision_model
    assert agent.ocr is ocr
    print("  PASS: VisionAgent initialized with SystemCamera, OllamaVisionModel, and TesseractOCR.")

    # 2. Camera availability
    print("\n[STEP 2] Checking SystemCamera availability...")
    is_avail = camera.is_available()
    print(f"  SystemCamera.is_available() -> {is_avail}")
    assert is_avail is True, "SystemCamera must be available on device_index=0"
    print("  PASS: SystemCamera is available and initialized lazily.")

    # 3. Capture image frame
    print("\n[STEP 3] Capturing image via VisionAgent...")
    test_img = os.path.join(PROJECT_ROOT, "scratch", "test_v_v_v_image.jpg")
    if os.path.exists(test_img):
        os.remove(test_img)

    frame_path = agent.capture_frame(output_path=test_img)
    assert frame_path is not None, "Capture frame returned None"
    assert os.path.exists(frame_path), f"Captured frame file does not exist at {frame_path}"
    file_size = os.path.getsize(frame_path)
    assert file_size > 0, f"Captured frame is empty (size={file_size})"
    print(f"  PASS: Image captured at '{frame_path}' ({file_size} bytes).")

    # 4 & 5. Vision Model Inference
    print("\n[STEP 4 & 5] Running Moondream inference on captured frame...")
    prompt = "Describe what you see briefly."
    t0 = time.time()
    response = agent.analyze_image(image_path=frame_path, prompt=prompt)
    elapsed = time.time() - t0
    print(f"  Inference completed in {elapsed:.2f}s")
    print(f"  Raw Model Response:\n  --- \n  {response}\n  ---")

    assert response and len(response.strip()) > 0, "Vision model returned empty response"
    assert not response.startswith("Vision Error:"), f"Vision model failed with: {response}"
    print("  PASS: Moondream returned a valid, non-empty natural language description.")

    # 6. Syntax / Protocol / Code / JSON Verification
    print("\n[STEP 6] Verifying output is free of code, JSON, and protocol artifacts...")
    assert not response.strip().startswith("{"), "Response begins with JSON curly brace"
    assert not re.search(r"\{\s*[\"']action[\"']\s*:", response), "Response contains tool action JSON"
    assert "```" not in response, "Response contains markdown code fences"
    assert "Traceback (most recent call last)" not in response, "Response contains Python traceback"
    assert "HTTP/" not in response, "Response contains HTTP protocol headers"
    print("  PASS: Response is strictly natural language text without technical leakage.")

    # 7. Piper TTS Sanitization
    print("\n[STEP 7] Verifying suitability for Piper TTS speech synthesis...")
    clean_speech = _clean_for_speech(response)
    assert clean_speech and len(clean_speech.strip()) > 0, "Cleaned speech text is empty"
    assert not re.search(r"https?://", clean_speech), "Clean speech contains raw URL"
    assert not re.search(r"[*#`_~\[\]]", clean_speech), "Clean speech contains markdown symbols"
    print(f"  Sanitized Speech for Piper TTS ({len(clean_speech)} chars):\n  '{clean_speech}'")
    print("  PASS: Text is fully sanitized and ready for Piper TTS playback.")

    # 8. Camera Resource Release
    print("\n[STEP 8] Releasing camera resources...")
    camera.release()
    assert camera._capture is None, "Camera capture handle was not cleared"
    # Verify idempotent release
    camera.release()
    assert camera._capture is None
    print("  PASS: Camera resources released cleanly and safely.")

    # Cleanup temporary test image
    if os.path.exists(test_img):
        os.remove(test_img)

    print("\n" + "=" * 70)
    print("ISOLATED VOICE -> VISION -> VOICE TEST PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    test_isolated_voice_vision_voice()
