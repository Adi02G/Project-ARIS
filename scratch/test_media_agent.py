"""ARIS Phase 8.4 — MediaAgent Unit Test Suite (Mocks).

Validates:
1. MediaAgent initializes with injected interfaces.
2. play_query() calls search on MediaSearchInterface.
3. Known query returns expected MediaResult.
4. First valid result is selected.
5. MockMediaPlayer receives the exact source_url.
6. Empty query handled cleanly without exceptions.
7. No-result query handled cleanly.
8. Search failure handled cleanly without exceptions.
9. Invalid MediaResult handled cleanly.
10. Playback failure handled cleanly.
11. pause() delegated correctly.
12. resume() delegated correctly.
13. stop() delegated correctly.
14. is_playing() delegated correctly.
15. get_state() delegated correctly.
16. get_current_source() delegated correctly.
17. Zero direct dependency on VLC (AST inspection).
18. Zero direct dependency on sounddevice (AST inspection).
19. Zero direct dependency on Raspberry Pi APIs (AST inspection).
"""

import ast
import os
import sys
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent, MediaAgentResponse
from tools.media_player import MediaPlayerInterface, MockMediaPlayer, MediaState
from tools.media_search import MediaSearchInterface, MockMediaSearch, MediaResult


class FailingSearch(MediaSearchInterface):
    """Search mock that simulates backend failure by throwing an exception."""
    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        raise RuntimeError("Simulated upstream search API network timeout")


class FailingPlayer(MediaPlayerInterface):
    """Player mock that simulates hardware/codec initialization failure."""
    def play(self, source: str) -> bool:
        return False
    def pause(self) -> bool:
        return False
    def resume(self) -> bool:
        return False
    def stop(self) -> bool:
        return True
    def is_playing(self) -> bool:
        return False
    def get_state(self) -> MediaState:
        return MediaState.ERROR
    def get_current_source(self) -> Optional[str]:
        return None


def run_tests():
    print("=" * 80)
    print("ARIS PHASE 8.4: MEDIA AGENT UNIT TEST SUITE (MOCK INTERFACES)")
    print("=" * 80)

    # -------------------------------------------------------------------------
    # TEST 1: Initialization with Dependency Injection
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Verifying MediaAgent initialization with injected interfaces...")
    mock_search = MockMediaSearch()
    mock_player = MockMediaPlayer()
    agent = MediaAgent(media_search=mock_search, media_player=mock_player)

    assert agent.media_search is mock_search
    assert agent.media_player is mock_player
    assert agent.get_state() == MediaState.IDLE
    assert agent.is_playing() is False
    assert agent.get_current_source() is None
    print("  PASS: MediaAgent initialized with injected interfaces in IDLE state.")

    # -------------------------------------------------------------------------
    # TEST 2, 3, 4 & 5: play_query(), Selection, and Player Delegation
    # -------------------------------------------------------------------------
    print("\n[TEST 2, 3, 4 & 5] Testing play_query('Starboy')...")
    resp = agent.play_query("Starboy")

    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is True
    assert "Starboy" in resp.message
    assert resp.track is not None
    assert resp.track.title == "Starboy"
    assert resp.state == MediaState.PLAYING
    assert mock_player.is_playing() is True
    assert mock_player.get_current_source() == resp.track.source_url
    assert agent.get_current_track() == resp.track
    print(f"  PASS: play_query('Starboy') selected track and initiated playback: '{resp.message}'")

    # -------------------------------------------------------------------------
    # TEST 6: Empty Query Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Testing empty / whitespace query handling...")
    resp_empty = agent.play_query("")
    assert resp_empty.success is False
    assert "specify a song" in resp_empty.message.lower()

    resp_ws = agent.play_query("   \t\n  ")
    assert resp_ws.success is False
    assert "specify a song" in resp_ws.message.lower()
    print("  PASS: Empty and whitespace queries cleanly rejected without exceptions.")

    # -------------------------------------------------------------------------
    # TEST 7: No-Result Query Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 7] Testing unknown / no-result query...")
    resp_none = agent.play_query("NonexistentTrack987654321")
    assert resp_none.success is False
    assert "No results found" in resp_none.message
    print(f"  PASS: No-result query safely returned: '{resp_none.message}'")

    # -------------------------------------------------------------------------
    # TEST 8: Search Failure Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 8] Testing search backend exception handling...")
    failing_search_agent = MediaAgent(media_search=FailingSearch(), media_player=mock_player)
    resp_fail = failing_search_agent.play_query("Starboy")
    assert resp_fail.success is False
    assert "unavailable" in resp_fail.message.lower()
    print(f"  PASS: Search backend exception safely caught: '{resp_fail.message}'")

    # -------------------------------------------------------------------------
    # TEST 9: Invalid MediaResult Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 9] Testing invalid MediaResult (missing playable source_url)...")
    class InvalidResultSearch(MediaSearchInterface):
        def search(self, query: str, limit: int = 5) -> List[MediaResult]:
            return [
                MediaResult(title="Unplayable Track", artist_or_channel="Ghost", source_url="", source_type="mock")
            ]

    inv_agent = MediaAgent(media_search=InvalidResultSearch(), media_player=mock_player)
    resp_inv = inv_agent.play_query("test")
    assert resp_inv.success is False
    assert "none had a playable" in resp_inv.message.lower()
    print(f"  PASS: MediaResult with empty source_url caught: '{resp_inv.message}'")

    # -------------------------------------------------------------------------
    # TEST 10: Playback Failure Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 10] Testing playback backend failure...")
    failing_player_agent = MediaAgent(media_search=mock_search, media_player=FailingPlayer())
    resp_play_fail = failing_player_agent.play_query("Starboy")
    assert resp_play_fail.success is False
    assert "unable to play" in resp_play_fail.message.lower()
    print(f"  PASS: Playback backend failure gracefully caught: '{resp_play_fail.message}'")

    # -------------------------------------------------------------------------
    # TEST 11: pause() Delegation
    # -------------------------------------------------------------------------
    print("\n[TEST 11] Testing pause() delegation...")
    agent.play_query("Starboy")
    assert agent.is_playing() is True
    assert agent.pause() is True
    assert agent.get_state() == MediaState.PAUSED
    assert agent.is_playing() is False
    print("  PASS: pause() cleanly transitions player to PAUSED.")

    # -------------------------------------------------------------------------
    # TEST 12: resume() Delegation
    # -------------------------------------------------------------------------
    print("\n[TEST 12] Testing resume() delegation...")
    assert agent.resume() is True
    assert agent.get_state() == MediaState.PLAYING
    assert agent.is_playing() is True
    print("  PASS: resume() cleanly transitions player to PLAYING.")

    # -------------------------------------------------------------------------
    # TEST 13: stop() Delegation
    # -------------------------------------------------------------------------
    print("\n[TEST 13] Testing stop() delegation...")
    assert agent.stop() is True
    assert agent.get_state() == MediaState.STOPPED
    assert agent.is_playing() is False
    assert agent.get_current_source() is None
    assert agent.get_current_track() is None

    # Repeated stop is safe
    assert agent.stop() is True
    print("  PASS: stop() cleanly halts playback and clears active track.")

    # -------------------------------------------------------------------------
    # TEST 14, 15 & 16: State & Source Delegation
    # -------------------------------------------------------------------------
    print("\n[TEST 14, 15 & 16] Testing is_playing(), get_state(), and get_current_source()...")
    agent.play("https://direct.test/audio.mp3")
    assert agent.is_playing() is True
    assert agent.get_state() == MediaState.PLAYING
    assert agent.get_current_source() == "https://direct.test/audio.mp3"
    agent.stop()
    assert agent.is_playing() is False
    assert agent.get_state() == MediaState.STOPPED
    assert agent.get_current_source() is None
    print("  PASS: is_playing(), get_state(), and get_current_source() accurately delegate to MediaPlayer.")

    # -------------------------------------------------------------------------
    # TEST 17, 18 & 19: AST Zero Direct Dependencies Verification
    # -------------------------------------------------------------------------
    print("\n[TEST 17, 18 & 19] Verifying zero direct dependencies on VLC, sounddevice, or Pi APIs...")
    agent_path = os.path.join(PROJECT_ROOT, "agents", "media_agent.py")
    with open(agent_path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())

    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                imported.add(n.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])

    forbidden = {"vlc", "python-vlc", "sounddevice", "pyaudio", "cv2", "RPi", "picamera", "yt_dlp", "ytdlp"}
    intersect = imported.intersection(forbidden)
    assert not intersect, f"MediaAgent must not import {intersect}!"

    print(f"  Imported modules: {sorted(list(imported))}")
    print("  PASS: MediaAgent strictly depends on abstract interfaces with zero direct coupling.")

    print("\n" + "=" * 80)
    print("ALL 19 MEDIA AGENT UNIT TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_tests()
