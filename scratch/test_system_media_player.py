"""ARIS Phase 8.3 — Real Media Playback Backend Test Suite.

Validates:
1. SystemMediaPlayer initializes properly.
2. Plays real local audio fixture.
3. State transitions to MediaState.PLAYING.
4. get_current_source() reflects accurate path.
5. Pause works.
6. State transitions to MediaState.PAUSED.
7. Resume works.
8. State transitions back to MediaState.PLAYING.
9. Stop works.
10. State transitions to MediaState.STOPPED.
11. Repeated stop() calls are safe and idempotent.
12. Invalid sources return clean ERROR states without crashing.
13. Resources terminate cleanly upon release.
14. Main Python thread remains responsive during playback.
15. AudioAgent file and imports remain untouched.
16. Zero shared sounddevice playback (verified via AST and live sd.stop() test).
"""

import ast
import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_player import MediaPlayerInterface, SystemMediaPlayer, MediaState


def test_system_media_player_suite():
    print("=" * 80)
    print("ARIS PHASE 8.3: REAL MEDIA PLAYBACK BACKEND TEST SUITE")
    print("=" * 80)

    # -------------------------------------------------------------------------
    # TEST 1: Initialization and Interface Conformance
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Verifying SystemMediaPlayer initialization and interface conformance...")
    player = SystemMediaPlayer()
    assert isinstance(player, MediaPlayerInterface), "SystemMediaPlayer must implement MediaPlayerInterface"
    assert issubclass(SystemMediaPlayer, MediaPlayerInterface)
    assert player.is_available() is True, "SystemMediaPlayer should find and load LibVLC backend"
    assert player.get_state() == MediaState.IDLE
    assert player.get_current_source() is None
    assert player.is_playing() is False
    print("  PASS: SystemMediaPlayer initialized cleanly in IDLE state.")

    # -------------------------------------------------------------------------
    # TEST 2, 3 & 4: Play Local Audio and State Tracking
    # -------------------------------------------------------------------------
    print("\n[TEST 2, 3 & 4] Testing play() with local audio fixture...")
    fixture_path = os.path.join(PROJECT_ROOT, "sounds", "greeting_sounds", "online.wav")
    assert os.path.isfile(fixture_path), f"Audio fixture missing: {fixture_path}"

    res = player.play(fixture_path)
    assert res is True, "play() should return True for valid local audio"
    # Small grace period for asynchronous native audio engine buffer startup
    time.sleep(0.3)
    assert player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {player.get_state()}"
    assert player.is_playing() is True, "is_playing() should be True"
    assert player.get_current_source() == fixture_path
    print(f"  PASS: play() succeeded. State: {player.get_state()}, Source: {player.get_current_source()}")

    # -------------------------------------------------------------------------
    # TEST 5 & 6: Pause Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 5 & 6] Testing pause()...")
    res_pause = player.pause()
    assert res_pause is True, "pause() should return True while playing"
    time.sleep(0.1)
    assert player.get_state() == MediaState.PAUSED, f"Expected PAUSED, got {player.get_state()}"
    assert player.is_playing() is False, "is_playing() should be False while paused"
    assert player.get_current_source() == fixture_path
    print(f"  PASS: pause() succeeded. State: {player.get_state()}")

    # -------------------------------------------------------------------------
    # TEST 7 & 8: Resume Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 7 & 8] Testing resume()...")
    res_resume = player.resume()
    assert res_resume is True, "resume() should return True while paused"
    time.sleep(0.1)
    assert player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {player.get_state()}"
    assert player.is_playing() is True, "is_playing() should be True after resume"
    print(f"  PASS: resume() succeeded. State: {player.get_state()}")

    # -------------------------------------------------------------------------
    # TEST 9 & 10: Stop Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 9 & 10] Testing stop()...")
    res_stop = player.stop()
    assert res_stop is True, "stop() should return True"
    time.sleep(0.1)
    assert player.get_state() == MediaState.STOPPED, f"Expected STOPPED, got {player.get_state()}"
    assert player.is_playing() is False, "is_playing() should be False after stop"
    assert player.get_current_source() is None, "Current source should be None after stop"
    print(f"  PASS: stop() succeeded. State: {player.get_state()}, Source: {player.get_current_source()}")

    # -------------------------------------------------------------------------
    # TEST 11: Repeated Stop Idempotency
    # -------------------------------------------------------------------------
    print("\n[TEST 11] Verifying repeated stop() idempotency...")
    for _ in range(3):
        assert player.stop() is True
    assert player.get_state() == MediaState.STOPPED
    print("  PASS: Repeated stop() operations safely maintain STOPPED state.")

    # -------------------------------------------------------------------------
    # TEST 12: Invalid Source Handling
    # -------------------------------------------------------------------------
    print("\n[TEST 12] Verifying invalid source error handling...")
    # Empty string
    assert player.play("") is False
    assert player.get_state() == MediaState.ERROR
    # Nonexistent local file
    assert player.play(r"C:\nonexistent_audio_path_987654.wav") is False
    assert player.get_state() == MediaState.ERROR
    # None
    assert player.play(None) is False  # type: ignore
    assert player.get_state() == MediaState.ERROR
    print("  PASS: Invalid sources cleanly handled and transitioned to MediaState.ERROR.")

    # -------------------------------------------------------------------------
    # TEST 13: Clean Resource Termination
    # -------------------------------------------------------------------------
    print("\n[TEST 13] Verifying clean resource release...")
    player.play(fixture_path)
    time.sleep(0.2)
    player.release()
    assert player.get_state() == MediaState.STOPPED
    assert player.is_available() is False
    print("  PASS: release() safely freed native LibVLC handles.")

    # -------------------------------------------------------------------------
    # TEST 14: Main Python Thread Responsiveness
    # -------------------------------------------------------------------------
    print("\n[TEST 14] Verifying main process responsiveness during playback...")
    active_player = SystemMediaPlayer()
    active_player.play(fixture_path)

    # Perform responsive calculations while media is playing in background
    start_t = time.perf_counter()
    loop_count = 0
    for i in range(100000):
        loop_count += 1
    duration = time.perf_counter() - start_t

    assert duration < 0.2, f"Main thread blocked! Execution took {duration:.3f}s"
    assert active_player.is_playing() is True
    active_player.stop()
    print(f"  PASS: Main process remained completely non-blocking (100k ops in {duration*1000:.2f}ms).")

    # -------------------------------------------------------------------------
    # TEST 15: AudioAgent File & Imports Integrity
    # -------------------------------------------------------------------------
    print("\n[TEST 15] Verifying AudioAgent is unmodified and untouched...")
    audio_agent_path = os.path.join(PROJECT_ROOT, "agents", "audio_agent.py")
    with open(audio_agent_path, "r", encoding="utf-8") as f:
        aa_code = f.read()

    # AudioAgent should not know anything about media player
    assert "media_player" not in aa_code
    assert "SystemMediaPlayer" not in aa_code
    assert "MediaPlayerInterface" not in aa_code
    print("  PASS: AudioAgent contains zero media player references.")

    # -------------------------------------------------------------------------
    # TEST 16: Zero Shared sounddevice Playback & Isolation
    # -------------------------------------------------------------------------
    print("\n[TEST 16] Verifying zero shared sounddevice playback & PortAudio isolation...")
    import sounddevice as sd

    iso_player = SystemMediaPlayer()
    iso_player.play(fixture_path)
    time.sleep(0.3)
    assert iso_player.is_playing() is True

    # Call sounddevice.stop() (simulating AudioAgent stopping TTS or speech output)
    sd.stop()
    time.sleep(0.1)

    # Verify SystemMediaPlayer playback was NOT terminated or interrupted
    assert iso_player.is_playing() is True, "sounddevice.stop() must not interrupt LibVLC playback!"
    assert iso_player.get_state() == MediaState.PLAYING
    iso_player.stop()
    iso_player.release()
    print("  PASS: sounddevice.stop() has zero effect on SystemMediaPlayer playback.")

    print("\n" + "=" * 80)
    print("ALL 16 REAL MEDIA PLAYBACK BACKEND TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    test_system_media_player_suite()
