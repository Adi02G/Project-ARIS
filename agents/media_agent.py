"""ARIS Phase 8.4 — Media Agent.

Coordinates media search resolution and playback execution via dependency-injected
interfaces (MediaSearchInterface and MediaPlayerInterface).
Maintains complete isolation from audio hardware, concrete player engines, and STT/TTS streams.
"""

import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

from tools.media_player import MediaPlayerInterface, MediaState
from tools.media_resolver import MediaResolverInterface, is_valid_stream_url
from tools.media_search import MediaResult, MediaSearchInterface


def _is_unresolved_web_url(url: Optional[str]) -> bool:
    """Check if URL is an unresolved browser webpage URL (e.g. YouTube watch or search)."""
    if not url or not isinstance(url, str):
        return False
    lower = url.strip().lower()
    return (
        "youtube.com/watch" in lower
        or "youtu.be/" in lower
        or "youtube.com/shorts" in lower
        or "youtube.com/embed" in lower
        or "google.com/search" in lower
    )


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
        media_resolver: Optional[MediaResolverInterface] = None,
    ):
        """Initialize MediaAgent with injected search, playback, and optional resolver implementations.

        Args:
            media_search: Abstract search provider conforming to MediaSearchInterface.
            media_player: Abstract player engine conforming to MediaPlayerInterface.
            media_resolver: Optional stream resolver conforming to MediaResolverInterface.
        """
        self.media_search = media_search
        self.media_player = media_player
        self.media_resolver = media_resolver
        self._current_track: Optional[MediaResult] = None
        self._lock = threading.RLock()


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
        if len(clean_query) > 500:
            return MediaAgentResponse(
                success=False,
                message="The media search query is too long. Please provide a shorter song title or artist.",
                track=None,
                state=self.get_state(),
            )

        # 2. Search using injected MediaSearchInterface
        try:
            results = self.media_search.search(clean_query)
        except Exception:
            print("[MEDIA_SEARCH] Network failure or search exception")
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

        # 5. Optional Stream Resolution (e.g. YouTube watch URL -> direct HTTPS stream)
        track_to_play = selected_track
        if self.media_resolver is not None:
            try:
                if self.media_resolver.can_resolve(selected_track):
                    resolved_track = self.media_resolver.resolve(selected_track)
                    if (
                        not resolved_track
                        or not resolved_track.source_url
                        or not is_valid_stream_url(resolved_track.source_url)
                    ):
                        print("[MEDIA_RESOLVER] Resolution failure")
                        return MediaAgentResponse(
                            success=False,
                            message=f"Unable to load the audio stream for '{selected_track.title}'.",
                            track=selected_track,
                            state=self.get_state(),
                        )
                    track_to_play = resolved_track
            except Exception:
                print("[MEDIA_RESOLVER] Resolution failure")
                return MediaAgentResponse(
                    success=False,
                    message=f"Unable to load the audio stream for '{selected_track.title}'.",
                    track=selected_track,
                    state=self.get_state(),
                )

        # Guard: Unresolved web/watch URLs and insecure HTTP streams must NEVER be passed to playback
        if _is_unresolved_web_url(track_to_play.source_url):
            print("[MEDIA_RESOLVER] Resolution failure: unresolved web URL rejected")
            return MediaAgentResponse(
                success=False,
                message=f"Unable to load the audio stream for '{selected_track.title}'.",
                track=selected_track,
                state=self.get_state(),
            )

        if track_to_play.source_url.startswith("http://"):
            print("[MEDIA_RESOLVER] Resolution failure: insecure HTTP stream rejected")
            return MediaAgentResponse(
                success=False,
                message=f"Unable to load the audio stream for '{selected_track.title}'.",
                track=selected_track,
                state=self.get_state(),
            )

        # 6. Initiate playback through MediaPlayerInterface (synchronized)
        with self._lock:
            try:
                play_success = self.media_player.play(track_to_play.source_url)
            except Exception:
                play_success = False

            if not play_success:
                print("[MEDIA_PLAYER] Playback failure")
                self._current_track = None
                return MediaAgentResponse(
                    success=False,
                    message=f"Unable to play '{selected_track.title}'.",
                    track=selected_track,
                    state=self.get_state(),
                )

            # 7. Success confirmation
            self._current_track = track_to_play
            artist_str = f" by {selected_track.artist_or_channel}" if selected_track.artist_or_channel else ""
            msg = f"Now playing {selected_track.title}{artist_str}."

            return MediaAgentResponse(
                success=True,
                message=msg,
                track=track_to_play,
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

        clean_source = source.strip()
        if _is_unresolved_web_url(clean_source):
            print("[MEDIA_RESOLVER] Rejection: unresolved web URL rejected from direct play")
            return False

        if clean_source.startswith("http://"):
            print("[MEDIA_RESOLVER] Rejection: insecure HTTP stream rejected from direct play")
            return False

        with self._lock:
            try:
                ok = self.media_player.play(clean_source)
                if not ok:
                    print("[MEDIA_PLAYER] Playback failure")
                    self._current_track = None
                return ok
            except Exception:
                print("[MEDIA_PLAYER] Playback failure")
                self._current_track = None
                return False

    def pause(self) -> bool:
        """Pause active media playback.

        Returns:
            bool: True if paused successfully, False if not currently playing.
        """
        with self._lock:
            try:
                return self.media_player.pause()
            except Exception:
                return False

    def resume(self) -> bool:
        """Resume paused media playback.

        Returns:
            bool: True if resumed successfully, False if not currently paused.
        """
        with self._lock:
            try:
                return self.media_player.resume()
            except Exception:
                return False

    def stop(self) -> bool:
        """Stop active or paused media playback (idempotent).

        Returns:
            bool: True if stopped successfully, False otherwise.
        """
        with self._lock:
            try:
                ok = self.media_player.stop()
                if ok:
                    self._current_track = None
                return ok
            except Exception:
                return False

    def pause_playback(self) -> MediaAgentResponse:
        """Pause active media playback and return structured status response."""
        with self._lock:
            if not self.is_playing():
                return MediaAgentResponse(
                    success=False,
                    message="There is no music playing right now.",
                    track=self.get_current_track(),
                    state=self.get_state(),
                )
            try:
                ok = self.media_player.pause()
                msg = "Music paused." if ok else "I could not pause the music."
                return MediaAgentResponse(
                    success=ok,
                    message=msg,
                    track=self.get_current_track(),
                    state=self.get_state(),
                )
            except Exception:
                return MediaAgentResponse(
                    success=False,
                    message="Unable to pause music due to an internal player error.",
                    track=self.get_current_track(),
                    state=self.get_state(),
                )

    def resume_playback(self) -> MediaAgentResponse:
        """Resume paused media playback and return structured status response."""
        with self._lock:
            if self.get_state() != MediaState.PAUSED:
                return MediaAgentResponse(
                    success=False,
                    message="There is no paused music to resume.",
                    track=self.get_current_track(),
                    state=self.get_state(),
                )
            try:
                ok = self.media_player.resume()
                msg = "Resuming playback." if ok else "I could not resume playback."
                return MediaAgentResponse(
                    success=ok,
                    message=msg,
                    track=self.get_current_track(),
                    state=self.get_state(),
                )
            except Exception:
                return MediaAgentResponse(
                    success=False,
                    message="Unable to resume music due to an internal player error.",
                    track=self.get_current_track(),
                    state=self.get_state(),
                )

    def stop_playback(self) -> MediaAgentResponse:
        """Stop active or paused media playback and return structured status response."""
        with self._lock:
            try:
                ok = self.media_player.stop()
                if ok:
                    self._current_track = None
                msg = "Music stopped." if ok else "I could not stop the music."
                return MediaAgentResponse(
                    success=ok,
                    message=msg,
                    track=None,
                    state=self.get_state(),
                )
            except Exception:
                return MediaAgentResponse(
                    success=False,
                    message="Unable to stop music due to an internal player error.",
                    track=None,
                    state=self.get_state(),
                )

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
        with self._lock:
            if self.get_state() in (MediaState.IDLE, MediaState.STOPPED, MediaState.ERROR):
                return None
            return self._current_track

