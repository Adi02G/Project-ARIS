"""ARIS Phase 7.10A — Raspberry Pi Readiness & Hardware Independence Audit.

Validates:
1. AST import audit of production vision files (agents/vision_agent.py, tools/camera.py, core/vision_models.py, core/ocr.py).
   - Verifies zero unguarded Windows-only or Raspberry Pi-only imports.
2. VisionAgent abstraction conformance:
   - Depends strictly on CameraInterface, VisionModelInterface, OCRInterface.
   - Zero direct cv2 imports.
3. SystemCamera configuration & isolation:
   - Configurable device_index, rotation, default_path.
   - Isolated rpicam-still branch guarded by shutil.which.
4. Camera-absent behavior:
   - SystemCamera initialized with invalid device index (e.g. 999).
   - Verifies non-crashing initialization and clean spoken error response.
5. Mock hardware validation:
   - Executes VisionAgent with MockCamera and OllamaVisionModel / MockVisionModel.
   - Verifies complete hardware independence.
"""

import ast
import os
import sys
from typing import List, Set

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.camera import CameraInterface, MockCamera, SystemCamera
from core.vision_models import VisionModelInterface, OllamaVisionModel
from core.ocr import OCRInterface, TesseractOCR
from agents.vision_agent import VisionAgent
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import StateManager, SoundManager, BotStates


def get_imported_modules(file_path: str) -> Set[str]:
    """Parse a python file using AST and return all top-level imported module names."""
    with open(file_path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=file_path)

    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                modules.add(n.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                modules.add(node.module.split(".")[0])
    return modules


def run_pi_readiness_audit():
    print("=" * 80)
    print("ARIS PHASE 7.10A: RASPBERRY PI READINESS & HARDWARE INDEPENDENCE AUDIT")
    print("=" * 80)

    # -------------------------------------------------------------------------
    # 1. AST IMPORT AUDIT
    # -------------------------------------------------------------------------
    print("\n[AUDIT 1] Inspecting module imports across production vision files...")
    vision_files = {
        "agents/vision_agent.py": os.path.join(PROJECT_ROOT, "agents", "vision_agent.py"),
        "tools/camera.py": os.path.join(PROJECT_ROOT, "tools", "camera.py"),
        "core/vision_models.py": os.path.join(PROJECT_ROOT, "core", "vision_models.py"),
        "core/ocr.py": os.path.join(PROJECT_ROOT, "core", "ocr.py"),
    }

    forbidden_windows_modules = {"win32api", "win32gui", "win32con", "win32process", "msvcrt", "wmi"}
    forbidden_pi_modules = {"picamera", "libcamera", "RPi", "gpiozero"}

    for rel_path, abs_path in vision_files.items():
        assert os.path.exists(abs_path), f"File missing: {abs_path}"
        imported = get_imported_modules(abs_path)
        print(f"  {rel_path}: {sorted(list(imported))}")

        # Check for forbidden platform-locked modules
        win_intersect = imported.intersection(forbidden_windows_modules)
        pi_intersect = imported.intersection(forbidden_pi_modules)

        assert not win_intersect, f"Forbidden Windows-only module imported in {rel_path}: {win_intersect}"
        assert not pi_intersect, f"Forbidden Pi-only module imported in {rel_path}: {pi_intersect}"

    # Specific check: VisionAgent must NOT import cv2
    va_imports = get_imported_modules(vision_files["agents/vision_agent.py"])
    assert "cv2" not in va_imports, "VisionAgent must not import cv2 directly!"
    print("  PASS: All production vision files free from platform-locked and forbidden imports.")

    # -------------------------------------------------------------------------
    # 2. CAMERA ABSTRACTION CONFORMANCE
    # -------------------------------------------------------------------------
    print("\n[AUDIT 2] Verifying CameraInterface contract and VisionAgent decoupling...")
    assert issubclass(SystemCamera, CameraInterface)
    assert issubclass(MockCamera, CameraInterface)

    # VisionAgent constructor accepts CameraInterface
    mock_cam = MockCamera()
    fake_model = OllamaVisionModel(model_name="moondream")
    agent = VisionAgent(camera=mock_cam, vision_model=fake_model)
    assert agent.camera is mock_cam
    assert isinstance(agent.camera, CameraInterface)
    print("  PASS: VisionAgent strictly decouples from hardware through CameraInterface.")

    # -------------------------------------------------------------------------
    # 3. SYSTEM CAMERA CONFIGURATION & RPICAM-STILL ISOLATION
    # -------------------------------------------------------------------------
    print("\n[AUDIT 3] Verifying SystemCamera configuration and rpicam-still isolation...")
    sys_cam = SystemCamera(device_index=2, rotation=90, default_path="scratch/custom_path.jpg")
    assert sys_cam.device_index == 2
    assert sys_cam.rotation == 90
    assert sys_cam.default_path == "scratch/custom_path.jpg"
    assert sys_cam._capture is None  # Lazy lifecycle
    sys_cam.release()
    print("  PASS: SystemCamera parameters (device_index, rotation, default_path) are fully configurable.")

    # Inspect rpicam-still presence logic in camera.py source
    with open(vision_files["tools/camera.py"], "r", encoding="utf-8") as f:
        cam_src = f.read()

    assert 'shutil.which("rpicam-still")' in cam_src, "rpicam-still must be guarded by shutil.which!"
    assert '"rpicam-still"' in cam_src
    assert '"-n"' in cam_src  # No preview (crucial for headless Pi operation)
    assert '"--width"' in cam_src and '"--height"' in cam_src
    print("  PASS: rpicam-still branch is isolated, guarded by shutil.which, and configured with -n (no-preview).")

    # -------------------------------------------------------------------------
    # 4. VISION MODEL CONFIGURABILITY & ZERO CLOUD DEPENDENCIES
    # -------------------------------------------------------------------------
    print("\n[AUDIT 4] Verifying OllamaVisionModel configuration and zero cloud calls...")
    custom_model = OllamaVisionModel(
        model_name="custom_vision:latest",
        host="http://192.168.1.100:11434",
        timeout=45.0,
        options={"temperature": 0.5, "num_thread": 4},
    )
    assert custom_model.model_name == "custom_vision:latest"
    assert custom_model.host == "http://192.168.1.100:11434"
    assert custom_model.timeout == 45.0
    assert custom_model.options["temperature"] == 0.5
    assert custom_model.options["num_thread"] == 4

    with open(vision_files["core/vision_models.py"], "r", encoding="utf-8") as f:
        vm_src = f.read()

    cloud_keywords = ["openai", "anthropic", "google.generativeai", "api.openai.com", "azure", "aws"]
    for kw in cloud_keywords:
        assert kw not in vm_src.lower(), f"Cloud keyword '{kw}' found in core/vision_models.py!"
    print("  PASS: VisionModel backend is fully configurable and 100% cloud-free.")

    # -------------------------------------------------------------------------
    # 5. CAMERA-ABSENT / NON-CRASHING STARTUP BEHAVIOR
    # -------------------------------------------------------------------------
    print("\n[AUDIT 5] Verifying Camera-Absent and non-crashing behavior...")
    # Simulate camera on non-existent hardware index
    absent_cam = SystemCamera(device_index=999)
    assert absent_cam._capture is None  # Initialized safely without opening stream

    # Test is_available() returns False safely
    is_avail = absent_cam.is_available()
    print(f"  SystemCamera(device_index=999).is_available() -> {is_avail}")
    assert is_avail is False

    # Test capture_frame() returns None safely
    cap_res = absent_cam.capture_frame()
    print(f"  SystemCamera(device_index=999).capture_frame() -> {cap_res}")
    assert cap_res is None

    # Test Orchestrator routing with absent camera produces clean spoken error
    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    intent_router = IntentRouter()
    tts_outputs = []

    def on_tts(text):
        tts_outputs.append(text)

    absent_agent = VisionAgent(camera=absent_cam, vision_model=fake_model)
    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=None,
        system_prompt="",
        intent_router=intent_router,
        vision_agent=absent_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=on_tts,
    )

    orchestrator.handle_request("What do you see?")
    spoken_err = " ".join(tts_outputs)
    print(f"  Spoken Output for absent camera: '{spoken_err}'")
    assert "tried to access the camera" in spoken_err.lower() or "camera" in spoken_err.lower()
    assert not spoken_err.startswith("{") and "Traceback" not in spoken_err
    print("  PASS: Missing camera gracefully produces spoken error without application crash.")

    # -------------------------------------------------------------------------
    # 6. MOCK HARDWARE VALIDATION
    # -------------------------------------------------------------------------
    print("\n[AUDIT 6] Verifying MockCamera synthetic execution...")
    mock_camera = MockCamera()
    mock_agent = VisionAgent(camera=mock_camera, vision_model=fake_model)

    synthetic_frame = mock_agent.capture_frame(output_path="scratch/pi_audit_synthetic.jpg")
    assert synthetic_frame is not None and os.path.exists(synthetic_frame)
    print(f"  Synthetic Frame Captured: {synthetic_frame} ({os.path.getsize(synthetic_frame)} bytes)")

    # Execute inference on synthetic frame
    infer_res = mock_agent.analyze_image(synthetic_frame, prompt="Describe what you see briefly.")
    print(f"  Inference on Mock Camera Frame: '{infer_res[:80]}...'")
    assert len(infer_res) > 0 and not infer_res.startswith("Vision Error:")
    print("  PASS: Pipeline operates 100% successfully on mock hardware without physical cameras.")

    print("\n" + "=" * 80)
    print("ALL PHASE 7.10A RASPBERRY PI READINESS CHECKS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_pi_readiness_audit()
