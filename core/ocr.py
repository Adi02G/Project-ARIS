"""ARIS Phase 7.6 — OCR Interface & Local OCR Implementation.

Hardware-agnostic and provider-independent optical character recognition abstraction.
Designed for offline edge deployment on Raspberry Pi 5 and local development.
"""

from abc import ABC, abstractmethod
import os
import shutil
from typing import List, Optional


class OCRInterface(ABC):
    """Abstract base class defining the contract for all ARIS OCR backends."""

    @abstractmethod
    def extract_text(self, image_path: str) -> str:
        """Extract text from the specified image file.

        Args:
            image_path: Path to the local image file to process.

        Returns:
            str: Extracted text, or an empty string if no text is present.
                 Returns a descriptive error message on failure.
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Return whether the OCR backend and its runtime dependencies are available.

        Returns:
            bool: True if backend engine and binaries are ready, False otherwise.
        """
        pass


class TesseractOCR(OCRInterface):
    """Local offline OCR engine using Tesseract and pytesseract.

    Operates completely offline with zero network connectivity or cloud dependencies.
    Gracefully detects runtime binary presence on Windows and Linux/Raspberry Pi.
    """

    def __init__(
        self,
        default_language: str = "eng",
        tesseract_cmd: Optional[str] = None,
    ):
        """Initialize TesseractOCR.

        Args:
            default_language: Default OCR language code (e.g. 'eng', 'jpn', 'kor').
            tesseract_cmd: Optional explicit path to the tesseract executable.
        """
        self.default_language = default_language
        self.tesseract_cmd = tesseract_cmd or self._find_tesseract_binary()

    @staticmethod
    def _find_tesseract_binary() -> Optional[str]:
        """Locate the tesseract executable on the local system."""
        # 1. Check system PATH
        path_on_system = shutil.which("tesseract")
        if path_on_system:
            return path_on_system

        # 2. Check environment variable override
        env_cmd = os.environ.get("TESSERACT_CMD")
        if env_cmd and os.path.isfile(env_cmd):
            return env_cmd

        # 3. Check common Windows standard installation locations
        if os.name == "nt":
            common_paths = [
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
            ]
            for p in common_paths:
                if os.path.isfile(p):
                    return p

        # 4. Check common Linux/Raspberry Pi paths
        linux_paths = ["/usr/bin/tesseract", "/usr/local/bin/tesseract"]
        for p in linux_paths:
            if os.path.isfile(p):
                return p

        return None

    def is_available(self) -> bool:
        """Check if pytesseract library and the Tesseract executable are operational.

        Returns:
            bool: True if both library and executable respond successfully, False otherwise.
        """
        try:
            import pytesseract  # type: ignore

            cmd = self.tesseract_cmd or self._find_tesseract_binary()
            if not cmd:
                return False

            pytesseract.pytesseract.tesseract_cmd = cmd
            _ = pytesseract.get_tesseract_version()
            return True
        except Exception:
            return False

    def get_available_languages(self) -> List[str]:
        """Return list of language packs installed and available for Tesseract.

        Returns:
            List[str]: List of language codes (e.g. ['eng', 'osd']), or empty list if unavailable.
        """
        if not self.is_available():
            return []
        try:
            import pytesseract  # type: ignore

            cmd = self.tesseract_cmd or self._find_tesseract_binary()
            if cmd:
                pytesseract.pytesseract.tesseract_cmd = cmd
            return pytesseract.get_languages(config="")
        except Exception:
            return []

    def extract_text(self, image_path: str, language: Optional[str] = None) -> str:
        """Extract text from the specified image file using local Tesseract OCR.

        Args:
            image_path: Path to the image file to read.
            language: Optional language code to override default_language for this call.

        Returns:
            str: Extracted text, empty string if no text found, or 'OCR Error: ...' on failure.
                 Never raises unhandled exceptions.
        """
        # 1. Validate image path
        if not image_path or not isinstance(image_path, str) or not image_path.strip():
            return "OCR Error: Invalid or empty image path provided."

        if not os.path.exists(image_path):
            return f"OCR Error: Image file not found at '{image_path}'."

        if os.path.isdir(image_path):
            return f"OCR Error: Specified path '{image_path}' is a directory, not a file."

        if not os.path.isfile(image_path) or os.path.getsize(image_path) == 0:
            return f"OCR Error: Invalid or empty image file at '{image_path}'."

        # 2. Validate backend availability
        if not self.is_available():
            return "OCR Error: OCR backend is unavailable (Tesseract executable or pytesseract not found)."

        # 3. Perform OCR
        try:
            from PIL import Image
            import pytesseract  # type: ignore

            cmd = self.tesseract_cmd or self._find_tesseract_binary()
            if cmd:
                pytesseract.pytesseract.tesseract_cmd = cmd

            selected_lang = language or self.default_language

            with Image.open(image_path) as img:
                raw_text = pytesseract.image_to_string(img, lang=selected_lang)

            if not raw_text or not raw_text.strip():
                return ""

            # Safe whitespace normalization: strip outer whitespace, collapse excess blank lines
            lines = [line.rstrip() for line in raw_text.strip().splitlines()]
            normalized_lines: List[str] = []
            consecutive_blanks = 0
            for line in lines:
                if not line:
                    consecutive_blanks += 1
                    if consecutive_blanks <= 2:
                        normalized_lines.append("")
                else:
                    consecutive_blanks = 0
                    normalized_lines.append(line)

            return "\n".join(normalized_lines)

        except Exception as e:
            return f"OCR Error: Failed to extract text from image: {e}"


# Alias for backward compatibility and provider-independent naming
LocalOCR = TesseractOCR
