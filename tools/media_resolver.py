"""ARIS Phase 8.11 — Media Stream Resolver Abstraction, Mock Resolver, and YouTube Resolver.

Provides:
1. MediaResolverInterface: Abstract base class for converting media items to playable stream URLs.
2. MockMediaResolver: Deterministic, zero-network mock resolver for testing.
3. YouTubeMediaResolver: Real audio-only stream extractor using yt-dlp (download=False).
4. Helper functions for stream URL validation and compatibility checks.
"""

from abc import ABC, abstractmethod
import os
import re
import threading
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from tools.media_search import MediaResult

try:
    import yt_dlp
except ImportError:
    yt_dlp = None


def is_valid_stream_url(url: str) -> bool:
    """Validate that a stream URL is a direct HTTPS stream suitable for LibVLC.

    Rejects empty strings, non-HTTPS protocols, canonical YouTube watch pages,
    search result URLs, and local file paths.
    """
    if not url or not isinstance(url, str):
        return False

    clean = url.strip()
    if not clean.startswith("https://"):
        return False

    lower = clean.lower()
    # Reject web browser pages and search results
    if (
        "youtube.com/watch" in lower
        or "youtu.be/" in lower
        or "youtube.com/shorts" in lower
        or "youtube.com/embed" in lower
    ):
        return False

    if "google.com/search" in lower or "duckduckgo.com" in lower:
        return False

    try:
        parsed = urlparse(clean)
        return bool(parsed.scheme == "https" and parsed.netloc)
    except Exception:
        return False


class MediaResolverInterface(ABC):
    """Abstract base class defining the media stream resolution contract.

    Resolves a canonical media reference (e.g. YouTube webpage URL or catalog item)
    into a directly playable HTTPS audio stream URL suitable for SystemMediaPlayer / LibVLC.
    """

    @abstractmethod
    def resolve(self, media_result: MediaResult) -> Optional[MediaResult]:
        """Resolve a MediaResult into a directly playable audio stream.

        Args:
            media_result: Candidate MediaResult containing metadata and canonical URL.

        Returns:
            Optional[MediaResult]: A new MediaResult instance with the playable direct HTTPS
            stream URL in `source_url`, or None if resolution fails or input is invalid.
            The original MediaResult is never mutated.
        """
        pass

    @abstractmethod
    def can_resolve(self, media_result: MediaResult) -> bool:
        """Check whether this resolver can handle the specified MediaResult."""
        pass


class MockMediaResolver(MediaResolverInterface):
    """Deterministic, zero-network mock media stream resolver for testing."""

    DEFAULT_STREAM_PREFIX = "https://mock.aris.local/streams"

    def __init__(
        self,
        stream_prefix: str = DEFAULT_STREAM_PREFIX,
        fail_queries: Optional[List[str]] = None,
        simulate_failure: bool = False,
    ):
        """Initialize mock resolver with custom stream prefix and failure controls.

        Args:
            stream_prefix: HTTPS prefix for simulated audio stream URLs.
            fail_queries: Optional list of track titles or URLs that trigger simulated failure.
            simulate_failure: If True, unconditionally fails all resolution requests.
        """
        self.stream_prefix = stream_prefix.rstrip("/")
        self.fail_queries = set(fail_queries or [])
        self.simulate_failure = simulate_failure
        self._lock = threading.Lock()

    def can_resolve(self, media_result: MediaResult) -> bool:
        """Check if mock resolver can handle the item."""
        if not isinstance(media_result, MediaResult):
            return False
        return bool(media_result.source_url and isinstance(media_result.source_url, str))

    def resolve(self, media_result: MediaResult) -> Optional[MediaResult]:
        """Deterministically resolve a mock media item to a predictable HTTPS stream URL.

        Returns None if input is invalid or configured to fail.
        """
        with self._lock:
            # 1. Input validation
            if not isinstance(media_result, MediaResult):
                return None
            if not media_result.source_url or not isinstance(media_result.source_url, str) or not media_result.source_url.strip():
                return None
            if not media_result.title or not isinstance(media_result.title, str) or not media_result.title.strip():
                return None

            # 2. Configured failure simulation
            if self.simulate_failure:
                return None
            if media_result.title in self.fail_queries or media_result.source_url in self.fail_queries:
                return None

            # 3. Generate predictable HTTPS mock stream URL
            media_id = None
            if isinstance(media_result.metadata, dict):
                media_id = media_result.metadata.get("media_id")

            if not media_id:
                safe_slug = re.sub(r"[^a-zA-Z0-9_]+", "_", media_result.title.lower()).strip("_")
                media_id = safe_slug or "mock_track"

            resolved_stream_url = f"{self.stream_prefix}/{media_id}_audio.m4a"

            # 4. Clone and enrich metadata without mutating original
            new_metadata = dict(media_result.metadata) if isinstance(media_result.metadata, dict) else {}
            new_metadata["webpage_url"] = media_result.source_url
            new_metadata["stream_url"] = resolved_stream_url
            new_metadata["is_resolved"] = True
            new_metadata["is_stream"] = True
            new_metadata["format_id"] = "mock_audio_140"
            new_metadata["audio_codec"] = "aac"
            new_metadata["container"] = "m4a"

            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url=resolved_stream_url,
                source_type=media_result.source_type,
                duration=media_result.duration,
                thumbnail_url=media_result.thumbnail_url,
                metadata=new_metadata,
            )


class YouTubeMediaResolver(MediaResolverInterface):
    """Real YouTube audio stream resolver utilizing yt-dlp's stream extraction.

    Extracts direct HTTPS progressive or adaptive audio-only streams without downloading
    files, creating temporary files on disk, or decoding video frames.
    """

    DEFAULT_TIMEOUT: float = 8.0
    YOUTUBE_URL_PATTERNS = [
        re.compile(r"^(https?://)?(www\.)?(youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/|youtube\.com/shorts/)([a-zA-Z0-9_-]{11})"),
    ]

    def __init__(
        self,
        timeout: float = DEFAULT_TIMEOUT,
        ydl_opts: Optional[Dict[str, Any]] = None,
    ):
        """Initialize YouTubeMediaResolver with network timeout and custom extractor options.

        Args:
            timeout: Network socket timeout in seconds.
            ydl_opts: Optional dictionary to override yt-dlp options (e.g. for testing).
        """
        self.timeout = float(timeout)
        self._ydl_opts_override = ydl_opts
        self._lock = threading.Lock()

    def can_resolve(self, media_result: MediaResult) -> bool:
        """Check whether this resolver can handle the specified MediaResult."""
        if not isinstance(media_result, MediaResult):
            return False
        if not media_result.source_url or not isinstance(media_result.source_url, str):
            return False

        clean_url = media_result.source_url.strip()
        if getattr(media_result, "source_type", None) == "youtube":
            return True

        for pattern in self.YOUTUBE_URL_PATTERNS:
            if pattern.search(clean_url):
                return True

        return False

    def _get_ydl_opts(self) -> Dict[str, Any]:
        """Construct isolated yt-dlp options configured strictly for pure audio-only stream extraction."""
        if self._ydl_opts_override is not None:
            return dict(self._ydl_opts_override)

        return {
            # AUDIO-ONLY: Explicitly request best audio-only stream (M4A/AAC preferred for LibVLC, or Opus/WebM)
            "format": "bestaudio[ext=m4a]/bestaudio/ba",
            # NO DOWNLOAD: Pure URL extraction without touching the filesystem
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": self.timeout,
            "retries": 0,
            "fragment_retries": 0,
            "cachedir": False,
        }

    def resolve(self, media_result: MediaResult) -> Optional[MediaResult]:
        """Extract a direct playable HTTPS audio stream URL from a YouTube MediaResult.

        Args:
            media_result: Candidate MediaResult containing YouTube webpage URL or video ID.

        Returns:
            Optional[MediaResult]: A new MediaResult with direct HTTPS stream URL in `source_url`,
            or None on resolution failure, network error, or invalid input.
        """
        with self._lock:
            # 1. Rigorous input validation
            if not isinstance(media_result, MediaResult):
                return None

            if not media_result.source_url or not isinstance(media_result.source_url, str):
                return None

            clean_url = media_result.source_url.strip()
            if not clean_url:
                return None

            if not self.can_resolve(media_result):
                return None

            if yt_dlp is None:
                return None

            ydl_opts = self._get_ydl_opts()

            # 2. Programmatic stream extraction via yt-dlp (download=False)
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(clean_url, download=False)
            except Exception:
                # Catch network failures, timeouts, extraction errors, missing videos
                print("[MEDIA_RESOLVER] Resolution failure")
                return None

            if not isinstance(info, dict):
                return None

            # 3. Resolve direct audio stream URL
            stream_url = info.get("url")
            if not stream_url or not isinstance(stream_url, str):
                return None

            stream_url = stream_url.strip()

            # 4. Strict direct stream validation
            if not is_valid_stream_url(stream_url):
                return None

            # 5. Extract format and expiry metadata
            format_id = info.get("format_id")
            acodec = info.get("acodec")
            vcodec = info.get("vcodec")
            ext = info.get("ext")

            # Extract expiration timestamp from stream URL if present
            expires_at: Optional[float] = None
            try:
                parsed_qs = parse_qs(urlparse(stream_url).query)
                if "expire" in parsed_qs and parsed_qs["expire"]:
                    expires_at = float(parsed_qs["expire"][0])
            except Exception:
                expires_at = None

            # 6. Preserve and enrich metadata without mutating original
            new_metadata = dict(media_result.metadata) if isinstance(media_result.metadata, dict) else {}
            new_metadata["provider"] = "youtube"
            new_metadata["webpage_url"] = clean_url
            new_metadata["stream_url"] = stream_url
            new_metadata["is_resolved"] = True
            new_metadata["is_stream"] = True

            if format_id:
                new_metadata["format_id"] = str(format_id)
            if acodec:
                new_metadata["audio_codec"] = str(acodec)
            if vcodec:
                new_metadata["video_codec"] = str(vcodec)
            if ext:
                new_metadata["container"] = str(ext)
            if expires_at is not None:
                new_metadata["expires_at"] = expires_at

            # Optional duration refinement if yt-dlp extracted it
            duration = media_result.duration
            raw_duration = info.get("duration")
            if raw_duration is not None:
                try:
                    duration = float(raw_duration)
                except (ValueError, TypeError):
                    pass

            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url=stream_url,
                source_type=media_result.source_type or "youtube",
                duration=duration,
                thumbnail_url=media_result.thumbnail_url or info.get("thumbnail"),
                metadata=new_metadata,
            )
