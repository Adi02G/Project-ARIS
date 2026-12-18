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


class SystemCamera(CameraInterface):
    """Production camera adapter supporting both OpenCV webcam and Raspberry Pi rpicam-still."""

    def __init__(
        self,
        device_index: int = 0,
        rotation: int = 0,
        default_path: str = "current_image.jpg",
    ):
        """Initialize SystemCamera with lazy lifecycle management.

        Args:
            device_index: OpenCV camera index (default: 0).
            rotation: Rotation angle in degrees (0, 90, 180, 270).
            default_path: Fallback path where captured images are written.
        """
        self.device_index = device_index
        self.rotation = rotation % 360
        self.default_path = default_path
        self.last_captured_path: Optional[str] = None
        self._capture = None

        import atexit

        atexit.register(self.release)

    def _open_capture(self) -> bool:
        """Lazily initialize and open a single reusable OpenCV VideoCapture instance.

        Returns:
            bool: True if capture object is opened and ready, False otherwise.
        """
        import shutil

        # If running on Raspberry Pi with rpicam-still, do not maintain OpenCV capture
        if shutil.which("rpicam-still"):
            return True

        if self._capture is not None:
            if self._capture.isOpened():
                return True
            try:
                self._capture.release()
            except Exception:
                pass
            self._capture = None

        try:
            import cv2

            cap = cv2.VideoCapture(self.device_index)
            if cap.isOpened():
                self._capture = cap
                return True
            else:
                try:
                    cap.release()
                except Exception:
                    pass
                self._capture = None
                return False
        except Exception as e:
            print(f"[SYSTEM_CAMERA ERROR] Failed to open VideoCapture({self.device_index}): {e}", flush=True)
            self._capture = None
            return False

    def is_available(self) -> bool:
        """Check if camera hardware is available without repeatedly probing or thrashing streams.

        Returns:
            bool: True if operational, False otherwise.
        """
        import shutil

        if shutil.which("rpicam-still"):
            return True

        if self._capture is not None and self._capture.isOpened():
            return True

        return self._open_capture()

    def capture_frame(self, output_path: Optional[str] = None) -> Optional[str]:
        """Capture a frame from system hardware and save to disk.

        Reuses the active VideoCapture instance on OpenCV systems to prevent
        MSMF memory exhaustion and buffer allocation errors.

        Args:
            output_path: Optional destination path. Defaults to self.default_path.

        Returns:
            Optional[str]: Path to saved image, or None on failure.
        """
        import shutil
        import subprocess

        target_path = output_path or self.default_path
        rotated_in_memory = False
        try:
            if shutil.which("rpicam-still"):
                subprocess.run(
                    [
                        "rpicam-still",
                        "-t",
                        "500",
                        "-n",
                        "--width",
                        "640",
                        "--height",
                        "480",
                        "-o",
                        target_path,
                    ],
                    check=True,
                )
            else:
                import cv2

                # 1. Ensure capture is open
                if not self._open_capture():
                    return None

                # 2. First read attempt
                ret, frame = self._capture.read()

                # 3. If first read fails, attempt ONE controlled reopen & retry
                if not ret or frame is None:
                    print("[SYSTEM_CAMERA WARNING] Initial frame read failed. Reopening capture...", flush=True)
                    if self._capture is not None:
                        try:
                            self._capture.release()
                        except Exception:
                            pass
                        self._capture = None

                    import time
                    time.sleep(0.3)

                    if not self._open_capture():
                        return None

                    ret, frame = self._capture.read()
                    if not ret or frame is None:
                        print("[SYSTEM_CAMERA ERROR] Retry frame read also failed.", flush=True)
                        return None

                # 4. Apply exact right-angle rotation in memory (matches PIL CCW convention)
                norm_rot = self.rotation % 360
                if norm_rot == 90:
                    frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
                    rotated_in_memory = True
                elif norm_rot == 180:
                    frame = cv2.rotate(frame, cv2.ROTATE_180)
                    rotated_in_memory = True
                elif norm_rot == 270:
                    frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
                    rotated_in_memory = True
                elif norm_rot == 0:
                    rotated_in_memory = True

                # 5. Save frame to disk once
                success = cv2.imwrite(target_path, frame)
                if not success:
                    print(f"[SYSTEM_CAMERA ERROR] Failed to write image to '{target_path}'", flush=True)
                    return None

            # 6. Fallback rotation via Pillow only for arbitrary angles or rpicam-still output
            if not rotated_in_memory and self.rotation != 0 and os.path.exists(target_path):
                from PIL import Image

                with Image.open(target_path) as img:
                    rotated = img.rotate(self.rotation, expand=True)
                    rotated.save(target_path)

            if os.path.exists(target_path):
                self.last_captured_path = target_path
                return target_path
            return None

        except Exception as e:
            print(f"[SYSTEM_CAMERA ERROR] Capture failed: {e}", flush=True)
            return None

    def release(self) -> None:
        """Safely release underlying camera resources. Idempotent and safe to call multiple times."""
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                pass
            self._capture = None

