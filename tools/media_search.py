"""ARIS Phase 8.2 — Media Search Interface, Data Model, and Mock Resolver.

Provides:
1. MediaResult: Standardized structured representation of media search results.
2. MediaSearchInterface: Hardware- and provider-agnostic search/resolver contract.
3. MockMediaSearch: Deterministic, offline mock search implementation for unit testing.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class MediaResult:
    """Structured representation of a media query search result.

    Attributes:
        title: Human-readable title of the media track or stream.
        artist_or_channel: Artist, performer, or channel publishing the content.
        source_url: Resolvable URL or direct stream URI suitable for playback.
        source_type: Identifier of media origin (e.g., 'youtube', 'direct_audio', 'stream', 'mock').
        duration: Duration of the track in seconds, or None if unknown/live stream.
        thumbnail_url: Optional image preview / album art URL.
        metadata: Extensible dictionary for provider-specific attributes.
    """
    title: str
    artist_or_channel: str
    source_url: str
    source_type: str
    duration: Optional[float] = None
    thumbnail_url: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert result to a plain serializable dictionary."""
        return {
            "title": self.title,
            "artist_or_channel": self.artist_or_channel,
            "source_url": self.source_url,
            "source_type": self.source_type,
            "duration": self.duration,
            "thumbnail_url": self.thumbnail_url,
            "metadata": dict(self.metadata),
        }


class MediaSearchInterface(ABC):
    """Abstract base class defining the media search and resolution contract.

    Decoupled from network transports, concrete stream extractors (yt-dlp),
    audio hardware, and player engines.
    """

    @abstractmethod
    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        """Search for media tracks matching a query string.

        Args:
            query: Natural language query (e.g. song name, artist, keywords).
            limit: Maximum number of results to return.

        Returns:
            List[MediaResult]: List of matching media results. Returns empty list
            if no matches found or if input query is invalid.
        """
        pass


class MockMediaSearch(MediaSearchInterface):
    """Deterministic, zero-network mock media search provider for testing."""

    # Curated offline catalog for deterministic unit testing
    DEFAULT_CATALOG = [
        MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd ft. Daft Punk",
            source_url="https://mock.aris.local/audio/the_weeknd_starboy.mp3",
            source_type="mock",
            duration=230.0,
            thumbnail_url="https://mock.aris.local/art/starboy.jpg",
            metadata={"album": "Starboy", "year": 2016},
        ),
        MediaResult(
            title="Blinding Lights",
            artist_or_channel="The Weeknd",
            source_url="https://mock.aris.local/audio/the_weeknd_blinding_lights.mp3",
            source_type="mock",
            duration=200.0,
            thumbnail_url="https://mock.aris.local/art/blinding_lights.jpg",
            metadata={"album": "After Hours", "year": 2020},
        ),
        MediaResult(
            title="Bohemian Rhapsody",
            artist_or_channel="Queen",
            source_url="https://mock.aris.local/audio/queen_bohemian_rhapsody.mp3",
            source_type="mock",
            duration=354.0,
            thumbnail_url="https://mock.aris.local/art/bohemian_rhapsody.jpg",
            metadata={"album": "A Night at the Opera", "year": 1975},
        ),
        MediaResult(
            title="Radio Ga Ga",
            artist_or_channel="Queen",
            source_url="https://mock.aris.local/audio/queen_radio_ga_ga.mp3",
            source_type="mock",
            duration=343.0,
            thumbnail_url="https://mock.aris.local/art/the_works.jpg",
            metadata={"album": "The Works", "year": 1984},
        ),
    ]

    def __init__(self, catalog: Optional[List[MediaResult]] = None):
        """Initialize mock media search with default or custom mock catalog."""
        self._catalog = list(catalog if catalog is not None else self.DEFAULT_CATALOG)

    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        """Perform deterministic offline search matching title or artist keywords.

        Args:
            query: Natural language query string.
            limit: Maximum number of matches to return (clamped >= 1).

        Returns:
            List[MediaResult]: Matching results up to limit. Empty list on invalid or missing query.
        """
        # Task 6: Rigorous input validation
        if not isinstance(query, str):
            return []

        clean_query = query.strip()
        if not clean_query:
            return []

        # Guard against absurdly long query injection
        if len(clean_query) > 500:
            return []

        clamped_limit = max(1, limit)
        q_lower = clean_query.lower()

        # Tokenize query for flexible multi-keyword matching
        query_tokens = [tok for tok in q_lower.split() if tok]
        matches: List[MediaResult] = []

        for item in self._catalog:
            searchable_text = f"{item.title.lower()} {item.artist_or_channel.lower()}"
            # Check if full query appears as substring or all query tokens appear in searchable text
            if q_lower in searchable_text or all(tok in searchable_text for tok in query_tokens):
                matches.append(item)
                if len(matches) >= clamped_limit:
                    break

        return matches


try:
    import yt_dlp
except ImportError:
    yt_dlp = None


class YouTubeMediaSearch(MediaSearchInterface):
    """Real YouTube media search provider utilizing yt-dlp's metadata extractor.

    Retrieves structured video metadata and canonical webpage URLs without
    extracting formats, downloading files, or resolving direct audio streams.
    """

    DEFAULT_TIMEOUT: float = 5.0
    MAX_QUERY_LENGTH: int = 500
    MAX_LIMIT: int = 20

    def __init__(self, timeout: float = DEFAULT_TIMEOUT, ydl_opts: Optional[Dict[str, Any]] = None):
        """Initialize YouTubeMediaSearch with network timeout and custom extractor options.

        Args:
            timeout: Network socket timeout in seconds.
            ydl_opts: Optional dictionary to override yt-dlp options (e.g. for deterministic mocking).
        """
        self.timeout = float(timeout)
        self._ydl_opts_override = ydl_opts

    def _get_ydl_opts(self) -> Dict[str, Any]:
        """Construct isolated yt-dlp options configured strictly for pure metadata extraction."""
        if self._ydl_opts_override is not None:
            return dict(self._ydl_opts_override)

        return {
            "extract_flat": True,
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": self.timeout,
            "retries": 0,
            "fragment_retries": 0,
            "default_search": "ytsearch",
            "cachedir": False,
        }

    def search(self, query: str, limit: int = 1) -> List[MediaResult]:
        """Search YouTube for metadata matching a query string without extracting media streams.

        Args:
            query: Natural language search string (song title, artist, keywords).
            limit: Maximum number of search results to return (clamped between 1 and 20).

        Returns:
            List[MediaResult]: Structured media metadata records with canonical YouTube webpage URLs.
            Returns an empty list on invalid input, missing results, or network/extraction errors.
        """
        # 1. Rigorous input validation matching project conventions
        if not isinstance(query, str):
            return []

        clean_query = query.strip()
        if not clean_query:
            return []

        if len(clean_query) > self.MAX_QUERY_LENGTH:
            return []

        if yt_dlp is None:
            return []

        clamped_limit = max(1, min(limit, self.MAX_LIMIT))
        search_target = f"ytsearch{clamped_limit}:{clean_query}"
        ydl_opts = self._get_ydl_opts()

        # 2. Extract metadata via yt-dlp Python API with isolated error handling
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(search_target, download=False)
        except Exception:
            # Handle no internet, DNS errors, timeouts, rate limits cleanly without exposing tracebacks
            print("[MEDIA_SEARCH] Network failure or search error")
            return []

        if not isinstance(info, dict):
            return []

        entries = info.get("entries")
        if entries is None:
            # Single item extraction fallback
            if info.get("id") and info.get("title"):
                entries = [info]
            else:
                return []

        if not isinstance(entries, list):
            return []

        # 3. Map YouTube entries into standard MediaResult contract
        results: List[MediaResult] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue

            media_id = entry.get("id")
            title = entry.get("title")

            # Require non-empty string title
            if not title or not isinstance(title, str) or not title.strip():
                continue

            # Resolve canonical YouTube webpage URL (MUST NOT be a direct audio stream URL)
            raw_url = entry.get("webpage_url") or entry.get("url")
            if raw_url and isinstance(raw_url, str) and raw_url.startswith("http"):
                canonical_url = raw_url.strip()
            elif media_id:
                canonical_url = f"https://www.youtube.com/watch?v={media_id}"
            else:
                continue

            # Resolve artist or channel
            artist_or_channel = (
                entry.get("uploader")
                or entry.get("channel")
                or "YouTube"
            )

            # Resolve duration if available
            raw_duration = entry.get("duration")
            duration: Optional[float] = None
            if raw_duration is not None:
                try:
                    duration = float(raw_duration)
                    if duration < 0:
                        duration = None
                except (ValueError, TypeError):
                    duration = None

            # Resolve thumbnail URL if available
            thumbnail_url: Optional[str] = None
            if entry.get("thumbnail") and isinstance(entry["thumbnail"], str):
                thumbnail_url = entry["thumbnail"].strip()
            elif entry.get("thumbnails") and isinstance(entry["thumbnails"], list):
                for thumb in reversed(entry["thumbnails"]):
                    if isinstance(thumb, dict) and thumb.get("url"):
                        thumbnail_url = str(thumb["url"]).strip()
                        break

            # Structured provider metadata
            metadata: Dict[str, Any] = {
                "provider": "youtube",
                "media_id": str(media_id) if media_id else "",
                "webpage_url": canonical_url,
            }
            if entry.get("view_count") is not None:
                metadata["view_count"] = entry.get("view_count")
            if entry.get("channel_id"):
                metadata["channel_id"] = str(entry.get("channel_id"))
            if entry.get("channel"):
                metadata["channel"] = str(entry.get("channel"))
            if entry.get("uploader"):
                metadata["uploader"] = str(entry.get("uploader"))

            media_result = MediaResult(
                title=title.strip(),
                artist_or_channel=str(artist_or_channel).strip(),
                source_url=canonical_url,
                source_type="youtube",
                duration=duration,
                thumbnail_url=thumbnail_url,
                metadata=metadata,
            )
            results.append(media_result)

            if len(results) >= clamped_limit:
                break

        return results

