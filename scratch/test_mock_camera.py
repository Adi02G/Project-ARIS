"""ARIS Phase 7.2 — CameraInterface and MockCamera Verification Suite.

Tests:
- Test A: MockCamera implements CameraInterface.
- Test B: is_available() == True.
- Test C: Frame capture -> exists, size > 0, valid JPEG, dimensions 640x480.
- Test D: MockCamera(rotation=90) -> dimensions 480x640.
- Test E: release() executes safely without exceptions.
"""

import os
import sys
from PIL import Image

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.camera import CameraInterface, MockCamera


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.2: CAMERA INTERFACE & MOCK CAMERA TEST SUITE")
    print("=" * 70)

    # --------------------------------------------------
    # Test A: Verify MockCamera implements CameraInterface
    # --------------------------------------------------
    print("\n[TEST A] Checking CameraInterface implementation...")
    assert issubclass(MockCamera, CameraInterface), "MockCamera must be a subclass of CameraInterface"
    cam = MockCamera()
    assert isinstance(cam, CameraInterface), "MockCamera instance must be an instance of CameraInterface"
    print("  PASS: MockCamera properly implements CameraInterface.")

    # --------------------------------------------------
    # Test B: Verify is_available() == True
    # --------------------------------------------------
    print("\n[TEST B] Checking is_available()...")
    available = cam.is_available()
    assert available is True, f"Expected is_available() to be True, got {available}"
    print("  PASS: is_available() returned True.")

    # --------------------------------------------------
    # Test C: Capture a standard frame (640x480)
    # --------------------------------------------------
    print("\n[TEST C] Capturing default frame (640x480)...")
    test_c_output = os.path.join(PROJECT_ROOT, "scratch", "test_c_frame.jpg")
    if os.path.exists(test_c_output):
        os.remove(test_c_output)

    captured_path = cam.capture_frame(output_path=test_c_output)
    assert captured_path is not None, "capture_frame() returned None"
    assert os.path.exists(captured_path), f"Captured file does not exist at {captured_path}"
    
    file_size = os.path.getsize(captured_path)
    assert file_size > 0, f"Captured file is empty (size={file_size})"
    print(f"  Captured file: {captured_path} ({file_size} bytes)")

    # Verify valid JPEG and dimensions
    with Image.open(captured_path) as img:
        assert img.format == "JPEG", f"Expected JPEG format, got {img.format}"
        assert img.size == (640, 480), f"Expected dimensions (640, 480), got {img.size}"
        print(f"  Verified JPEG image format: {img.format}, dimensions: {img.size}")
    print("  PASS: Frame captured successfully with valid JPEG format and 640x480 dimensions.")

    # --------------------------------------------------
    # Test D: Create MockCamera(rotation=90) and verify (480x640)
    # --------------------------------------------------
    print("\n[TEST D] Capturing rotated frame (rotation=90)...")
    cam_rot90 = MockCamera(rotation=90)
    test_d_output = os.path.join(PROJECT_ROOT, "scratch", "test_d_frame_rot90.jpg")
    if os.path.exists(test_d_output):
        os.remove(test_d_output)

    rot_path = cam_rot90.capture_frame(output_path=test_d_output)
    assert rot_path is not None, "Rotated capture_frame() returned None"
    assert os.path.exists(rot_path), f"Rotated file does not exist at {rot_path}"

    with Image.open(rot_path) as img:
        assert img.format == "JPEG", f"Expected JPEG format, got {img.format}"
        assert img.size == (480, 640), f"Expected rotated dimensions (480, 640), got {img.size}"
        print(f"  Verified rotated JPEG dimensions: {img.size}")
    print("  PASS: Rotated frame has transposed dimensions (480x640).")

    # --------------------------------------------------
    # Test E: Call release() and verify no exception occurs
    # --------------------------------------------------
    print("\n[TEST E] Calling release()...")
    try:
        cam.release()
        cam_rot90.release()
        print("  PASS: release() executed safely without exceptions.")
    except Exception as e:
        assert False, f"release() raised unexpected exception: {e}"

    print("\n" + "=" * 70)
    print("ALL TESTS (A, B, C, D, E) PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
