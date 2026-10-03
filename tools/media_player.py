"""ARIS Phase 8.1 — Media Player Abstraction & Mock Media Player.

Provides:
1. MediaState: Documented enum for playback states.
2. MediaPlayerInterface: Hardware- and backend-agnostic abstract base class.
3. MockMediaPlayer: Thread-safe, deterministic mock implementation for testing without audio devices.
"""

from abc import ABC, abstractmethod
from enum import Enum
import threading
from typing import List, Optional, Tuple


class MediaState(str, Enum):
    """Documented playback states for ARIS media subsystems."""
    IDLE = "IDLE"
    PLAYING = "PLAYING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


class MediaPlayerInterface(ABC):
    """Abstract base class defining the hardware- and backend-independent media player contract.

    Encapsulates core playback controls (play, pause, resume, stop) and state queries.
    Strictly decoupled from concrete playback engines (sounddevice, VLC, mpv, yt-dlp, FFmpeg).
    """

    @abstractmethod
    def play(self, source: str) -> bool:
        """Start playback of media from source (URL, file path, or stream identifier).

        Args:
            source: URI, stream URL, or file path to media resource.

        Returns:
            bool: True if playback successfully initiated, False otherwise.
        """
        pass

    @abstractmethod
    def pause(self) -> bool:
        """Pause active media playback.

        Returns:
            bool: True if paused successfully, False if not playing or unsupported.
        """
        pass

    @abstractmethod
    def resume(self) -> bool:
        """Resume paused media playback.

        Returns:
            bool: True if resumed successfully, False if not in PAUSED state.
        """
        pass

    @abstractmethod
    def stop(self) -> bool:
        """Stop active or paused media playback and release playback session.

        Returns:
            bool: True if stopped successfully, False otherwise.
        """
        pass

    @abstractmethod
    def is_playing(self) -> bool:
        """Query if media is currently actively playing.

        Returns:
            bool: True if state is PLAYING, False otherwise.
        """
        pass

    @abstractmethod
    def get_state(self) -> MediaState:
        """Get current playback state.

        Returns:
            MediaState: Current enum state (IDLE, PLAYING, PAUSED, STOPPED, ERROR).
        """
        pass

    @abstractmethod
    def get_current_source(self) -> Optional[str]:
        """Get URI/path of current media track.

        Returns:
            Optional[str]: Current source if playing or paused, None if stopped or idle.
        """
        pass


class MockMediaPlayer(MediaPlayerInterface):
    """Deterministic, thread-safe mock media player for testing without audio hardware or network calls."""

    def __init__(self):
        """Initialize MockMediaPlayer in IDLE state with thread synchronization."""
        self._state: MediaState = MediaState.IDLE
        self._current_source: Optional[str] = None
        self._lock = threading.Lock()
        self._history: List[Tuple[str, Optional[str]]] = []

    def play(self, source: str) -> bool:
        """Simulate starting playback of media from source."""
        with self._lock:
            if not source or not isinstance(source, str) or not source.strip():
                self._state = MediaState.ERROR
                self._current_source = None
                return False

            self._current_source = source.strip()
            self._state = MediaState.PLAYING
            self._history.append(("play", self._current_source))
            return True

    def pause(self) -> bool:
        """Simulate pausing active playback."""
        with self._lock:
            if self._state != MediaState.PLAYING:
                return False

            self._state = MediaState.PAUSED
            self._history.append(("pause", self._current_source))
            return True

    def resume(self) -> bool:
        """Simulate resuming paused playback."""
        with self._lock:
            if self._state != MediaState.PAUSED:
                return False

            self._state = MediaState.PLAYING
            self._history.append(("resume", self._current_source))
            return True

    def stop(self) -> bool:
        """Simulate stopping playback (idempotent when already stopped/idle)."""
        with self._lock:
            if self._state in (MediaState.IDLE, MediaState.STOPPED):
                return True

            self._state = MediaState.STOPPED
            self._history.append(("stop", self._current_source))
            self._current_source = None
            return True

    def is_playing(self) -> bool:
        """Return True if simulated state is PLAYING."""
        with self._lock:
            return self._state == MediaState.PLAYING

    def get_state(self) -> MediaState:
        """Return current simulated MediaState."""
        with self._lock:
            return self._state

    def get_current_source(self) -> Optional[str]:
        """Return current simulated source."""
        with self._lock:
            return self._current_source

    @property
    def history(self) -> List[Tuple[str, Optional[str]]]:
        """Return recorded playback action history for test verification."""
        with self._lock:
            return list(self._history)

    def reset(self) -> None:
        """Reset mock player to initial IDLE state and clear history."""
        with self._lock:
            self._state = MediaState.IDLE
            self._current_source = None
            self._history.clear()
