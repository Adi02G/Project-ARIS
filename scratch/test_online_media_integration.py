"""Deterministic unit tests for Phase 8.12 — Online Media Integration.

Validates:
A. Successful Search -> Resolve -> Play flow
B. Search failure (exception in search)
C. No search results found
D. Resolver cannot resolve (resolver.can_resolve() == False)
E. Resolver failure (returns None or raises exception)
F. Player failure (player.play() fails or raises exception)
G. Local media bypasses online resolver
H. Metadata preservation & enrichment
I. Correct direct stream URL passed to player
J. Unresolved YouTube watch URL is NEVER passed to player
K. Dependency injection contract integrity
L. Repeated play requests lifecycle
M. Multi-threaded concurrency safety

Uses deterministic mocks for all interfaces (zero network calls, zero audio devices).
"""

import os
import sys
import threading
from typing import List, Optional
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from agents.media_agent import MediaAgent, MediaAgentResponse
from tools.media_player import MediaPlayerInterface, MediaState, MockMediaPlayer
from tools.media_resolver import MediaResolverInterface, MockMediaResolver
from tools.media_search import MediaResult, MediaSearchInterface


class FakeSearch(MediaSearchInterface):
    """Customizable mock search provider for unit testing."""

    def __init__(self, catalog: Optional[List[MediaResult]] = None, should_raise: bool = False):
        self.catalog = list(catalog or [])
        self.should_raise = should_raise

    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        if self.should_raise:
            raise RuntimeError("Simulated search network outage")
        if not query or not query.strip():
            return []
        q = query.lower()
        matches = [m for m in self.catalog if q in m.title.lower() or q in m.artist_or_channel.lower()]
        return matches[:limit]


class FakeResolver(MediaResolverInterface):
    """Customizable mock stream resolver for unit testing."""

    def __init__(
        self,
        can_resolve_types: Optional[List[str]] = None,
        should_fail: bool = False,
        should_raise: bool = False,
    ):
        self.can_resolve_types = set(can_resolve_types or ["youtube"])
        self.should_fail = should_fail
        self.should_raise = should_raise
        self.resolved_calls: List[str] = []

    def can_resolve(self, media_result: MediaResult) -> bool:
        if not isinstance(media_result, MediaResult):
            return False
        return media_result.source_type in self.can_resolve_types

    def resolve(self, media_result: MediaResult) -> Optional[MediaResult]:
        self.resolved_calls.append(media_result.source_url)
        if self.should_raise:
            raise RuntimeError("Simulated extractor crash")
        if self.should_fail:
            return None

        # Return mock direct audio stream URL
        stream_url = f"https://streams.mock.cdn/audio/{media_result.metadata.get('media_id', '123')}.m4a"
        new_meta = dict(media_result.metadata)
        new_meta["webpage_url"] = media_result.source_url
        new_meta["stream_url"] = stream_url
        new_meta["is_resolved"] = True
        new_meta["is_stream"] = True

        return MediaResult(
            title=media_result.title,
            artist_or_channel=media_result.artist_or_channel,
            source_url=stream_url,
            source_type=media_result.source_type,
            duration=media_result.duration,
            thumbnail_url=media_result.thumbnail_url,
            metadata=new_meta,
        )


class TestOnlineMediaIntegration(unittest.TestCase):
    """Deterministic integration tests for MediaAgent with search, resolver, and player."""

    def setUp(self):
        self.yt_item = MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd",
            source_url="https://www.youtube.com/watch?v=34Na4j8AVgA",
            source_type="youtube",
            duration=230.0,
            metadata={"media_id": "34Na4j8AVgA", "provider": "youtube"},
        )
        self.local_item = MediaResult(
            title="Local Track",
            artist_or_channel="Local Artist",
            source_url="/path/to/local/sound.wav",
            source_type="local",
            duration=45.0,
            metadata={"origin": "disk"},
        )
        self.player = MockMediaPlayer()

    # -------------------------------------------------------------------------
    # A. Successful Search -> Resolve -> Play
    # -------------------------------------------------------------------------
    def test_successful_search_resolve_play(self):
        """Full pipeline: search yields YouTube watch URL -> resolver yields HTTPS stream -> player plays stream."""
        search = FakeSearch(catalog=[self.yt_item])
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Starboy")

        self.assertTrue(response.success)
        self.assertEqual(response.state, MediaState.PLAYING)
        self.assertIn("Now playing Starboy by The Weeknd", response.message)
        self.assertTrue(self.player.is_playing())

        # Verify resolver was called with canonical watch URL
        self.assertIn("https://www.youtube.com/watch?v=34Na4j8AVgA", resolver.resolved_calls)

        # Verify player received the RESOLVED direct stream URL, NOT the watch URL
        expected_stream = "https://streams.mock.cdn/audio/34Na4j8AVgA.m4a"
        self.assertEqual(self.player.get_current_source(), expected_stream)
        self.assertEqual(self.player.history[-1], ("play", expected_stream))

    # -------------------------------------------------------------------------
    # B. Search Failure (Exception in Search)
    # -------------------------------------------------------------------------
    def test_search_failure_exception(self):
        """When search raises an exception, agent cleanly reports unavailability and does not play."""
        search = FakeSearch(should_raise=True)
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Starboy")

        self.assertFalse(response.success)
        self.assertEqual(response.message, "Media search is currently unavailable.")
        self.assertEqual(len(resolver.resolved_calls), 0)
        self.assertEqual(len(self.player.history), 0)
        self.assertEqual(self.player.get_state(), MediaState.IDLE)

    # -------------------------------------------------------------------------
    # C. No Search Results Found
    # -------------------------------------------------------------------------
    def test_no_search_results(self):
        """When search returns empty list, agent cleanly reports no results and does not play."""
        search = FakeSearch(catalog=[])
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Nonexistent Song")

        self.assertFalse(response.success)
        self.assertIn("No results found for 'Nonexistent Song'", response.message)
        self.assertEqual(len(resolver.resolved_calls), 0)
        self.assertEqual(len(self.player.history), 0)
        self.assertEqual(self.player.get_state(), MediaState.IDLE)

    # -------------------------------------------------------------------------
    # D. Resolver Cannot Resolve
    # -------------------------------------------------------------------------
    def test_resolver_cannot_resolve_bypasses(self):
        """When resolver.can_resolve() is False, source_url is passed directly to player."""
        search = FakeSearch(catalog=[self.local_item])
        # Resolver only handles "youtube", not "local"
        resolver = FakeResolver(can_resolve_types=["youtube"])
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Local Track")

        self.assertTrue(response.success)
        self.assertEqual(len(resolver.resolved_calls), 0, "Resolver should NOT have been called")
        self.assertEqual(self.player.get_current_source(), "/path/to/local/sound.wav")

    # -------------------------------------------------------------------------
    # E. Resolver Failure (Returns None or Raises)
    # -------------------------------------------------------------------------
    def test_resolver_returns_none_fails_safely(self):
        """When resolver fails (returns None), player is NEVER called and watch URL is not played."""
        search = FakeSearch(catalog=[self.yt_item])
        resolver = FakeResolver(should_fail=True)
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Starboy")

        self.assertFalse(response.success)
        self.assertIn("Unable to load the audio stream for 'Starboy'", response.message)
        self.assertFalse(self.player.is_playing())
        self.assertEqual(len(self.player.history), 0, "Player MUST NOT be called when resolver fails")

    def test_resolver_exception_fails_safely(self):
        """When resolver raises an exception, agent cleanly catches it without crashing."""
        search = FakeSearch(catalog=[self.yt_item])
        resolver = FakeResolver(should_raise=True)
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Starboy")

        self.assertFalse(response.success)
        self.assertIn("Unable to load the audio stream for 'Starboy'", response.message)
        self.assertFalse(self.player.is_playing())
        self.assertEqual(len(self.player.history), 0)

    # -------------------------------------------------------------------------
    # F. Player Failure
    # -------------------------------------------------------------------------
    def test_player_play_failure(self):
        """When player.play() returns False, agent reports failure cleanly."""
        search = FakeSearch(catalog=[self.yt_item])
        resolver = FakeResolver()

        # Custom failing player
        class FailingPlayer(MockMediaPlayer):
            def play(self, source: str) -> bool:
                self._state = MediaState.ERROR
                return False

        failing_player = FailingPlayer()
        agent = MediaAgent(media_search=search, media_player=failing_player, media_resolver=resolver)

        response = agent.play_query("Starboy")

        self.assertFalse(response.success)
        self.assertIn("Unable to play 'Starboy'", response.message)
        self.assertEqual(response.state, MediaState.ERROR)
        self.assertIsNone(agent.get_current_track())

    # -------------------------------------------------------------------------
    # G. Local Media Bypasses Online Resolver
    # -------------------------------------------------------------------------
    def test_local_media_bypasses_resolver(self):
        """Local file sources proceed directly to playback without invoking stream resolver."""
        search = FakeSearch(catalog=[self.local_item])
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        res = agent.play_query("Local Track")
        self.assertTrue(res.success)
        self.assertEqual(len(resolver.resolved_calls), 0)
        self.assertEqual(self.player.get_current_source(), "/path/to/local/sound.wav")

    # -------------------------------------------------------------------------
    # H. Metadata Preservation & Enrichment
    # -------------------------------------------------------------------------
    def test_metadata_preservation_and_enrichment(self):
        """Original candidate metadata is preserved and stream metadata is added."""
        search = FakeSearch(catalog=[self.yt_item])
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        response = agent.play_query("Starboy")
        self.assertTrue(response.success)
        self.assertIsNotNone(response.track)
        track = response.track
        assert track is not None

        # Preserved
        self.assertEqual(track.metadata.get("media_id"), "34Na4j8AVgA")
        self.assertEqual(track.metadata.get("provider"), "youtube")
        self.assertEqual(track.metadata.get("webpage_url"), "https://www.youtube.com/watch?v=34Na4j8AVgA")

        # Enriched
        self.assertTrue(track.metadata.get("is_resolved"))
        self.assertTrue(track.metadata.get("is_stream"))
        self.assertEqual(track.source_url, "https://streams.mock.cdn/audio/34Na4j8AVgA.m4a")

    # -------------------------------------------------------------------------
    # I & J. Stream URL Verification: YouTube Watch URL Never Sent to Player
    # -------------------------------------------------------------------------
    def test_unresolved_youtube_watch_url_never_played(self):
        """Strict assertion: No youtube.com/watch URL may EVER be passed to MediaPlayer.play()."""
        search = FakeSearch(catalog=[self.yt_item])
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        agent.play_query("Starboy")

        for action, source in self.player.history:
            if action == "play" and source:
                self.assertNotIn("youtube.com/watch", source, "CRITICAL: YouTube watch URL leaked to MediaPlayer!")
                self.assertNotIn("youtu.be/", source, "CRITICAL: YouTube watch URL leaked to MediaPlayer!")
                self.assertTrue(source.startswith("https://streams.mock.cdn/"), "Player did not receive resolved stream URL!")

    # -------------------------------------------------------------------------
    # K. MediaAgent Remains Dependency Injected
    # -------------------------------------------------------------------------
    def test_dependency_injection_without_resolver(self):
        """MediaAgent constructor functions without resolver (backward compatibility)."""
        search = FakeSearch(catalog=[self.local_item])
        # Instantiate with only 2 parameters as in Phase 8.4
        agent = MediaAgent(media_search=search, media_player=self.player)
        self.assertIsNone(agent.media_resolver)

        res = agent.play_query("Local Track")
        self.assertTrue(res.success)
        self.assertEqual(self.player.get_current_source(), "/path/to/local/sound.wav")

    # -------------------------------------------------------------------------
    # L. Repeated Play Requests
    # -------------------------------------------------------------------------
    def test_repeated_play_requests(self):
        """Successive play queries cleanly transition tracks and state."""
        second_yt = MediaResult(
            title="Bohemian Rhapsody",
            artist_or_channel="Queen",
            source_url="https://www.youtube.com/watch?v=fJ9rUzIMcZQ",
            source_type="youtube",
            duration=360.0,
            metadata={"media_id": "fJ9rUzIMcZQ"},
        )
        search = FakeSearch(catalog=[self.yt_item, second_yt])
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        # Track 1
        res1 = agent.play_query("Starboy")
        self.assertTrue(res1.success)
        self.assertEqual(self.player.get_current_source(), "https://streams.mock.cdn/audio/34Na4j8AVgA.m4a")

        # Track 2
        res2 = agent.play_query("Bohemian Rhapsody")
        self.assertTrue(res2.success)
        self.assertEqual(self.player.get_current_source(), "https://streams.mock.cdn/audio/fJ9rUzIMcZQ.m4a")
        self.assertEqual(agent.get_current_track().title, "Bohemian Rhapsody")  # type: ignore

    # -------------------------------------------------------------------------
    # M. Concurrency Safety
    # -------------------------------------------------------------------------
    def test_concurrent_play_requests_safety(self):
        """Concurrent calls across threads execute safely without race conditions or deadlocks."""
        items = [
            MediaResult(title=f"Song {i}", artist_or_channel="Artist", source_url=f"https://youtube.com/watch?v={i:011d}", source_type="youtube", metadata={"media_id": f"{i:011d}"})
            for i in range(15)
        ]
        search = FakeSearch(catalog=items)
        resolver = FakeResolver()
        agent = MediaAgent(media_search=search, media_player=self.player, media_resolver=resolver)

        exceptions = []

        def worker(idx):
            try:
                agent.play_query(f"Song {idx}")
            except Exception as e:
                exceptions.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(15)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(exceptions), 0)
        self.assertTrue(self.player.is_playing())
        self.assertIsNotNone(agent.get_current_track())


def main():
    suite = unittest.TestLoader().loadTestsFromTestCase(TestOnlineMediaIntegration)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
