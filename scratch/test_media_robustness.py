"""ARIS Phase 8.7 — Media Agent Edge Case & Robustness Test Suite.

Validates:
1. Empty query ("")
2. Whitespace query ("   \\t\\n ")
3. Non-string queries (None, 123, [], {}, True)
4. Very long query (> 500 chars / 10,000 chars)
5. Search returns no results
6. Search returns results with empty source_url
7. Search raises an unhandled exception
8. Player.play() raises an unhandled exception
9. Player.pause() raises an unhandled exception
10. Player.resume() raises an unhandled exception
11. Player.stop() raises an unhandled exception
12. MediaAgent remains usable after a failed request
13. Current track/state remains consistent after failure
14. Invalid control sequence (e.g., pause when stopped, resume when playing)
15. Repeated stop (idempotency)
16. Repeated pause (safe rejection)
17. Repeated resume (safe rejection)
"""

import os
import sys
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent, MediaAgentResponse
from tools.media_player import MediaPlayerInterface, MediaState, MockMediaPlayer
from tools.media_search import MediaResult, MediaSearchInterface, MockMediaSearch


class FailingSearch(MediaSearchInterface):
    """Search provider that unconditionally raises an exception."""
    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        raise RuntimeError("Catalog database connectivity lost")


class EmptyUrlSearch(MediaSearchInterface):
    """Search provider returning results with empty or whitespace source_url."""
    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        return [
            MediaResult(
                title="Broken Track",
                artist_or_channel="Ghost Artist",
                source_url="",
                source_type="mock",
            ),
            MediaResult(
                title="Whitespace Track",
                artist_or_channel="Ghost Artist",
                source_url="   ",
                source_type="mock",
            ),
        ]


class FailingPlayer(MediaPlayerInterface):
    """Player that can fail on specific operations with unhandled exceptions."""
    def __init__(self):
        self.fail_play = False
        self.fail_pause = False
        self.fail_resume = False
        self.fail_stop = False
        self._state = MediaState.IDLE
        self._current_source = None

    def play(self, source: str) -> bool:
        if self.fail_play:
            raise RuntimeError("LibVLC native core dump simulated during play")
        self._state = MediaState.PLAYING
        self._current_source = source
        return True

    def pause(self) -> bool:
        if self.fail_pause:
            raise RuntimeError("Hardware output buffer locked during pause")
        self._state = MediaState.PAUSED
        return True

    def resume(self) -> bool:
        if self.fail_resume:
            raise RuntimeError("Audio device underrun during resume")
        self._state = MediaState.PLAYING
        return True

    def stop(self) -> bool:
        if self.fail_stop:
            raise RuntimeError("DirectShow/ALSA bus lockup during stop")
        self._state = MediaState.STOPPED
        self._current_source = None
        return True

    def is_playing(self) -> bool:
        return self._state == MediaState.PLAYING

    def get_state(self) -> MediaState:
        return self._state

    def get_current_source(self) -> Optional[str]:
        return self._current_source


def assert_clean_message(msg: str):
    """Verify that user-facing message is clean and does not contain tracebacks or internal debug junk."""
    assert isinstance(msg, str), f"Message must be str, got {type(msg)}"
    assert "traceback" not in msg.lower(), f"Traceback leaked into message: {msg}"
    assert "exception" not in msg.lower() or "internal" in msg.lower(), f"Raw exception leaked into message: {msg}"
    assert "{" not in msg and "}" not in msg, f"JSON/dict leaked into message: {msg}"


def test_media_robustness_suite():
    print("=" * 80)
    print("ARIS PHASE 8.7: MEDIA AGENT EDGE CASE & ROBUSTNESS TEST SUITE")
    print("=" * 80)

    standard_search = MockMediaSearch()
    standard_player = MockMediaPlayer()
    agent = MediaAgent(media_search=standard_search, media_player=standard_player)

    # -------------------------------------------------------------------------
    # TEST 1: Empty Query
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Testing empty query ('')...")
    resp = agent.play_query("")
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "specify a song" in resp.message.lower()
    assert resp.track is None
    print(f"  PASS: Handled cleanly -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 2: Whitespace Query
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Testing whitespace query ('   \\t\\n ')...")
    resp = agent.play_query("   \t\n  ")
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "specify a song" in resp.message.lower()
    print(f"  PASS: Handled cleanly -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 3: Non-string Queries
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Testing non-string queries (None, 123, [], {}, True)...")
    for bad_input in [None, 123, [], {}, True, 3.14]:
        resp = agent.play_query(bad_input)  # type: ignore
        assert isinstance(resp, MediaAgentResponse)
        assert resp.success is False
        assert_clean_message(resp.message)
        assert "specify a song" in resp.message.lower()
    print("  PASS: All non-string queries cleanly rejected.")

    # -------------------------------------------------------------------------
    # TEST 4: Very Long Query
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Testing very long query (10,000 characters)...")
    long_query = "a" * 10000
    resp = agent.play_query(long_query)
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "too long" in resp.message.lower() or "no results" in resp.message.lower()
    # Ensure the message itself is not bloated with 10k characters
    assert len(resp.message) < 200, f"Message too long: {len(resp.message)} chars"
    print(f"  PASS: Long query safely bounded -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 5: Search Returns No Results
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Testing search with zero matching results...")
    resp = agent.play_query("ZzNonExistentTrack99999zZ")
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "no results found" in resp.message.lower()
    assert resp.track is None
    print(f"  PASS: No results handled cleanly -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 6: Search Returns Results with Empty source_url
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Testing search results with empty/whitespace source_url...")
    empty_url_agent = MediaAgent(media_search=EmptyUrlSearch(), media_player=standard_player)
    resp = empty_url_agent.play_query("Ghost Track")
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "playable audio stream" in resp.message.lower() or "no results" in resp.message.lower()
    assert resp.track is None
    print(f"  PASS: Missing source_url handled cleanly -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 7: Search Raises Exception
    # -------------------------------------------------------------------------
    print("\n[TEST 7] Testing search raising an unhandled exception...")
    failing_search_agent = MediaAgent(media_search=FailingSearch(), media_player=standard_player)
    resp = failing_search_agent.play_query("Starboy")
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "unavailable" in resp.message.lower()
    assert resp.track is None
    print(f"  PASS: Search exception caught gracefully -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 8: Player.play() Raises Exception
    # -------------------------------------------------------------------------
    print("\n[TEST 8] Testing player.play() raising an unhandled exception...")
    flaky_player = FailingPlayer()
    flaky_player.fail_play = True
    flaky_agent = MediaAgent(media_search=standard_search, media_player=flaky_player)
    resp = flaky_agent.play_query("Starboy")
    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is False
    assert_clean_message(resp.message)
    assert "unable to play" in resp.message.lower()
    assert flaky_agent.get_current_track() is None
    print(f"  PASS: Play exception caught gracefully -> '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 9: Player.pause() Raises Exception
    # -------------------------------------------------------------------------
    print("\n[TEST 9] Testing player.pause() raising an unhandled exception...")
    flaky_player.fail_play = False
    flaky_agent.play_query("Starboy")
    assert flaky_agent.is_playing() is True

    flaky_player.fail_pause = True
    ok = flaky_agent.pause()
    assert ok is False, "pause() should return False when underlying player raises"
    resp_pause = flaky_agent.pause_playback()
    assert resp_pause.success is False
    assert_clean_message(resp_pause.message)
    print(f"  PASS: Pause exception caught gracefully -> '{resp_pause.message}'")

    # -------------------------------------------------------------------------
    # TEST 10: Player.resume() Raises Exception
    # -------------------------------------------------------------------------
    print("\n[TEST 10] Testing player.resume() raising an unhandled exception...")
    flaky_player.fail_pause = False
    flaky_player._state = MediaState.PAUSED

    flaky_player.fail_resume = True
    ok = flaky_agent.resume()
    assert ok is False, "resume() should return False when underlying player raises"
    resp_resume = flaky_agent.resume_playback()
    assert resp_resume.success is False
    assert_clean_message(resp_resume.message)
    print(f"  PASS: Resume exception caught gracefully -> '{resp_resume.message}'")

    # -------------------------------------------------------------------------
    # TEST 11: Player.stop() Raises Exception
    # -------------------------------------------------------------------------
    print("\n[TEST 11] Testing player.stop() raising an unhandled exception...")
    flaky_player.fail_stop = True
    ok = flaky_agent.stop()
    assert ok is False, "stop() should return False when player raises"
    resp_stop = flaky_agent.stop_playback()
    assert resp_stop.success is False
    assert_clean_message(resp_stop.message)
    print(f"  PASS: Stop exception caught gracefully -> '{resp_stop.message}'")

    # -------------------------------------------------------------------------
    # TEST 12: MediaAgent Remains Usable After a Failed Request
    # -------------------------------------------------------------------------
    print("\n[TEST 12] Verifying MediaAgent remains fully usable after failure...")
    # First fail on bad search query
    agent.play_query("NonExistentTrack")
    assert agent.get_current_track() is None

    # Then issue valid query
    resp_rec = agent.play_query("Starboy")
    assert resp_rec.success is True
    assert agent.is_playing() is True
    assert agent.get_current_track() is not None
    assert agent.get_current_track().title == "Starboy"
    print(f"  PASS: Agent recovered and playing -> '{resp_rec.message}'")

    # -------------------------------------------------------------------------
    # TEST 13: Track / State Remains Consistent After Failure
    # -------------------------------------------------------------------------
    print("\n[TEST 13] Verifying track/state consistency across failure...")
    # Currently playing Starboy
    assert agent.get_current_track().title == "Starboy"
    # Attempting an invalid query must not wipe current state if rejected upfront
    resp_invalid = agent.play_query("")
    assert resp_invalid.success is False
    # Player state and track should remain intact
    assert agent.get_state() == MediaState.PLAYING
    assert agent.get_current_track().title == "Starboy"
    print("  PASS: Invalid query did not corrupt active playing track or state.")

    # -------------------------------------------------------------------------
    # TEST 14: Invalid Control Sequences
    # -------------------------------------------------------------------------
    print("\n[TEST 14] Verifying invalid control sequences fail cleanly...")
    clean_player = MockMediaPlayer()
    clean_agent = MediaAgent(media_search=standard_search, media_player=clean_player)

    # 1. Pause when IDLE
    assert clean_agent.pause() is False
    resp_ctrl = clean_agent.pause_playback()
    assert resp_ctrl.success is False
    assert_clean_message(resp_ctrl.message)
    assert clean_agent.get_state() == MediaState.IDLE

    # 2. Resume when IDLE
    assert clean_agent.resume() is False
    resp_ctrl = clean_agent.resume_playback()
    assert resp_ctrl.success is False
    assert_clean_message(resp_ctrl.message)
    assert clean_agent.get_state() == MediaState.IDLE

    # 3. Resume when already PLAYING
    clean_agent.play_query("Starboy")
    assert clean_agent.is_playing() is True
    assert clean_agent.resume() is False
    resp_ctrl = clean_agent.resume_playback()
    assert resp_ctrl.success is False
    assert clean_agent.is_playing() is True

    # 4. Pause when already PAUSED
    clean_agent.pause()
    assert clean_agent.get_state() == MediaState.PAUSED
    assert clean_agent.pause() is False
    resp_ctrl = clean_agent.pause_playback()
    assert resp_ctrl.success is False
    assert clean_agent.get_state() == MediaState.PAUSED
    print("  PASS: Invalid control transitions safely rejected without state corruption.")

    # -------------------------------------------------------------------------
    # TEST 15: Repeated Stop (Idempotency)
    # -------------------------------------------------------------------------
    print("\n[TEST 15] Verifying repeated stop idempotency...")
    assert clean_agent.stop() is True
    assert clean_agent.get_state() == MediaState.STOPPED
    assert clean_agent.stop() is True
    assert clean_agent.stop() is True
    assert clean_agent.get_state() == MediaState.STOPPED
    assert clean_agent.get_current_track() is None
    print("  PASS: Repeated stop is strictly idempotent.")

    # -------------------------------------------------------------------------
    # TEST 16: Repeated Pause
    # -------------------------------------------------------------------------
    print("\n[TEST 16] Verifying repeated pause handling...")
    clean_agent.play_query("Starboy")
    assert clean_agent.pause() is True
    assert clean_agent.pause() is False
    assert clean_agent.pause() is False
    assert clean_agent.get_state() == MediaState.PAUSED
    print("  PASS: Repeated pause safely rejected without error.")

    # -------------------------------------------------------------------------
    # TEST 17: Repeated Resume
    # -------------------------------------------------------------------------
    print("\n[TEST 17] Verifying repeated resume handling...")
    assert clean_agent.resume() is True
    assert clean_agent.resume() is False
    assert clean_agent.resume() is False
    assert clean_agent.get_state() == MediaState.PLAYING
    print("  PASS: Repeated resume safely rejected without error.")

    print("\n" + "=" * 80)
    print("ALL 17 MEDIA AGENT ROBUSTNESS & EDGE CASE TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    test_media_robustness_suite()
