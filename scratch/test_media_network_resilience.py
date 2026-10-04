"""ARIS Phase 8.13 — Deterministic Media Network Resilience Test Suite.

Verifies:
1. Search network failure
2. Search exception
3. Search returns no results
4. Resolver failure (returns None)
5. Resolver exception
6. Resolver returns None
7. Invalid resolved URL (malformed string)
8. Insecure HTTP URL rejected
9. Unresolved YouTube watch URL rejected
10. player.play() returns False
11. player.play() raises exception
12. Failure never reports PLAYING state
13. Repeated failures do not corrupt state
14. Failure -> recovery cycle
15. Recovery -> failure -> recovery cycle
16. Previous playback state remains valid after resolution failure
17. No player call after resolver failure
18. No unresolved URL leak to player
19. Concurrent failure safety across threads
20. MediaAgent remains reusable after multiple failures
"""

import os
import sys
import unittest
import threading
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_player import MediaPlayerInterface, MediaState, MockMediaPlayer
from tools.media_search import MediaSearchInterface, MediaResult
from tools.media_resolver import MediaResolverInterface, MockMediaResolver
from agents.media_agent import MediaAgent


class FailingMediaSearch(MediaSearchInterface):
    """Mock search that simulates network disconnects or exceptions."""

    def __init__(self, mode: str = "empty"):
        self.mode = mode
        self.call_count = 0

    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        self.call_count += 1
        if self.mode == "exception":
            raise ConnectionError("Simulated DNS lookup failure")
        elif self.mode == "timeout":
            raise TimeoutError("Simulated search request timed out")
        elif self.mode == "empty":
            return []
        elif self.mode == "valid":
            return [
                MediaResult(
                    title="Test Song",
                    artist_or_channel="Test Artist",
                    source_url="https://www.youtube.com/watch?v=mock123",
                    source_type="youtube",
                    duration=180.0,
                )
            ]
        return []


class ControllableResolver(MediaResolverInterface):
    """Mock resolver with configurable failure modes."""

    def __init__(self, mode: str = "valid"):
        self.mode = mode
        self.call_count = 0
        self.last_candidate: Optional[MediaResult] = None

    def can_resolve(self, media_result: MediaResult) -> bool:
        if not isinstance(media_result, MediaResult) or not media_result.source_url:
            return False
        return "youtube.com" in media_result.source_url or "youtu.be" in media_result.source_url

    def resolve(self, media_result: MediaResult) -> Optional[MediaResult]:
        self.call_count += 1
        self.last_candidate = media_result
        if self.mode == "none":
            return None
        elif self.mode == "exception":
            raise RuntimeError("Simulated yt-dlp extractor error")
        elif self.mode == "unresolved_watch":
            # Buggy resolver returning the original watch URL
            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url="https://www.youtube.com/watch?v=mock123",
                source_type="youtube",
            )
        elif self.mode == "http_url":
            # Insecure HTTP URL returned
            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url="http://insecure.stream.local/audio.mp3",
                source_type="youtube",
            )
        elif self.mode == "malformed_url":
            # Malformed URL
            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url="not_a_valid_url_at_all",
                source_type="youtube",
            )
        elif self.mode == "valid":
            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url="https://secure.stream.local/audio.m4a",
                source_type="youtube",
            )
        return None


class ControllablePlayer(MediaPlayerInterface):
    """Mock player with configurable failure modes."""

    def __init__(self, mode: str = "normal"):
        self.mode = mode
        self._state = MediaState.IDLE
        self._current_source = None
        self.play_calls = []

    def play(self, source: str) -> bool:
        self.play_calls.append(source)
        if self.mode == "fail_false":
            self._state = MediaState.ERROR
            self._current_source = None
            return False
        elif self.mode == "raise":
            self._state = MediaState.ERROR
            self._current_source = None
            raise RuntimeError("Simulated native audio driver crash")
        elif self.mode == "normal":
            self._state = MediaState.PLAYING
            self._current_source = source
            return True
        return False

    def pause(self) -> bool:
        if self._state == MediaState.PLAYING:
            self._state = MediaState.PAUSED
            return True
        return False

    def resume(self) -> bool:
        if self._state == MediaState.PAUSED:
            self._state = MediaState.PLAYING
            return True
        return False

    def stop(self) -> bool:
        self._state = MediaState.STOPPED
        self._current_source = None
        return True

    def is_playing(self) -> bool:
        return self._state == MediaState.PLAYING

    def get_state(self) -> MediaState:
        return self._state

    def get_current_source(self) -> Optional[str]:
        return self._current_source


class TestMediaNetworkResilience(unittest.TestCase):
    """Comprehensive 20-point deterministic resilience test suite."""

    def test_01_search_network_failure(self):
        """1. Search connection/network failure returns clean response and does not crash."""
        search = FailingMediaSearch(mode="exception")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player)

        resp = agent.play_query("Starboy")
        self.assertFalse(resp.success)
        self.assertIn("Media search is currently unavailable.", resp.message)
        self.assertNotEqual(resp.state, MediaState.PLAYING)
        self.assertEqual(len(player.play_calls), 0)

    def test_02_search_timeout_exception(self):
        """2. Search timeout exception is handled cleanly without exposing stack trace."""
        search = FailingMediaSearch(mode="timeout")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player)

        resp = agent.play_query("Blinding Lights")
        self.assertFalse(resp.success)
        self.assertNotIn("Traceback", resp.message)
        self.assertNotIn("TimeoutError", resp.message)
        self.assertEqual(len(player.play_calls), 0)

    def test_03_search_returns_no_results(self):
        """3. Empty search result returns clean message and never calls player."""
        search = FailingMediaSearch(mode="empty")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player)

        resp = agent.play_query("Nonexistent 12345")
        self.assertFalse(resp.success)
        self.assertIn("No results found", resp.message)
        self.assertEqual(len(player.play_calls), 0)

    def test_04_resolver_returns_none(self):
        """4. Resolver failure (returns None) returns failure and never plays watch URL."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="none")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Starboy")
        self.assertFalse(resp.success)
        self.assertIn("Unable to load the audio stream", resp.message)
        self.assertEqual(len(player.play_calls), 0)
        self.assertNotEqual(player.get_state(), MediaState.PLAYING)

    def test_05_resolver_exception(self):
        """5. Resolver raising unexpected exception is caught cleanly without crash."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="exception")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Starboy")
        self.assertFalse(resp.success)
        self.assertNotIn("Traceback", resp.message)
        self.assertNotIn("RuntimeError", resp.message)
        self.assertEqual(len(player.play_calls), 0)

    def test_06_resolver_returns_none_again(self):
        """6. Re-verifying resolver returning None maintains safe state."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="none")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertEqual(len(player.play_calls), 0)

    def test_07_invalid_resolved_url(self):
        """7. Malformed non-URL string from resolver is rejected before playback."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="malformed_url")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertEqual(len(player.play_calls), 0)

    def test_08_insecure_http_url_rejected(self):
        """8. Insecure plain HTTP stream URL is strictly rejected."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="http_url")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertEqual(len(player.play_calls), 0)

    def test_09_youtube_watch_url_rejected(self):
        """9. Unresolved YouTube watch URL is strictly rejected before player.play()."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="unresolved_watch")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertEqual(len(player.play_calls), 0)

    def test_10_player_play_returns_false(self):
        """10. player.play() returning False is handled cleanly with failure response."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="valid")
        player = ControllablePlayer(mode="fail_false")
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertIn("Unable to play", resp.message)
        self.assertEqual(resp.state, MediaState.ERROR)

    def test_11_player_play_raises_exception(self):
        """11. player.play() raising an unhandled exception does not crash agent."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="valid")
        player = ControllablePlayer(mode="raise")
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertIn("Unable to play", resp.message)
        self.assertEqual(resp.state, MediaState.ERROR)

    def test_12_failure_does_not_report_playing(self):
        """12. Any failure path must never falsely report MediaState.PLAYING."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="none")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        resp = agent.play_query("Test")
        self.assertFalse(resp.success)
        self.assertNotEqual(resp.state, MediaState.PLAYING)
        self.assertFalse(player.is_playing())

    def test_13_repeated_failures(self):
        """13. Successive failures (search, resolver, player) do not corrupt state."""
        player = ControllablePlayer()
        resolver = ControllableResolver()

        # Failure 1: Search exception
        search = FailingMediaSearch(mode="exception")
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)
        r1 = agent.play_query("Q1")
        self.assertFalse(r1.success)

        # Failure 2: Empty search
        search.mode = "empty"
        r2 = agent.play_query("Q2")
        self.assertFalse(r2.success)

        # Failure 3: Resolver failure
        search.mode = "valid"
        resolver.mode = "none"
        r3 = agent.play_query("Q3")
        self.assertFalse(r3.success)

        # Failure 4: Insecure HTTP
        resolver.mode = "http_url"
        r4 = agent.play_query("Q4")
        self.assertFalse(r4.success)

        self.assertEqual(len(player.play_calls), 0)

    def test_14_failure_to_recovery(self):
        """14. A failure immediately followed by a restored network request recovers cleanly."""
        search = FailingMediaSearch(mode="exception")
        resolver = ControllableResolver(mode="none")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        # Step 1: Network failure
        resp_fail = agent.play_query("Offline Query")
        self.assertFalse(resp_fail.success)
        self.assertEqual(len(player.play_calls), 0)

        # Step 2: Network restored
        search.mode = "valid"
        resolver.mode = "valid"
        resp_ok = agent.play_query("Online Query")
        self.assertTrue(resp_ok.success)
        self.assertEqual(resp_ok.state, MediaState.PLAYING)
        self.assertEqual(len(player.play_calls), 1)

    def test_15_recovery_failure_recovery_cycle(self):
        """15. Intermittent cycle: success -> failure -> success works without state poisoning."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="valid")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        # Cycle 1: Success
        r1 = agent.play_query("S1")
        self.assertTrue(r1.success)
        self.assertEqual(player.get_state(), MediaState.PLAYING)

        # Cycle 2: Network drop (failure)
        search.mode = "exception"
        r2 = agent.play_query("F1")
        self.assertFalse(r2.success)

        # Cycle 3: Network returns (success)
        search.mode = "valid"
        r3 = agent.play_query("S2")
        self.assertTrue(r3.success)
        self.assertEqual(player.get_state(), MediaState.PLAYING)

    def test_16_previous_playback_state_preserved_on_resolution_failure(self):
        """16. If music was already playing, a failed second query does not interrupt current player state."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="valid")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        # Start initial track playing
        r1 = agent.play_query("Track 1")
        self.assertTrue(r1.success)
        self.assertEqual(player.get_state(), MediaState.PLAYING)

        # Attempt to play second track with resolver failure
        resolver.mode = "none"
        r2 = agent.play_query("Track 2")
        self.assertFalse(r2.success)
        # Verify previous player state remains untouched (PLAYING)
        self.assertEqual(player.get_state(), MediaState.PLAYING)
        self.assertEqual(player.get_current_source(), "https://secure.stream.local/audio.m4a")

    def test_17_no_player_call_after_resolver_failure(self):
        """17. Confirms strictly that player.play() is never called if resolution yields None."""
        search = FailingMediaSearch(mode="valid")
        resolver = ControllableResolver(mode="none")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        agent.play_query("Test")
        self.assertEqual(len(player.play_calls), 0)

    def test_18_no_unresolved_url_leak_on_direct_play(self):
        """18. Direct call to agent.play(watch_url) is rejected and does not reach player."""
        player = ControllablePlayer()
        search = FailingMediaSearch(mode="empty")
        agent = MediaAgent(media_search=search, media_player=player)

        res = agent.play("https://www.youtube.com/watch?v=unresolved123")
        self.assertFalse(res)
        self.assertEqual(len(player.play_calls), 0)

    def test_19_concurrent_failure_safety(self):
        """19. Concurrent failing queries across threads execute safely without race conditions."""
        search = FailingMediaSearch(mode="exception")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player)

        errors = []

        def worker():
            try:
                resp = agent.play_query("Concurrent Song")
                if resp.success or resp.state == MediaState.PLAYING:
                    errors.append("Falsely reported success")
            except Exception as e:
                errors.append(str(e))

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Thread errors encountered: {errors}")
        self.assertEqual(len(player.play_calls), 0)

    def test_20_agent_remains_reusable_after_failures(self):
        """20. MediaAgent instance remains fully operational for valid commands after 10 failures."""
        search = FailingMediaSearch(mode="exception")
        resolver = ControllableResolver(mode="none")
        player = ControllablePlayer()
        agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

        for i in range(10):
            r = agent.play_query(f"Failing Query {i}")
            self.assertFalse(r.success)

        # Restore working mocks
        search.mode = "valid"
        resolver.mode = "valid"
        r_good = agent.play_query("Working Query")
        self.assertTrue(r_good.success)
        self.assertEqual(r_good.state, MediaState.PLAYING)
        self.assertEqual(agent.get_current_track().title, "Test Song")


if __name__ == "__main__":
    unittest.main()
