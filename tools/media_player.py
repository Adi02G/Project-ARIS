"""ARIS Phase 8.1 — Media Player Abstraction & Mock Media Player.

Provides:
1. MediaState: Documented enum for playback states.
2. MediaPlayerInterface: Hardware- and backend-agnostic abstract base class.
3. MockMediaPlayer: Thread-safe, deterministic mock implementation for testing without audio devices.
"""

from abc import ABC, abstractmethod
from enum import Enum
import importlib
import os
import threading
import time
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


class SystemMediaPlayer(MediaPlayerInterface):
    """Real media playback backend utilizing isolated LibVLC native engine.

    Operates completely decoupled from AudioAgent's in-process PortAudio stream,
    preventing sounddevice.stop() conflicts while supporting local files,
    network URIs, and streaming audio.
    """

    def __init__(self):
        """Initialize SystemMediaPlayer with LibVLC instance and synchronization."""
        self._lock = threading.Lock()
        self._state: MediaState = MediaState.IDLE
        self._current_source: Optional[str] = None
        self._last_play_time: float = 0.0
        self._instance = None
        self._player = None
        self._vlc = self._load_vlc()

        if self._vlc is not None:
            try:
                # --no-video ensures pure audio streaming and minimal CPU usage
                self._instance = self._vlc.Instance("--no-video", "--quiet")
                self._player = self._instance.media_player_new()
            except Exception:
                self._instance = None
                self._player = None

    @staticmethod
    def _load_vlc():
        """Discover LibVLC runtime and dynamically load the python-vlc module."""
        if os.name == "nt":
            for vlc_dir in [
                r"C:\Program Files\VideoLAN\VLC",
                r"C:\Program Files (x86)\VideoLAN\VLC",
            ]:
                if os.path.isdir(vlc_dir):
                    try:
                        os.add_dll_directory(vlc_dir)
                    except Exception:
                        pass
                    if vlc_dir not in os.environ.get("PATH", ""):
                        os.environ["PATH"] = vlc_dir + ";" + os.environ.get("PATH", "")
        try:
            return importlib.import_module("vlc")
        except Exception:
            return None

    def is_available(self) -> bool:
        """Check if underlying LibVLC backend is available and initialized."""
        with self._lock:
            return bool(self._player is not None)

    def play(self, source: str) -> bool:
        """Start playback of media from source (local file or stream URL)."""
        with self._lock:
            if not source or not isinstance(source, str) or not source.strip():
                self._state = MediaState.ERROR
                self._current_source = None
                return False

            if not self._player or not self._instance or self._vlc is None:
                self._state = MediaState.ERROR
                return False

            clean_source = source.strip()

            # Handle local file paths
            is_url = clean_source.startswith("http://") or clean_source.startswith("https://")
            if not is_url:
                local_path = os.path.abspath(clean_source)
                if not os.path.isfile(local_path):
                    self._state = MediaState.ERROR
                    self._current_source = None
                    return False
                target_mrl = local_path
            else:
                target_mrl = clean_source

            try:
                self._player.stop()
                media = self._instance.media_new(target_mrl)
                self._player.set_media(media)
                res = self._player.play()
                if res != 0:
                    self._state = MediaState.ERROR
                    self._current_source = None
                    return False

                # Brief bounded wait for LibVLC engine to acknowledge start of media (leave Stopped/Ended)
                if self._vlc is not None:
                    for _ in range(25):
                        if self._player.get_state() not in (self._vlc.State.Stopped, self._vlc.State.Ended):
                            break
                        time.sleep(0.01)

                self._current_source = clean_source
                self._last_play_time = time.time()
                self._state = MediaState.PLAYING
                return True
            except Exception:
                self._state = MediaState.ERROR
                self._current_source = None
                return False

    def pause(self) -> bool:
        """Pause active media playback."""
        with self._lock:
            if not self._player:
                return False
            if self._get_vlc_state_locked() != MediaState.PLAYING and self._state != MediaState.PLAYING:
                return False

            try:
                self._player.set_pause(1)
                # Bounded confirmation: poll every 10ms, maximum 250ms
                if self._vlc is not None:
                    for _ in range(25):
                        if self._player.get_state() == self._vlc.State.Paused:
                            break
                        time.sleep(0.01)
                self._state = MediaState.PAUSED
                return True
            except Exception:
                self._state = MediaState.ERROR
                return False

    def resume(self) -> bool:
        """Resume paused media playback."""
        with self._lock:
            if not self._player:
                return False
            if self._get_vlc_state_locked() != MediaState.PAUSED and self._state != MediaState.PAUSED:
                return False

            try:
                self._player.set_pause(0)
                # Bounded confirmation: poll every 10ms, maximum 250ms
                if self._vlc is not None:
                    for _ in range(25):
                        if self._player.get_state() in (self._vlc.State.Playing, self._vlc.State.Buffering):
                            break
                        time.sleep(0.01)
                self._last_play_time = time.time()
                self._state = MediaState.PLAYING
                return True
            except Exception:
                self._state = MediaState.ERROR
                return False

    def stop(self) -> bool:
        """Stop media playback and release active track (idempotent)."""
        with self._lock:
            if not self._player:
                self._state = MediaState.STOPPED
                self._current_source = None
                return True

            try:
                self._player.stop()
            except Exception:
                pass

            self._state = MediaState.STOPPED
            self._current_source = None
            return True

    def _get_vlc_state_locked(self) -> MediaState:
        """Internal helper to synchronize state with LibVLC engine."""
        if not self._player or self._vlc is None:
            return self._state

        # If currently in explicit ERROR, IDLE, or PAUSED state, do not let an inactive VLC player override it
        if self._state in (MediaState.ERROR, MediaState.IDLE, MediaState.PAUSED):
            return self._state

        try:
            v_state = self._player.get_state()
            if v_state == self._vlc.State.Playing:
                self._state = MediaState.PLAYING
            elif v_state == self._vlc.State.Paused:
                # Protect active PLAYING state from transient stale Paused state right after resume
                if self._state != MediaState.PLAYING:
                    self._state = MediaState.PAUSED
            elif v_state in (self._vlc.State.Ended, self._vlc.State.Stopped):
                # Protect active PLAYING state from transient pre-buffering Ended/Stopped states
                if self._state == MediaState.PLAYING and (time.time() - self._last_play_time) < 0.8:
                    pass
                else:
                    self._state = MediaState.STOPPED
                    self._current_source = None
            elif v_state == self._vlc.State.Error:
                self._state = MediaState.ERROR
                self._current_source = None
        except Exception:
            pass

        return self._state

    def is_playing(self) -> bool:
        """Query if media is currently actively playing."""
        with self._lock:
            if not self._player:
                return False
            return self._get_vlc_state_locked() == MediaState.PLAYING

    def get_state(self) -> MediaState:
        """Get current playback state."""
        with self._lock:
            return self._get_vlc_state_locked()

    def get_current_source(self) -> Optional[str]:
        """Get URI/path of current media track."""
        with self._lock:
            return self._current_source

    def release(self) -> None:
        """Release underlying LibVLC player and instance resources."""
        with self._lock:
            if self._player:
                try:
                    self._player.stop()
                    self._player.release()
                except Exception:
                    pass
                self._player = None
            if self._instance:
                try:
                    self._instance.release()
                except Exception:
                    pass
                self._instance = None
            self._state = MediaState.STOPPED
            self._current_source = None

    def __del__(self) -> None:
        """Destructor ensuring native LibVLC handles are released on garbage collection."""
        try:
            self.release()
        except Exception:
            pass

