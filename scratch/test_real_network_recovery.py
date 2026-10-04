"""ARIS Phase 8.13 — Real Online Recovery Test Suite.

Verifies:
1. Normal online YouTube search ("Starboy")
2. Stream resolution of candidate
3. Live LibVLC playback for controlled duration (0.8s)
4. Clean stop
5. Controlled failure using an invalid/nonexistent stream
6. Clean failure verification without false PLAYING state
7. New valid online search ("Bohemian Rhapsody" or "Starboy")
8. Stream resolution of new candidate
9. Live LibVLC playback again (0.8s)
10. Clean stop
11. Final state is STOPPED
12. Filesystem audit: zero files downloaded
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


def test_real_network_recovery():
    print("=" * 70)
    print("PHASE 8.13 REAL ONLINE MEDIA RECOVERY TEST")
    print("=" * 70)

    # Initial file counts for audit
    root_files_before = len([f for f in os.listdir(PROJECT_ROOT) if os.path.isfile(os.path.join(PROJECT_ROOT, f))])
    scratch_dir = os.path.join(PROJECT_ROOT, "scratch")
    scratch_files_before = len([f for f in os.listdir(scratch_dir) if os.path.isfile(os.path.join(scratch_dir, f))])

    search = YouTubeMediaSearch(timeout=10.0)
    resolver = YouTubeMediaResolver(timeout=10.0)
    player = SystemMediaPlayer()

    if not player.is_available():
        print("  [SKIP] SystemMediaPlayer LibVLC backend unavailable.")
        return

    agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)

    try:
        # ---------------------------------------------------------------------
        # PHASE 1: INITIAL SUCCESSFUL ONLINE PLAYBACK
        # ---------------------------------------------------------------------
        print("\n[PHASE 1] Initial Online Playback: 'Starboy'...")
        t0 = time.perf_counter()
        resp1 = agent.play_query("Starboy")
        p1_latency = time.perf_counter() - t0

        assert resp1.success is True, f"Phase 1 failed: {resp1.message}"
        assert resp1.state == MediaState.PLAYING
        assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
        print(f"  PASS: Phase 1 started in {p1_latency:.3f}s. Playing: '{resp1.track.title}'")

        # Play for 0.8s
        time.sleep(0.8)

        # Stop
        stop_ok = agent.stop()
        assert stop_ok is True
        for _ in range(10):
            if player.get_state() == MediaState.STOPPED:
                break
            time.sleep(0.1)
        assert player.get_state() == MediaState.STOPPED
        print("  PASS: Phase 1 stopped cleanly.")

        # ---------------------------------------------------------------------
        # PHASE 2: CONTROLLED NETWORK / RESOLUTION FAILURE
        # ---------------------------------------------------------------------
        print("\n[PHASE 2] Controlled Failure: Nonexistent video query...")
        invalid_candidate = MediaResult(
            title="Nonexistent Track",
            artist_or_channel="None",
            source_url="https://www.youtube.com/watch?v=INVALID_FAKE_ID_12345",
            source_type="youtube",
        )

        t0 = time.perf_counter()
        # Direct resolution failure
        fail_res = resolver.resolve(invalid_candidate)
        fail_latency = time.perf_counter() - t0

        assert fail_res is None, "Expected resolver to return None for invalid ID"
        assert player.is_playing() is False
        assert player.get_state() == MediaState.STOPPED
        print(f"  PASS: Phase 2 resolution failure caught in {fail_latency:.3f}s. Player remains STOPPED.")

        # ---------------------------------------------------------------------
        # PHASE 3: RECOVERY AND SECOND SUCCESSFUL ONLINE PLAYBACK
        # ---------------------------------------------------------------------
        print("\n[PHASE 3] Recovery Online Playback: 'Bohemian Rhapsody'...")
        t0 = time.perf_counter()
        resp3 = agent.play_query("Bohemian Rhapsody")
        p3_latency = time.perf_counter() - t0

        assert resp3.success is True, f"Phase 3 recovery failed: {resp3.message}"
        assert resp3.state == MediaState.PLAYING
        assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
        print(f"  PASS: Phase 3 recovery succeeded in {p3_latency:.3f}s. Playing: '{resp3.track.title}'")

        # Play for 0.8s
        time.sleep(0.8)

        # Clean Stop
        agent.stop()
        for _ in range(10):
            if player.get_state() == MediaState.STOPPED:
                break
            time.sleep(0.1)
        assert player.get_state() == MediaState.STOPPED
        print("  PASS: Phase 3 stopped cleanly. Final state: MediaState.STOPPED.")

    finally:
        player.release()

    # -------------------------------------------------------------------------
    # FILESYSTEM AUDIT
    # -------------------------------------------------------------------------
    print("\n[AUDIT] Verifying zero disk downloads...")
    root_files_after = len([f for f in os.listdir(PROJECT_ROOT) if os.path.isfile(os.path.join(PROJECT_ROOT, f))])
    scratch_files_after = len([f for f in os.listdir(scratch_dir) if os.path.isfile(os.path.join(scratch_dir, f))])

    assert root_files_after == root_files_before, f"Root count changed: {root_files_before} -> {root_files_after}"
    assert scratch_files_after == scratch_files_before, f"Scratch count changed: {scratch_files_before} -> {scratch_files_after}"
    print(f"  PASS: Filesystem count identical ({root_files_before} root, {scratch_files_before} scratch). Zero downloads.")

    print("\n" + "=" * 70)
    print("RECOVERY CYCLE METRICS:")
    print(f"  Initial Play Latency:   {p1_latency:.3f}s")
    print(f"  Failure Handle Latency: {fail_latency:.3f}s")
    print(f"  Recovery Play Latency:  {p3_latency:.3f}s")
    print("ALL REAL RECOVERY TESTS PASSED (SUCCESS -> FAILURE -> RECOVERY -> SUCCESS)!")
    print("=" * 70)


if __name__ == "__main__":
    test_real_network_recovery()
