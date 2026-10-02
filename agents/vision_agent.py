"""ARIS Phase 7.5 — Vision Agent.

Coordinates camera frame acquisition and vision model inference.
Hardware-agnostic and provider-independent architecture.
"""

import os
from typing import Optional
from tools.camera import CameraInterface
from core.vision_models import VisionModelInterface


class VisionAgent:
    """Coordinates camera frame capture and vision model inference.

    Delegates hardware interaction to CameraInterface and inference to
    VisionModelInterface, maintaining zero coupling to specific devices
    or model backends.
    """

    def __init__(
        self,
        camera: CameraInterface,
        vision_model: VisionModelInterface,
    ):
        """Initialize VisionAgent with camera and vision model implementations.

        Args:
            camera: Camera device abstraction adhering to CameraInterface.
            vision_model: Vision backend abstraction adhering to VisionModelInterface.
        """
        self.camera = camera
        self.vision_model = vision_model

    def capture_and_analyze(self, prompt: str) -> str:
        """Capture an image from the camera and analyze it with the vision model.

        Args:
            prompt: Text prompt or question describing what to analyze.

        Returns:
            str: Model's natural language response or a clear Vision Error message.
        """
        if not self.camera.is_available():
            return "Vision Error: Camera is unavailable."

        if not self.vision_model.is_available():
            return "Vision Error: Vision model is unavailable."

        try:
            image_path = self.camera.capture_frame()
        except Exception as e:
            return f"Vision Error: Camera capture failed: {e}"

        if not image_path:
            return "Vision Error: Camera failed to capture an image."

        return self.analyze_image(image_path=image_path, prompt=prompt)

    def analyze_image(self, image_path: str, prompt: str) -> str:
        """Analyze a specified image file using the configured vision model.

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

        if not self.vision_model.is_available():
            return "Vision Error: Vision model is unavailable."

        try:
            return self.vision_model.analyze_image(image_path=image_path, prompt=prompt)
        except Exception as e:
            return f"Vision Error: Vision model analysis failed: {e}"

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
        return self.camera.capture_frame(output_path=output_path)
