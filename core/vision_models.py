"""ARIS Phase 7 — Vision Model Interface.

Hardware-agnostic and provider-independent abstraction for vision model backends.
Enables transparent swapping between cloud APIs and local edge inference.
"""

from abc import ABC, abstractmethod


class VisionModelInterface(ABC):
    """Abstract base class defining the contract for all ARIS vision models."""

    @abstractmethod
    def analyze_image(self, image_path: str, prompt: str) -> str:
        """Analyze an image using the configured vision backend.

        Args:
            image_path: Path to the local image file to inspect.
            prompt: Text prompt or visual question describing what to look for.

        Returns:
            str: Descriptive text response or scene interpretation.
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Return whether the vision backend is available.

        Returns:
            bool: True if the backend is operational and ready to process requests,
                  False otherwise.
        """
        pass
