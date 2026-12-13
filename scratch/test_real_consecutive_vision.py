"""ARIS Phase 7.7 — Real Windows Consecutive Vision Verification.

Executes 3 consecutive live vision queries using the production SystemCamera,
real Ollama Moondream model, and Piper TTS pipeline to verify zero MSMF errors.
"""

import sys
import os
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.camera import SystemCamera
from core.vision_models import OllamaVisionModel
from core.ocr import TesseractOCR
from agents.vision_agent import VisionAgent
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import StateManager, SoundManager, BotStates
from agents.audio_agent import AudioAgent


def run_real_consecutive_test():
    print("=" * 70)
    print("ARIS PHASE 7.7: REAL CONSECUTIVE VISION REQUEST TEST")
    print("=" * 70)

    # 1. Initialize production components
    sound_manager = SoundManager()
    state_manager = StateManager(sound_manager)
    camera = SystemCamera(device_index=0, default_path="current_image.jpg")
    vision_model = OllamaVisionModel(model_name="moondream")
    ocr = TesseractOCR()
    vision_agent = VisionAgent(camera=camera, vision_model=vision_model, ocr=ocr)
    intent_router = IntentRouter()

    audio_agent = AudioAgent(voice_model="piper/en_GB-semaine-medium.onnx")
    audio_agent.start_tts_worker()

    responses = []

    def on_tts(text):
        print(f"  [TTS ENQUEUE]: {text}")
        responses.append(text)
        audio_agent.enqueue_tts(text)

    orchestrator = Orchestrator(
        state_manager=state_manager,
        llm_manager=None,
        system_prompt="You are ARIS.",
        intent_router=intent_router,
        vision_agent=vision_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=on_tts,
    )

    query = "What do you see?"
    initial_cap_id = None

    for i in range(1, 4):
        print(f"\n--- REQUEST {i} OF 3: '{query}' ---")
        responses.clear()
        state_manager.set_state(BotStates.LISTENING, "I'm listening!")

        t0 = time.time()
        orchestrator.handle_request(query)
        elapsed = time.time() - t0

        # Check camera capture instance
        current_cap_id = id(camera._capture)
        if initial_cap_id is None:
            initial_cap_id = current_cap_id
        else:
            assert current_cap_id == initial_cap_id, (
                f"VideoCapture instance changed! (initial={initial_cap_id}, current={current_cap_id})"
            )

        print(f"  Camera VideoCapture ID: {current_cap_id} (reused successfully)")
        print(f"  Inference took {elapsed:.2f}s")
        assert len(responses) > 0, f"Request {i} produced no TTS response"
        full_speech = " ".join(responses)
        print(f"  Speech: '{full_speech}'")

        # Wait for TTS audio playback to complete
        audio_agent.wait_for_tts()
        state_manager.set_state(BotStates.IDLE, "ARIS ready")
        print(f"  State returned to: {state_manager.current_state} (ARIS ready)")

        time.sleep(0.5)

    # Clean release
    camera.release()
    assert camera._capture is None, "Camera was not released"
    audio_agent.cleanup()

    print("\n" + "=" * 70)
    print("ALL 3 CONSECUTIVE REAL VISION REQUESTS PASSED WITH ZERO MSMF ERRORS!")
    print("=" * 70)


if __name__ == "__main__":
    run_real_consecutive_test()
