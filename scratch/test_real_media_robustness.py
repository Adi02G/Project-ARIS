"""ARIS Phase 8.7 — Real LibVLC Robustness Test Suite.

Validates:
1. Real LibVLC playback of local audio fixture (scratch/test_long_song.wav).
2. Stop active playback.
3. Re-play (play again) after stop.
4. Pause active playback.
5. Resume paused playback.
6. Stop resumed playback.
7. Repeated rapid play/stop cycles.
8. Complete play -> pause -> resume -> stop sequence.
9. Explicit release() of LibVLC resources.
10. Controlled use attempts after release() (must fail safely without process crash).
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_player import MediaState, SystemMediaPlayer

AUDIO_FIXTURE = os.path.abspath(os.path.join(PROJECT_ROOT, "scratch", "test_long_song.wav"))


def test_real_media_robustness_suite():
    print("=" * 80)
    print("ARIS PHASE 8.7: REAL LIBVLC ROBUSTNESS TEST SUITE")
    print("=" * 80)

    assert os.path.exists(AUDIO_FIXTURE), f"Audio fixture missing: {AUDIO_FIXTURE}"
    print(f"Using audio fixture: {AUDIO_FIXTURE} ({os.path.getsize(AUDIO_FIXTURE)} bytes)")

    player = SystemMediaPlayer()
    if not player.is_available():
        print("[WARNING] LibVLC is not available on this environment. Skipping real LibVLC test.")
        return

    print("LibVLC is available and initialized.")

    try:
        # ---------------------------------------------------------------------
        # TEST 1: Play
        # ---------------------------------------------------------------------
        print("\n[TEST 1] Testing real LibVLC play()...")
        ok = player.play(AUDIO_FIXTURE)
        assert ok is True, "play() failed on valid local WAV file"
        time.sleep(0.3)
        assert player.is_playing() is True, "player should be playing"
        assert player.get_state() == MediaState.PLAYING
        print("  PASS: LibVLC successfully initiated playback (PLAYING).")

        # ---------------------------------------------------------------------
        # TEST 2: Stop
        # ---------------------------------------------------------------------
        print("\n[TEST 2] Testing real LibVLC stop()...")
        ok = player.stop()
        assert ok is True
        time.sleep(0.1)
        assert player.is_playing() is False
        assert player.get_state() == MediaState.STOPPED
        assert player.get_current_source() is None
        print("  PASS: LibVLC successfully stopped (STOPPED).")

        # ---------------------------------------------------------------------
        # TEST 3: Play Again (Replay)
        # ---------------------------------------------------------------------
        print("\n[TEST 3] Testing play again after stop...")
        ok = player.play(AUDIO_FIXTURE)
        assert ok is True
        time.sleep(0.3)
        assert player.is_playing() is True
        assert player.get_state() == MediaState.PLAYING
        print("  PASS: LibVLC successfully replayed after stop (PLAYING).")

        # ---------------------------------------------------------------------
        # TEST 4: Pause
        # ---------------------------------------------------------------------
        print("\n[TEST 4] Testing real LibVLC pause()...")
        ok = player.pause()
        assert ok is True
        time.sleep(0.2)
        assert player.is_playing() is False
        assert player.get_state() == MediaState.PAUSED
        print("  PASS: LibVLC successfully paused (PAUSED).")

        # ---------------------------------------------------------------------
        # TEST 5: Resume
        # ---------------------------------------------------------------------
        print("\n[TEST 5] Testing real LibVLC resume()...")
        ok = player.resume()
        assert ok is True
        time.sleep(0.2)
        assert player.is_playing() is True
        assert player.get_state() == MediaState.PLAYING
        print("  PASS: LibVLC successfully resumed (PLAYING).")

        # ---------------------------------------------------------------------
        # TEST 6: Stop Resumed Playback
        # ---------------------------------------------------------------------
        print("\n[TEST 6] Testing stop after resume...")
        ok = player.stop()
        assert ok is True
        time.sleep(0.1)
        assert player.is_playing() is False
        assert player.get_state() == MediaState.STOPPED
        print("  PASS: LibVLC successfully stopped resumed playback (STOPPED).")

        # ---------------------------------------------------------------------
        # TEST 7: Repeated Play/Stop Cycles
        # ---------------------------------------------------------------------
        print("\n[TEST 7] Testing repeated rapid play/stop cycles...")
        for cycle in range(1, 4):
            ok_play = player.play(AUDIO_FIXTURE)
            assert ok_play is True, f"Cycle {cycle} play failed"
            time.sleep(0.15)
            assert player.get_state() == MediaState.PLAYING
            ok_stop = player.stop()
            assert ok_stop is True, f"Cycle {cycle} stop failed"
            time.sleep(0.1)
            assert player.get_state() == MediaState.STOPPED
        print("  PASS: 3 consecutive rapid play/stop cycles completed cleanly.")

        # ---------------------------------------------------------------------
        # TEST 8: Full Play -> Pause -> Resume -> Stop Sequence
        # ---------------------------------------------------------------------
        print("\n[TEST 8] Testing full play -> pause -> resume -> stop sequence...")
        assert player.play(AUDIO_FIXTURE) is True
        time.sleep(0.2)
        assert player.get_state() == MediaState.PLAYING
        assert player.pause() is True
        time.sleep(0.15)
        assert player.get_state() == MediaState.PAUSED
        assert player.resume() is True
        time.sleep(0.15)
        assert player.get_state() == MediaState.PLAYING
        assert player.stop() is True
        time.sleep(0.1)
        assert player.get_state() == MediaState.STOPPED
        print("  PASS: Full lifecycle sequence executed with exact state transitions.")

        # ---------------------------------------------------------------------
        # TEST 9: Release
        # ---------------------------------------------------------------------
        print("\n[TEST 9] Testing explicit release()...")
        player.release()
        assert player.is_available() is False
        assert player.get_state() == MediaState.STOPPED
        assert player.get_current_source() is None
        print("  PASS: player.release() successfully freed underlying native handles.")

        # ---------------------------------------------------------------------
        # TEST 10: Attempt Controlled Use After Release
        # ---------------------------------------------------------------------
        print("\n[TEST 10] Testing operations after release (safe rejection)...")
        # play() after release
        ok_play_post = player.play(AUDIO_FIXTURE)
        assert ok_play_post is False, "play() after release should fail safely"
        assert player.get_state() in (MediaState.ERROR, MediaState.STOPPED)

        # pause() after release
        assert player.pause() is False, "pause() after release should fail safely"

        # resume() after release
        assert player.resume() is False, "resume() after release should fail safely"

        # stop() after release
        assert player.stop() is True, "stop() after release should remain safe and idempotent"

        # is_playing() after release
        assert player.is_playing() is False

        # Repeated release()
        player.release()
        player.release()
        print("  PASS: All operations after release safely rejected without process crash.")

    finally:
        player.release()

    print("\n" + "=" * 80)
    print("ALL 10 REAL LIBVLC ROBUSTNESS TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    test_real_media_robustness_suite()
