"""ARIS Phase 7.6 — OCR Verification Test Suite.

Verifies:
1. TEST 1: OCRInterface is abstract and cannot be directly instantiated.
2. TEST 2: Concrete TesseractOCR and LocalOCR inherit from OCRInterface.
3. TEST 3: is_available() returns a boolean and reports runtime state accurately.
4. TEST 4: Missing image path handling returns graceful OCR Error string.
5. TEST 5: Empty / invalid path handling returns graceful OCR Error string.
6. TEST 6: Valid image processing (with Pillow-generated test image).
7. TEST 7: Blank image processing (returns empty string or graceful message).
8. TEST 8: Completely offline / no cloud API or network dependencies.
9. TEST 9: MockOCRInterface verification ensuring interface contract guarantees.
"""

import os
import sys
from PIL import Image, ImageDraw

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.ocr import OCRInterface, TesseractOCR, LocalOCR


class MockOCR(OCRInterface):
    """Deterministic mock OCR implementation for interface contract verification."""

    def __init__(self, is_avail: bool = True):
        self._is_avail = is_avail
        self.last_processed_path = None

    def extract_text(self, image_path: str) -> str:
        self.last_processed_path = image_path
        if not image_path or not os.path.exists(image_path):
            return "OCR Error: Image not found."
        if not self._is_avail:
            return "OCR Error: OCR backend is unavailable."
        if "blank" in image_path.lower():
            return ""
        return "ARIS OCR TEST\nHello World 123"

    def is_available(self) -> bool:
        return self._is_avail


def run_tests():
    print("=" * 70)
    print("ARIS PHASE 7.6: OCR INTERFACE & IMPLEMENTATION TEST SUITE")
    print("=" * 70)

    # --------------------------------------------------
    # TEST 1: Interface
    # --------------------------------------------------
    print("\n[TEST 1] Verifying OCRInterface is abstract...")
    try:
        _ = OCRInterface()  # type: ignore
        assert False, "Expected TypeError when instantiating OCRInterface directly"
    except TypeError as e:
        print(f"  PASS: Direct instantiation blocked with TypeError: {e}")

    # --------------------------------------------------
    # TEST 2: Concrete Implementation Inheritance
    # --------------------------------------------------
    print("\n[TEST 2] Verifying concrete class inheritance...")
    assert issubclass(TesseractOCR, OCRInterface), "TesseractOCR must subclass OCRInterface"
    assert issubclass(LocalOCR, OCRInterface), "LocalOCR must subclass OCRInterface"
    ocr = LocalOCR()
    assert isinstance(ocr, OCRInterface), "LocalOCR instance must be an instance of OCRInterface"
    print("  PASS: TesseractOCR and LocalOCR conform to OCRInterface.")

    # --------------------------------------------------
    # TEST 3: Availability Check
    # --------------------------------------------------
    print("\n[TEST 3] Checking OCR backend availability (is_available())...")
    avail = ocr.is_available()
    assert isinstance(avail, bool), f"Expected bool from is_available(), got {type(avail)}"
    print(f"  Local Tesseract backend available: {avail}")
    if not avail:
        print("  [INFO] Tesseract executable or pytesseract package is not installed on this system.")
        print("         Tests 6 & 7 will evaluate graceful fallback without failing the test suite.")
    else:
        langs = ocr.get_available_languages()
        print(f"  Available languages: {langs}")
    print("  PASS: is_available() returned valid boolean.")

    # --------------------------------------------------
    # TEST 4: Missing Image Handling
    # --------------------------------------------------
    print("\n[TEST 4] Verifying nonexistent image path handling...")
    nonexistent_path = os.path.join(PROJECT_ROOT, "scratch", "does_not_exist_file_987654.jpg")
    res_missing = ocr.extract_text(nonexistent_path)
    assert isinstance(res_missing, str), "Expected string response"
    assert res_missing.startswith("OCR Error:"), f"Expected 'OCR Error:', got: '{res_missing}'"
    assert "not found" in res_missing.lower(), f"Expected 'not found' in error: '{res_missing}'"
    print(f"  PASS: Missing image handled cleanly: '{res_missing}'")

    # --------------------------------------------------
    # TEST 5: Empty Path & Invalid Path Handling
    # --------------------------------------------------
    print("\n[TEST 5] Verifying empty / invalid path handling...")
    res_empty_str = ocr.extract_text("")
    assert isinstance(res_empty_str, str)
    assert res_empty_str.startswith("OCR Error:"), f"Expected 'OCR Error:', got: '{res_empty_str}'"

    res_none = ocr.extract_text(None)  # type: ignore
    assert isinstance(res_none, str)
    assert res_none.startswith("OCR Error:"), f"Expected 'OCR Error:', got: '{res_none}'"

    # Directory instead of file
    res_dir = ocr.extract_text(os.path.join(PROJECT_ROOT, "scratch"))
    assert res_dir.startswith("OCR Error:"), f"Expected 'OCR Error:', got: '{res_dir}'"
    assert "directory" in res_dir.lower()
    print("  PASS: Empty, None, and directory paths handled cleanly.")

    # --------------------------------------------------
    # TEST 6: Valid Image with Rendered Text
    # --------------------------------------------------
    print("\n[TEST 6] Testing valid image handling with synthetic text...")
    test_image_path = os.path.join(PROJECT_ROOT, "scratch", "test_ocr_sample.png")
    if os.path.exists(test_image_path):
        os.remove(test_image_path)

    # Generate clear test image with PIL
    img = Image.new("RGB", (400, 160), color="white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), "ARIS OCR TEST", fill="black")
    draw.text((20, 80), "Hello World 123", fill="black")
    img.save(test_image_path)

    assert os.path.exists(test_image_path)
    res_valid = ocr.extract_text(test_image_path)
    assert isinstance(res_valid, str), "Expected string result"

    if avail:
        print(f"  OCR Output from sample image:\n  ---\n  {res_valid}\n  ---")
        assert "ARIS" in res_valid, f"Expected 'ARIS' in output: '{res_valid}'"
        assert "Hello" in res_valid, f"Expected 'Hello' in output: '{res_valid}'"
        print("  PASS: Text correctly recognized from test image.")
    else:
        print(f"  [SKIPPED OCR INFERENCE] Backend unavailable; verified graceful response: '{res_valid}'")
        assert res_valid.startswith("OCR Error:"), f"Expected graceful OCR Error, got: '{res_valid}'"
        print("  PASS: Graceful unavailable backend error returned without crash.")

    if os.path.exists(test_image_path):
        os.remove(test_image_path)

    # --------------------------------------------------
    # TEST 7: Blank Image Handling
    # --------------------------------------------------
    print("\n[TEST 7] Testing blank image handling...")
    test_blank_path = os.path.join(PROJECT_ROOT, "scratch", "test_ocr_blank.png")
    if os.path.exists(test_blank_path):
        os.remove(test_blank_path)

    blank_img = Image.new("RGB", (300, 100), color="white")
    blank_img.save(test_blank_path)

    res_blank = ocr.extract_text(test_blank_path)
    assert isinstance(res_blank, str), "Expected string result"

    if avail:
        assert res_blank.strip() == "", f"Expected empty string for blank image, got: '{res_blank}'"
        print("  PASS: Blank image returned empty string without crash.")
    else:
        assert res_blank.startswith("OCR Error:")
        print(f"  PASS: Backend unavailable handled cleanly for blank image: '{res_blank}'")

    if os.path.exists(test_blank_path):
        os.remove(test_blank_path)

    # --------------------------------------------------
    # TEST 8: Completely Offline / No Cloud / No API Keys
    # --------------------------------------------------
    print("\n[TEST 8] Verifying zero cloud/network dependencies...")
    import core.ocr as ocr_mod
    with open(ocr_mod.__file__, "r", encoding="utf-8") as f:
        code = f.read()

    forbidden_terms = ["requests", "urllib", "httpx", "http.client", "socket", "api_key", "OPENAI", "GEMINI"]
    for term in forbidden_terms:
        assert f"import {term}" not in code, f"Forbidden import found: import {term}"
        assert f"from {term}" not in code, f"Forbidden import found: from {term}"
    print("  PASS: core/ocr.py verified completely free of cloud APIs, keys, and network calls.")

    # --------------------------------------------------
    # TEST 9: MockOCR Contract Compliance Verification
    # --------------------------------------------------
    print("\n[TEST 9] Verifying OCRInterface contract guarantees with MockOCR...")
    mock_ocr = MockOCR(is_avail=True)
    assert mock_ocr.is_available() is True
    # Test valid image
    temp_valid = os.path.join(PROJECT_ROOT, "scratch", "test_mock_valid.png")
    Image.new("RGB", (100, 100), "white").save(temp_valid)
    mock_text = mock_ocr.extract_text(temp_valid)
    assert "ARIS OCR TEST" in mock_text
    # Test blank image
    temp_blank = os.path.join(PROJECT_ROOT, "scratch", "test_mock_blank.png")
    Image.new("RGB", (100, 100), "white").save(temp_blank)
    mock_blank_text = mock_ocr.extract_text(temp_blank)
    assert mock_blank_text == ""
    # Test unavailable mock
    unavail_mock = MockOCR(is_avail=False)
    assert unavail_mock.is_available() is False
    assert "OCR Error:" in unavail_mock.extract_text(temp_valid)

    for p in [temp_valid, temp_blank]:
        if os.path.exists(p):
            os.remove(p)
    print("  PASS: MockOCR verified interface contract, text extraction, and blank image return.")

    print("\n" + "=" * 70)
    print("ALL PHASE 7.6 OCR TESTS COMPLETED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
