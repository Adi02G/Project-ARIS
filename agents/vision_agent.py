"""ARIS Phase 7.5 — Vision Agent.

Coordinates camera frame acquisition and vision model inference.
Hardware-agnostic and provider-independent architecture.
"""

import os
import re
from typing import Optional
from tools.camera import CameraInterface
from core.vision_models import VisionModelInterface
from core.ocr import OCRInterface


class VisionAgent:
    """Coordinates camera frame capture, vision model inference, and optional OCR.

    Delegates hardware interaction to CameraInterface, multimodal vision to
    VisionModelInterface, and text recognition to OCRInterface, maintaining
    zero coupling to specific devices or model backends.
    """

    def __init__(
        self,
        camera: CameraInterface,
        vision_model: VisionModelInterface,
        ocr: Optional[OCRInterface] = None,
    ):
        """Initialize VisionAgent with camera, vision model, and optional OCR implementations.

        Args:
            camera: Camera device abstraction adhering to CameraInterface.
            vision_model: Vision backend abstraction adhering to VisionModelInterface.
            ocr: Optional optical character recognition engine adhering to OCRInterface.
        """
        self.camera = camera
        self.vision_model = vision_model
        self.ocr = ocr
        self.last_captured_path: Optional[str] = None

    def _is_ocr_request(self, prompt: str) -> bool:
        """Check if user prompt explicitly requests OCR or reading printed/written text."""
        if not prompt or not isinstance(prompt, str):
            return False
        p = prompt.lower()
        return bool(re.search(r"\b(read (the |this )?text|what text|extract text|ocr|read what is written)\b", p))

    def capture_and_analyze(self, prompt: str) -> str:
        """Capture an image from the camera and analyze it with the vision model or OCR.

        Args:
            prompt: Text prompt or question describing what to analyze.

        Returns:
            str: Model's natural language response or a clear Vision Error message.
        """
        if not self.camera.is_available():
            return "Vision Error: Camera is unavailable."

        # Route to OCR if text reading was explicitly requested
        if self._is_ocr_request(prompt):
            if not self.ocr or not self.ocr.is_available():
                return "I cannot read the text because the OCR engine is not installed or unavailable."
            try:
                image_path = self.camera.capture_frame()
                self.last_captured_path = image_path
            except Exception as e:
                return f"Vision Error: Camera capture failed: {e}"
            if not image_path:
                return "Vision Error: Camera failed to capture an image."
            return self.read_text(image_path=image_path)

        if not self.vision_model.is_available():
            return "Vision Error: Vision model is unavailable."

        try:
            image_path = self.camera.capture_frame()
            self.last_captured_path = image_path
        except Exception as e:
            return f"Vision Error: Camera capture failed: {e}"

        if not image_path:
            return "Vision Error: Camera failed to capture an image."

        return self.analyze_image(image_path=image_path, prompt=prompt)

    def analyze_image(self, image_path: str, prompt: str) -> str:
        """Analyze a specified image file using the configured vision model or OCR.

        Args:
            image_path: Path to the image file to analyze.
            prompt: Text prompt or question describing what to analyze.

        Returns:
            str: Model's natural language response or a clear Vision Error message.
        """
        if not image_path or not isinstance(image_path, str):
            return "Vision Error: Invalid image path provided."

        if not os.path.exists(image_path):
            return f"Vision Error: Image file not found at '{image_path}'."

        if not os.path.isfile(image_path) or os.path.getsize(image_path) == 0:
            return f"Vision Error: Invalid or empty image file at '{image_path}'."

        # Route to OCR if text reading was explicitly requested
        if self._is_ocr_request(prompt):
            return self.read_text(image_path=image_path)

        if not self.vision_model.is_available():
            return "Vision Error: Vision model is unavailable."

        try:
            return self.vision_model.analyze_image(image_path=image_path, prompt=prompt)
        except Exception as e:
            return f"Vision Error: Vision model analysis failed: {e}"

    def read_text(self, image_path: Optional[str] = None) -> str:
        """Extract text from an image using OCR with graceful status reporting.

        Args:
            image_path: Optional path to image. If None, captures a frame from camera.

        Returns:
            str: Extracted text or natural language status message.
        """
        if not self.ocr:
            return "OCR is not configured on this system."

        if not self.ocr.is_available():
            return "I cannot read the text because the OCR engine is not installed or unavailable."

        target_path = image_path
        if not target_path:
            if not self.camera.is_available():
                return "Vision Error: Camera is unavailable."
            try:
                target_path = self.camera.capture_frame()
                self.last_captured_path = target_path
            except Exception as e:
                return f"Vision Error: Camera capture failed: {e}"
            if not target_path:
                return "Vision Error: Camera failed to capture an image."

        if not os.path.exists(target_path):
            return f"Vision Error: Image file not found at '{target_path}'."

        result = self.ocr.extract_text(target_path)
        if result.startswith("OCR Error:"):
            return "I encountered an error trying to read the text in the image."
        if not result.strip():
            return "I could not find any readable text in the image."
        return result.strip()

    def is_ready(self) -> bool:
        """Return True if both camera and vision model are available."""
        try:
            return bool(self.camera.is_available() and self.vision_model.is_available())
        except Exception:
            return False

    def capture_frame(self, output_path: Optional[str] = None) -> Optional[str]:
        """Capture a single frame via the camera interface."""
        if not self.camera.is_available():
            return None
        frame = self.camera.capture_frame(output_path=output_path)
        if frame:
            self.last_captured_path = frame
        return frame

