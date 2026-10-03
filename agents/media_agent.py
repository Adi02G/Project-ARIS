"""ARIS Phase 8.4 — Media Agent.

Coordinates media search resolution and playback execution via dependency-injected
interfaces (MediaSearchInterface and MediaPlayerInterface).
Maintains complete isolation from audio hardware, concrete player engines, and STT/TTS streams.
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional

from tools.media_player import MediaPlayerInterface, MediaState
from tools.media_search import MediaResult, MediaSearchInterface


@dataclass
class MediaAgentResponse:
    """Structured response returned by MediaAgent coordination operations.

    Attributes:
        success: Whether the operation completed successfully.
        message: Natural language status description suitable for speech or display.
        track: The active MediaResult metadata object, if applicable.
        state: The current MediaState of the underlying player.
    """
    success: bool
    message: str
    track: Optional[MediaResult] = None
    state: MediaState = MediaState.IDLE

    def to_dict(self) -> Dict[str, Any]:
        """Serialize response to a plain dictionary."""
        return {
            "success": self.success,
            "message": self.message,
            "track": self.track.to_dict() if self.track else None,
            "state": self.state.value if isinstance(self.state, MediaState) else str(self.state),
        }

    def __getitem__(self, item: str) -> Any:
        """Allow dict-style indexing for backwards and flexible compatibility."""
        return getattr(self, item)

    def __bool__(self) -> bool:
        """Allow evaluating response directly as a boolean."""
        return self.success


class MediaAgent:
    """Coordinates media query resolution and audio playback through decoupled interfaces."""

    def __init__(
        self,
        media_search: MediaSearchInterface,
        media_player: MediaPlayerInterface,
    ):
        """Initialize MediaAgent with injected search and playback implementations.

        Args:
            media_search: Abstract search provider conforming to MediaSearchInterface.
            media_player: Abstract player engine conforming to MediaPlayerInterface.
        """
        self.media_search = media_search
        self.media_player = media_player
        self._current_track: Optional[MediaResult] = None

    def play_query(self, query: str) -> MediaAgentResponse:
        """Search for a media track and initiate playback on the first playable match.

        Args:
            query: Natural language song title, artist, or keyword query.

        Returns:
            MediaAgentResponse: Structured result with user-friendly message and state.
        """
        # 1. Validate query input
        if not isinstance(query, str) or not query.strip():
            return MediaAgentResponse(
                success=False,
                message="Please specify a song or artist to play.",
                track=None,
                state=self.get_state(),
            )

        clean_query = query.strip()

        # 2. Search using injected MediaSearchInterface
        try:
            results = self.media_search.search(clean_query)
        except Exception:
            return MediaAgentResponse(
                success=False,
                message="Media search is currently unavailable.",
                track=None,
                state=self.get_state(),
            )

        # 3. Handle zero search results
        if not results or not isinstance(results, list):
            return MediaAgentResponse(
                success=False,
                message=f"No results found for '{clean_query}'.",
                track=None,
                state=self.get_state(),
            )

        # 4. Result Selection: Select first valid playable MediaResult
        selected_track: Optional[MediaResult] = None
        for item in results:
            if (
                isinstance(item, MediaResult)
                and item.source_url
                and isinstance(item.source_url, str)
                and item.source_url.strip()
            ):
                selected_track = item
                break

        if not selected_track:
            return MediaAgentResponse(
                success=False,
                message=f"Found results for '{clean_query}', but none had a playable audio stream.",
                track=None,
                state=self.get_state(),
            )

        # 5. Initiate playback through MediaPlayerInterface
        try:
            play_success = self.media_player.play(selected_track.source_url)
        except Exception:
            play_success = False

        if not play_success:
            self._current_track = None
            return MediaAgentResponse(
                success=False,
                message=f"Unable to play '{selected_track.title}'.",
                track=selected_track,
                state=self.get_state(),
            )

        # 6. Success confirmation
        self._current_track = selected_track
        artist_str = f" by {selected_track.artist_or_channel}" if selected_track.artist_or_channel else ""
        msg = f"Now playing {selected_track.title}{artist_str}."

        return MediaAgentResponse(
            success=True,
            message=msg,
            track=selected_track,
            state=self.get_state(),
        )

    def play(self, source: str) -> bool:
        """Directly play a media source URL or local file path.

        Args:
            source: Playable stream URL or file path.

        Returns:
            bool: True if playback started successfully, False otherwise.
        """
        if not isinstance(source, str) or not source.strip():
            return False

        try:
            ok = self.media_player.play(source.strip())
            if not ok:
                self._current_track = None
            return ok
        except Exception:
            self._current_track = None
            return False

    def pause(self) -> bool:
        """Pause active media playback.

        Returns:
            bool: True if paused successfully, False if not currently playing.
        """
        try:
            return self.media_player.pause()
        except Exception:
            return False

    def resume(self) -> bool:
        """Resume paused media playback.

        Returns:
            bool: True if resumed successfully, False if not currently paused.
        """
        try:
            return self.media_player.resume()
        except Exception:
            return False

    def stop(self) -> bool:
        """Stop active or paused media playback (idempotent).

        Returns:
            bool: True if stopped successfully, False otherwise.
        """
        try:
            ok = self.media_player.stop()
            if ok:
                self._current_track = None
            return ok
        except Exception:
            return False

    def is_playing(self) -> bool:
        """Check if media is currently actively playing."""
        try:
            return self.media_player.is_playing()
        except Exception:
            return False

    def get_state(self) -> MediaState:
        """Get the current playback state from the underlying media player."""
        try:
            return self.media_player.get_state()
        except Exception:
            return MediaState.ERROR

    def get_current_source(self) -> Optional[str]:
        """Get URI/path of current media source from player."""
        try:
            return self.media_player.get_current_source()
        except Exception:
            return None

    def get_current_track(self) -> Optional[MediaResult]:
        """Get the active MediaResult metadata, or None if idle/stopped."""
        if self.get_state() in (MediaState.IDLE, MediaState.STOPPED, MediaState.ERROR):
            return None
        return self._current_track
