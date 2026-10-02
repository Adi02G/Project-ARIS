"""ARIS Phase 7.3 — VisionModelInterface Verification Test Suite.

Verifies:
1. VisionModelInterface cannot be instantiated directly (abstract class check).
2. A concrete implementation subclassing VisionModelInterface works.
3. Concrete implementation provides analyze_image() and is_available().
4. analyze_image() returns a string.
5. is_available() returns a boolean.
6. Execution requires zero network connectivity or external APIs.
"""

import sys
import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.vision_models import VisionModelInterface


class DummyTestVisionModel(VisionModelInterface):
    """Minimal offline concrete test model to verify interface compliance."""

    def __init__(self, available: bool = True, mock_response: str = "A test scene description."):
        self._available = available
        self._mock_response = mock_response

    def analyze_image(self, image_path: str, prompt: str) -> str:
        return f"{self._mock_response} Prompt: '{prompt}', Image: '{image_path}'"

    def is_available(self) -> bool:
        return self._available


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.3: VISION MODEL INTERFACE TEST SUITE")
    print("=" * 70)

    # --------------------------------------------------
    # Test 1: Verify VisionModelInterface is abstract
    # --------------------------------------------------
    print("\n[TEST 1] Verifying VisionModelInterface cannot be instantiated directly...")
    try:
        _ = VisionModelInterface()
        assert False, "Expected TypeError when instantiating abstract VisionModelInterface directly"
    except TypeError as e:
        print(f"  PASS: TypeError raised as expected: {e}")

    # --------------------------------------------------
    # Test 2: Subclassing and instantiation
    # --------------------------------------------------
    print("\n[TEST 2] Verifying concrete class inheritance...")
    assert issubclass(DummyTestVisionModel, VisionModelInterface)
    model = DummyTestVisionModel(available=True)
    assert isinstance(model, VisionModelInterface)
    print("  PASS: DummyTestVisionModel properly inherits from VisionModelInterface.")

    # --------------------------------------------------
    # Test 3: Unimplemented abstract methods raise TypeError
    # --------------------------------------------------
    print("\n[TEST 3] Verifying incomplete subclass cannot be instantiated...")
    class IncompleteModel(VisionModelInterface):
        pass

    try:
        _ = IncompleteModel()
        assert False, "Expected TypeError when instantiating subclass without abstract methods"
    except TypeError as e:
        print(f"  PASS: Incomplete subclass blocked with TypeError: {e}")

    # --------------------------------------------------
    # Test 4: analyze_image() returns string
    # --------------------------------------------------
    print("\n[TEST 4] Testing analyze_image() output...")
    res = model.analyze_image("dummy_frame.jpg", "What is in front of me?")
    assert isinstance(res, str), f"Expected str, got {type(res)}"
    assert len(res) > 0, "Expected non-empty string response"
    assert "What is in front of me?" in res
    print(f"  PASS: analyze_image() returned valid string: \"{res}\"")

    # --------------------------------------------------
    # Test 5: is_available() returns boolean
    # --------------------------------------------------
    print("\n[TEST 5] Testing is_available() output...")
    avail_true = model.is_available()
    assert isinstance(avail_true, bool), f"Expected bool, got {type(avail_true)}"
    assert avail_true is True

    model_offline = DummyTestVisionModel(available=False)
    avail_false = model_offline.is_available()
    assert isinstance(avail_false, bool), f"Expected bool, got {type(avail_false)}"
    assert avail_false is False
    print("  PASS: is_available() correctly returns boolean values (True / False).")

    # --------------------------------------------------
    # Test 6: Zero external network/API requirement
    # --------------------------------------------------
    print("\n[TEST 6] Verifying offline/local safety (no network calls, no API keys)...")
    # Verified by inspection: no network libraries imported, purely standard library ABC
    import core.vision_models as vm
    module_vars = dir(vm)
    assert "requests" not in module_vars, "Module must not import 'requests'"
    assert "urllib" not in module_vars, "Module must not import 'urllib'"
    assert "http" not in module_vars, "Module must not import 'http'"
    assert "api_key" not in module_vars, "Module must not contain 'api_key'"
    print("  PASS: VisionModelInterface is completely decoupled from network and external APIs.")

    print("\n" + "=" * 70)
    print("ALL TESTS (1–6) PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
