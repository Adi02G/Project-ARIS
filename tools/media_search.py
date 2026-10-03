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
