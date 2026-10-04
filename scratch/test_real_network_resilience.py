"""ARIS Phase 8.13 — Real Network Resilience & Bounded Failure Test Suite.

Safe controlled network failure tests:
1. YouTube search with short timeout against an unreachable address (TEST-NET-1: 192.0.2.1)
2. YouTube resolver resolution with a nonexistent video ID (YouTube returns cleanly without crashing)
3. LibVLC SystemMediaPlayer with an invalid / unreachable HTTPS stream URL
4. Full MediaAgent handling of real search and resolution failures
5. Resource cleanup and zero-download verification
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_search import YouTubeMediaSearch, MediaResult
from tools.media_resolver import YouTubeMediaResolver
from tools.media_player import SystemMediaPlayer, MediaState
from agents.media_agent import MediaAgent


def test_real_network_resilience():
    print("=" * 70)
    print("PHASE 8.13 REAL NETWORK RESILIENCE TEST")
    print("=" * 70)

    # Count initial files on disk to guarantee zero downloads
    root_files_before = len([f for f in os.listdir(PROJECT_ROOT) if os.path.isfile(os.path.join(PROJECT_ROOT, f))])
    scratch_dir = os.path.join(PROJECT_ROOT, "scratch")
    scratch_files_before = len([f for f in os.listdir(scratch_dir) if os.path.isfile(os.path.join(scratch_dir, f))])

    # -------------------------------------------------------------------------
    # TEST 1: YouTube Search with Unreachable Endpoint / Bounded Timeout
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Testing YouTube search with bounded timeout against unreachable endpoint...")
    # Use 2.0s bounded timeout
    failing_search = YouTubeMediaSearch(
        timeout=2.0,
        ydl_opts={
            "extract_flat": True,
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 2.0,
            "retries": 0,
            # RFC 2606 reserved .invalid TLD: fails DNS instantaneously without TCP SYN backoff
            "proxy": "http://offline-test.invalid:8080",
        },
    )

    t0 = time.perf_counter()
    results = failing_search.search("Starboy")
    search_latency = time.perf_counter() - t0

    assert results == [], f"Expected empty results on unreachable network, got {len(results)}"
    assert search_latency < 5.0, f"Search failure took too long ({search_latency:.2f}s, expected < 5s)"
    print(f"  PASS: Unreachable search failed gracefully in {search_latency:.3f}s with 0 results.")

    # -------------------------------------------------------------------------
    # TEST 2: YouTube Stream Resolver with Nonexistent Video ID
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Testing YouTube resolver with nonexistent YouTube video ID...")
    resolver = YouTubeMediaResolver(timeout=3.0)
    nonexistent_candidate = MediaResult(
        title="Nonexistent Track",
        artist_or_channel="None",
        source_url="https://www.youtube.com/watch?v=NONEXISTENT_9999999999999",
        source_type="youtube",
    )

    t0 = time.perf_counter()
    res = resolver.resolve(nonexistent_candidate)
    resolve_latency = time.perf_counter() - t0

    assert res is None, "Expected None for nonexistent YouTube video"
    assert resolve_latency < 6.0, f"Resolution failure took too long ({resolve_latency:.2f}s)"
    print(f"  PASS: Nonexistent video resolution failed gracefully in {resolve_latency:.3f}s (returned None).")

    # -------------------------------------------------------------------------
    # TEST 3: SystemMediaPlayer with Unreachable HTTPS Stream
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Testing SystemMediaPlayer with unreachable HTTPS stream...")
    player = SystemMediaPlayer()
    if not player.is_available():
        print("  [SKIP] LibVLC not available on host system.")
        return

    try:
        t0 = time.perf_counter()
        # Non-routable HTTPS stream URL
        unreachable_url = "https://offline-stream.invalid:8443/fake_audio_stream.m4a"
        play_ok = player.play(unreachable_url)
        # LibVLC starts playback asynchronously; wait up to 1.5s for network buffer timeout/error
        time.sleep(1.0)
        state_after = player.get_state()
        player_latency = time.perf_counter() - t0

        # State should either be STOPPED, ERROR, or is_playing() must be False
        assert player.is_playing() is False, "Player must not report actively playing on dead stream"
        assert state_after != MediaState.PLAYING, "Player state must not be PLAYING on dead stream"
        print(f"  PASS: Unreachable HTTPS stream handled safely (state={state_after}, is_playing={player.is_playing()}) in {player_latency:.3f}s.")

        # Test stop and release after dead stream
        player.stop()
        assert player.get_state() == MediaState.STOPPED
        print("  PASS: Player successfully returned to STOPPED state.")

        # -------------------------------------------------------------------------
        # TEST 4: Full MediaAgent Handling with Real Failing Components
        # -------------------------------------------------------------------------
        print("\n[TEST 4] Testing MediaAgent end-to-end with real failing search...")
        agent = MediaAgent(media_search=failing_search, media_player=player, media_resolver=resolver)
        t0 = time.perf_counter()
        resp = agent.play_query("Starboy")
        agent_latency = time.perf_counter() - t0

        assert resp.success is False
        assert "currently unavailable" in resp.message.lower() or "no results" in resp.message.lower()
        assert player.is_playing() is False
        assert resp.state != MediaState.PLAYING
        print(f"  PASS: MediaAgent returned clean failure message in {agent_latency:.3f}s: '{resp.message}'")

    finally:
        player.release()

    # -------------------------------------------------------------------------
    # FILESYSTEM AUDIT
    # -------------------------------------------------------------------------
    print("\n[AUDIT] Verifying zero disk downloads...")
    root_files_after = len([f for f in os.listdir(PROJECT_ROOT) if os.path.isfile(os.path.join(PROJECT_ROOT, f))])
    scratch_files_after = len([f for f in os.listdir(scratch_dir) if os.path.isfile(os.path.join(scratch_dir, f))])

    assert root_files_after == root_files_before, f"Root file count changed: {root_files_before} -> {root_files_after}"
    assert scratch_files_after == scratch_files_before, f"Scratch file count changed: {scratch_files_before} -> {scratch_files_after}"
    print(f"  PASS: Filesystem count identical ({root_files_before} root, {scratch_files_before} scratch). Zero downloads.")

    print("\n" + "=" * 70)
    print("REAL NETWORK RESILIENCE METRICS:")
    print(f"  Search Failure Latency:    {search_latency:.3f}s")
    print(f"  Resolver Failure Latency:  {resolve_latency:.3f}s")
    print("ALL REAL NETWORK RESILIENCE TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    test_real_network_resilience()
