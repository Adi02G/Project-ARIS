"""ARIS Phase 7 — Camera Abstraction & Mock Camera Implementation.

Provides hardware-agnostic CameraInterface and synthetic MockCamera
for development, testing, and CI without requiring physical camera hardware.
"""

from abc import ABC, abstractmethod
from typing import Optional, Tuple
import os
import datetime
from PIL import Image, ImageDraw


class CameraInterface(ABC):
    """Abstract base class for all ARIS camera implementations."""

    @abstractmethod
    def capture_frame(self, output_path: Optional[str] = None) -> Optional[str]:
        """Capture a single image frame and save to output_path.

        Args:
            output_path: Optional destination path for the saved JPEG image.

        Returns:
            str: Path to the captured image file, or None if capture failed.
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if camera device or frame source is operational.

        Returns:
            bool: True if operational, False otherwise.
        """
        pass

    @abstractmethod
    def release(self) -> None:
        """Release underlying camera hardware, streams, or buffers."""
        pass


class MockCamera(CameraInterface):
    """Synthetic mock camera generating deterministic test images without physical hardware."""

    def __init__(
        self,
        default_resolution: Tuple[int, int] = (640, 480),
        rotation: int = 0,
    ):
        """Initialize MockCamera with specified resolution and rotation.

        Args:
            default_resolution: Tuple of (width, height) in pixels.
            rotation: Angle in degrees (0, 90, 180, 270).
        """
        self.resolution = default_resolution
        self.rotation = rotation % 360
        self._default_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "scratch",
            "mock_camera",
        )

    def is_available(self) -> bool:
        """Mock camera is always available in software."""
        return True

    def capture_frame(self, output_path: Optional[str] = None) -> Optional[str]:
        """Generate a deterministic synthetic test frame and save as JPEG.

        Args:
            output_path: Optional destination path. If not provided,
                         saves to scratch/mock_camera/mock_frame.jpg.

        Returns:
            str: Path to the saved JPEG file, or None on failure.
        """
        try:
            if not output_path:
                os.makedirs(self._default_dir, exist_ok=True)
                output_path = os.path.join(self._default_dir, "mock_frame.jpg")
            else:
                out_dir = os.path.dirname(os.path.abspath(output_path))
                if out_dir:
                    os.makedirs(out_dir, exist_ok=True)

            width, height = self.resolution

            # Create synthetic test frame with dark background
            image = Image.new("RGB", (width, height), color=(24, 28, 36))
            draw = ImageDraw.Draw(image)

            # Draw framing border
            margin = 12
            draw.rectangle(
                [(margin, margin), (width - margin, height - margin)],
                outline=(0, 200, 255),
                width=2,
            )

            # Draw center crosshair
            cx, cy = width // 2, height // 2
            draw.line([(cx - 20, cy), (cx + 20, cy)], fill=(0, 255, 128), width=1)
            draw.line([(cx, cy - 20), (cx, cy + 20)], fill=(0, 255, 128), width=1)

            # Embed test metadata text
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            metadata_lines = [
                "ARIS Mock Camera",
                f"Resolution: {width}x{height}",
                f"Rotation: {self.rotation} deg",
                f"Timestamp: {timestamp}",
                "Status: SYNTHETIC TEST PATTERN",
            ]

            y_pos = margin + 16
            for line in metadata_lines:
                draw.text((margin + 16, y_pos), line, fill=(240, 240, 245))
                y_pos += 18

            # Apply rotation if specified (expand=True transposes dimensions appropriately)
            if self.rotation != 0:
                image = image.rotate(self.rotation, expand=True)

            # Save as JPEG
            image.save(output_path, "JPEG", quality=90)
            return output_path

        except Exception as e:
            print(f"[MOCK_CAMERA ERROR] Failed to generate frame: {e}", flush=True)
            return None

    def release(self) -> None:
        """Safely release resources (no-op for mock camera)."""
        pass
