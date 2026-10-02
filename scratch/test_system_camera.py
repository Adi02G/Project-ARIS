"""ARIS Phase 7.7 — SystemCamera Lifecycle Verification Suite.

Tests:
1. TEST 1: Lazy initialization — construction does not open VideoCapture.
2. TEST 2: Capture reuse — consecutive capture_frame() calls reuse the exact same VideoCapture object.
3. TEST 3: Controlled reopen — simulated read failure triggers exactly one reopen and retry.
4. TEST 4: Clean release — release() frees underlying VideoCapture and sets _capture to None.
5. TEST 5: Idempotent release — calling release() repeatedly is completely safe.
6. TEST 6: Real hardware test (if webcam present) — 3 consecutive frame captures reuse the same capture object without MSMF errors.
7. TEST 7: MockCamera regression — verify MockCamera behavior is completely unchanged.
"""

import os
import sys
import numpy as np

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.camera import CameraInterface, SystemCamera, MockCamera


class FakeCv2VideoCapture:
    """Mock OpenCV VideoCapture for deterministic unit testing."""

    instances = []

    def __init__(self, index=0):
        self.index = index
        self.opened = True
        self.released = False
        self.read_calls = 0
        self.fail_next_read = False
        FakeCv2VideoCapture.instances.append(self)

    def isOpened(self):
        return self.opened and not self.released

    def read(self):
        self.read_calls += 1
        if self.fail_next_read:
            return False, None
        # Return a valid synthetic dummy frame
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        return True, frame

    def release(self):
        self.released = True
        self.opened = False


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.7: SYSTEM CAMERA LIFECYCLE TEST SUITE")
    print("=" * 70)

    # --------------------------------------------------
    # TEST 1: Lazy Initialization
    # --------------------------------------------------
    print("\n[TEST 1] Verifying lazy initialization on construction...")
    cam1 = SystemCamera(device_index=0)
    assert cam1._capture is None, f"Expected _capture to be None on construction, got: {cam1._capture}"
    assert issubclass(SystemCamera, CameraInterface)
    print("  PASS: SystemCamera constructed with _capture = None (no device claimed).")

    # --------------------------------------------------
    # TEST 2: VideoCapture Object Reuse (Simulated)
    # --------------------------------------------------
    print("\n[TEST 2] Verifying capture_frame() reuses the same VideoCapture instance...")
    import cv2
    original_videocapture = cv2.VideoCapture
    FakeCv2VideoCapture.instances.clear()
    cv2.VideoCapture = FakeCv2VideoCapture

    try:
        cam2 = SystemCamera(device_index=0, default_path=os.path.join(PROJECT_ROOT, "scratch", "test_reuse_frame.jpg"))
        path1 = cam2.capture_frame()
        first_capture_obj = cam2._capture
        assert first_capture_obj is not None, "Capture object was not initialized on first call"
        assert len(FakeCv2VideoCapture.instances) == 1, "Expected exactly 1 VideoCapture created"

        path2 = cam2.capture_frame()
        second_capture_obj = cam2._capture
        assert second_capture_obj is first_capture_obj, "VideoCapture object was not reused!"
        assert len(FakeCv2VideoCapture.instances) == 1, "New VideoCapture instance was erroneously created!"

        path3 = cam2.capture_frame()
        assert cam2._capture is first_capture_obj, "VideoCapture object changed on 3rd call!"
        assert len(FakeCv2VideoCapture.instances) == 1, "More than 1 VideoCapture was created across 3 captures!"
        print(f"  PASS: All 3 captures reused the exact same VideoCapture instance (id={id(first_capture_obj)}).")
    finally:
        cv2.VideoCapture = original_videocapture
        cam2.release()
        if os.path.exists(os.path.join(PROJECT_ROOT, "scratch", "test_reuse_frame.jpg")):
            os.remove(os.path.join(PROJECT_ROOT, "scratch", "test_reuse_frame.jpg"))

    # --------------------------------------------------
    # TEST 3: Controlled Single Reopen on Read Failure
    # --------------------------------------------------
    print("\n[TEST 3] Verifying controlled single reopen on read failure...")
    FakeCv2VideoCapture.instances.clear()
    cv2.VideoCapture = FakeCv2VideoCapture

    try:
        cam3 = SystemCamera(device_index=0, default_path=os.path.join(PROJECT_ROOT, "scratch", "test_reopen_frame.jpg"))
        # First capture to establish active stream
        cam3.capture_frame()
        initial_cap = cam3._capture
        assert initial_cap is not None
        assert len(FakeCv2VideoCapture.instances) == 1

        # Simulate camera read failure on the active stream
        initial_cap.fail_next_read = True

        # Next capture should detect read failure, release initial_cap, and create ONE new cap
        res = cam3.capture_frame()
        assert res is not None, "Expected capture to succeed after controlled reopen"
        assert initial_cap.released is True, "Failed capture was not released!"
        assert cam3._capture is not initial_cap, "Failed capture was not replaced!"
        assert len(FakeCv2VideoCapture.instances) == 2, f"Expected 2 total instances, got {len(FakeCv2VideoCapture.instances)}"
        print("  PASS: Failed read triggered exactly one controlled reopen and frame retry.")
    finally:
        cv2.VideoCapture = original_videocapture
        cam3.release()
        if os.path.exists(os.path.join(PROJECT_ROOT, "scratch", "test_reopen_frame.jpg")):
            os.remove(os.path.join(PROJECT_ROOT, "scratch", "test_reopen_frame.jpg"))

    # --------------------------------------------------
    # TEST 4: Clean Release
    # --------------------------------------------------
    print("\n[TEST 4] Verifying release() cleans up capture object...")
    FakeCv2VideoCapture.instances.clear()
    cv2.VideoCapture = FakeCv2VideoCapture

    try:
        cam4 = SystemCamera(device_index=0)
        cam4.is_available()
        cap_to_release = cam4._capture
        assert cap_to_release is not None
        assert cap_to_release.released is False

        cam4.release()
        assert cap_to_release.released is True, "Underlying capture was not released!"
        assert cam4._capture is None, "self._capture was not set to None!"
        print("  PASS: release() successfully freed underlying VideoCapture and set _capture = None.")
    finally:
        cv2.VideoCapture = original_videocapture

    # --------------------------------------------------
    # TEST 5: Idempotent Release
    # --------------------------------------------------
    print("\n[TEST 5] Verifying release() is safe to call multiple times...")
    cam5 = SystemCamera(device_index=0)
    for i in range(5):
        cam5.release()
    assert cam5._capture is None
    print("  PASS: Multiple consecutive release() calls executed safely without exceptions.")

    # --------------------------------------------------
    # TEST 6: Real Hardware Consecutive Captures (Windows)
    # --------------------------------------------------
    print("\n[TEST 6] Testing real hardware consecutive captures with SystemCamera...")
    real_cam = SystemCamera(device_index=0, default_path=os.path.join(PROJECT_ROOT, "scratch", "test_real_hardware.jpg"))
    if not real_cam.is_available():
        print("  [SKIPPED] Physical camera unavailable on device index 0.")
    else:
        print("  Physical webcam is available. Running 3 consecutive frame captures...")
        cap_ids = []
        for i in range(1, 4):
            path = real_cam.capture_frame()
            assert path is not None, f"Capture {i} failed on real webcam"
            assert os.path.exists(path), f"Output file does not exist: {path}"
            assert os.path.getsize(path) > 0, f"Output file is empty: {path}"
            cap_ids.append(id(real_cam._capture))
            print(f"  Capture {i} succeeded: {path} (size={os.path.getsize(path)} bytes, cap_id={cap_ids[-1]})")

        assert cap_ids[0] == cap_ids[1] == cap_ids[2], (
            f"Expected same VideoCapture instance across all 3 real captures, got: {cap_ids}"
        )
        print("  PASS: All 3 real webcam captures reused the exact same VideoCapture instance without MSMF buffer errors!")
        real_cam.release()
        assert real_cam._capture is None

        if os.path.exists(os.path.join(PROJECT_ROOT, "scratch", "test_real_hardware.jpg")):
            os.remove(os.path.join(PROJECT_ROOT, "scratch", "test_real_hardware.jpg"))

    # --------------------------------------------------
    # TEST 7: MockCamera Regression
    # --------------------------------------------------
    print("\n[TEST 7] Verifying MockCamera behavior is completely unchanged...")
    mock_cam = MockCamera()
    assert mock_cam.is_available() is True
    mock_frame = mock_cam.capture_frame()
    assert mock_frame is not None and os.path.exists(mock_frame)
    mock_cam.release()
    if os.path.exists(mock_frame):
        os.remove(mock_frame)
    print("  PASS: MockCamera behavior verified completely unchanged.")

    print("\n" + "=" * 70)
    print("ALL SYSTEM CAMERA LIFECYCLE TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
