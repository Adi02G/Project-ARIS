"""ARIS Phase 8.1 — Media Player Abstraction & Mock Player Test Suite.

Validates:
1. Interface is abstract (cannot be instantiated directly).
2. MockMediaPlayer implements MediaPlayerInterface.
3. Initial state is MediaState.IDLE.
4. play() initiates playback and updates state to PLAYING.
5. pause() transitions state to PAUSED.
6. resume() transitions state back to PLAYING.
7. stop() halts playback and transitions state to STOPPED.
8. is_playing() reflects accurate boolean status.
9. get_state() returns valid MediaState enum.
10. Invalid transitions are cleanly rejected without exceptions.
11. Repeated stop/pause/resume calls are safely handled.
12. No audio hardware or PortAudio streams are accessed.
13. Thread safety under concurrent access.
"""

import os
import sys
import threading
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_player import MediaPlayerInterface, MockMediaPlayer, MediaState


def test_media_player_suite():
    print("=" * 80)
    print("ARIS PHASE 8.1: MEDIA PLAYER INTERFACE & MOCK PLAYER TEST SUITE")
    print("=" * 80)

    # -------------------------------------------------------------------------
    # TEST 1: Interface is Abstract
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Verifying MediaPlayerInterface cannot be instantiated directly...")
    try:
        MediaPlayerInterface()
        assert False, "MediaPlayerInterface should not be directly instantiable!"
    except TypeError as te:
        print(f"  PASS: TypeError raised as expected: {te}")

    # Incomplete subclass test
    class IncompletePlayer(MediaPlayerInterface):
        def play(self, source: str) -> bool:
            return True

    try:
        IncompletePlayer()
        assert False, "Incomplete subclass should not be instantiable!"
    except TypeError as te:
        print(f"  PASS: Incomplete subclass blocked: {te}")

    # -------------------------------------------------------------------------
    # TEST 2: MockMediaPlayer Implements Interface
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Verifying MockMediaPlayer implements MediaPlayerInterface...")
    player = MockMediaPlayer()
    assert isinstance(player, MediaPlayerInterface), "MockMediaPlayer must be instance of MediaPlayerInterface"
    assert issubclass(MockMediaPlayer, MediaPlayerInterface), "MockMediaPlayer must be subclass of MediaPlayerInterface"
    print("  PASS: MockMediaPlayer properly implements MediaPlayerInterface contract.")

    # -------------------------------------------------------------------------
    # TEST 3: Initial State
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Verifying initial state...")
    assert player.get_state() == MediaState.IDLE, f"Initial state must be IDLE, got {player.get_state()}"
    assert player.is_playing() is False, "is_playing() must be False initially"
    assert player.get_current_source() is None, "current source must be None initially"
    print("  PASS: Initial state is IDLE with no active source.")

    # -------------------------------------------------------------------------
    # TEST 4: play()
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Verifying play()...")
    res = player.play("https://example.com/audio/track1.mp3")
    assert res is True, "play() should return True for valid source"
    assert player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {player.get_state()}"
    assert player.is_playing() is True, "is_playing() must return True"
    assert player.get_current_source() == "https://example.com/audio/track1.mp3"
    print(f"  PASS: play() transitioned to {player.get_state()} with active source '{player.get_current_source()}'.")

    # -------------------------------------------------------------------------
    # TEST 5: pause()
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Verifying pause()...")
    res = player.pause()
    assert res is True, "pause() should return True from PLAYING state"
    assert player.get_state() == MediaState.PAUSED, f"Expected PAUSED, got {player.get_state()}"
    assert player.is_playing() is False, "is_playing() must return False while paused"
    assert player.get_current_source() == "https://example.com/audio/track1.mp3"
    print(f"  PASS: pause() transitioned to {player.get_state()} while retaining track.")

    # -------------------------------------------------------------------------
    # TEST 6: resume()
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Verifying resume()...")
    res = player.resume()
    assert res is True, "resume() should return True from PAUSED state"
    assert player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {player.get_state()}"
    assert player.is_playing() is True, "is_playing() must return True"
    print(f"  PASS: resume() transitioned back to {player.get_state()}.")

    # -------------------------------------------------------------------------
    # TEST 7: stop()
    # -------------------------------------------------------------------------
    print("\n[TEST 7] Verifying stop()...")
    res = player.stop()
    assert res is True, "stop() should return True"
    assert player.get_state() == MediaState.STOPPED, f"Expected STOPPED, got {player.get_state()}"
    assert player.is_playing() is False, "is_playing() must return False after stop"
    assert player.get_current_source() is None, "current source must be cleared after stop"
    print(f"  PASS: stop() transitioned to {player.get_state()} and cleared source.")

    # -------------------------------------------------------------------------
    # TEST 8 & 9: is_playing() and get_state() Cycle
    # -------------------------------------------------------------------------
    print("\n[TEST 8 & 9] Verifying complete lifecycle cycle and states...")
    player.reset()
    assert player.get_state() == MediaState.IDLE and not player.is_playing()

    player.play("track2.ogg")
    assert player.get_state() == MediaState.PLAYING and player.is_playing()

    player.pause()
    assert player.get_state() == MediaState.PAUSED and not player.is_playing()

    player.stop()
    assert player.get_state() == MediaState.STOPPED and not player.is_playing()
    print("  PASS: Complete lifecycle (IDLE -> PLAYING -> PAUSED -> STOPPED) verified.")

    # -------------------------------------------------------------------------
    # TEST 10: Invalid State Transitions
    # -------------------------------------------------------------------------
    print("\n[TEST 10] Verifying invalid state transitions are safely rejected...")
    player.reset()

    # 1. pause from IDLE
    assert player.pause() is False, "pause() from IDLE must return False"
    assert player.get_state() == MediaState.IDLE

    # 2. resume from IDLE
    assert player.resume() is False, "resume() from IDLE must return False"
    assert player.get_state() == MediaState.IDLE

    # 3. resume from PLAYING
    player.play("track3.mp3")
    assert player.resume() is False, "resume() from PLAYING must return False"
    assert player.get_state() == MediaState.PLAYING

    # 4. pause from PAUSED
    player.pause()
    assert player.pause() is False, "pause() from PAUSED must return False"
    assert player.get_state() == MediaState.PAUSED

    # 5. resume from STOPPED
    player.stop()
    assert player.resume() is False, "resume() from STOPPED must return False"
    assert player.get_state() == MediaState.STOPPED

    # 6. invalid source (empty / whitespace / None)
    assert player.play("") is False, "play('') must return False"
    assert player.get_state() == MediaState.ERROR
    assert player.play("   ") is False, "play('   ') must return False"
    assert player.play(None) is False, "play(None) must return False"
    print("  PASS: All invalid state transitions handled cleanly without crashing.")

    # -------------------------------------------------------------------------
    # TEST 11: Repeated stop/pause/resume Behavior
    # -------------------------------------------------------------------------
    print("\n[TEST 11] Verifying repeated stop/pause/resume idempotency...")
    player.reset()

    # stop() on IDLE is idempotent
    assert player.stop() is True
    assert player.get_state() == MediaState.IDLE

    # stop() on STOPPED is idempotent
    player.play("test_track.mp3")
    player.stop()
    assert player.stop() is True
    assert player.get_state() == MediaState.STOPPED

    # multiple stops in a row
    for _ in range(5):
        assert player.stop() is True
    assert player.get_state() == MediaState.STOPPED
    print("  PASS: Repeated operations maintain state stability and idempotency.")

    # -------------------------------------------------------------------------
    # TEST 12: No Audio Hardware Accessed
    # -------------------------------------------------------------------------
    print("\n[TEST 12] Verifying zero audio hardware access...")
    import sys
    # Check that tools.media_player has zero sounddevice/hardware imports
    import ast
    import tools.media_player as mp_mod
    with open(mp_mod.__file__, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())

    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                imported.add(n.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])

    forbidden = {"sounddevice", "pyaudio", "vlc", "mpv", "pygame", "cv2"}
    intersect = imported.intersection(forbidden)
    assert not intersect, f"tools/media_player.py must not import {intersect}!"
    print(f"  Imported modules: {sorted(list(imported))}")
    print("  PASS: tools/media_player.py is completely isolated from audio hardware libraries.")

    # -------------------------------------------------------------------------
    # TEST 13: Thread Safety
    # -------------------------------------------------------------------------
    print("\n[TEST 13] Verifying thread safety under concurrent access...")
    concur_player = MockMediaPlayer()
    errors = []

    def worker_play_pause(worker_id):
        try:
            for j in range(50):
                concur_player.play(f"stream_{worker_id}_{j}.mp3")
                st = concur_player.get_state()
                assert st in (MediaState.PLAYING, MediaState.PAUSED, MediaState.STOPPED)
                concur_player.pause()
                concur_player.resume()
                concur_player.stop()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker_play_pause, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"Thread errors encountered: {errors}"
    assert concur_player.get_state() in (MediaState.PLAYING, MediaState.PAUSED, MediaState.STOPPED, MediaState.IDLE)
    print(f"  PASS: 5 concurrent threads executed 250 state transitions with zero errors.")

    print("\n" + "=" * 80)
    print("ALL 13 MEDIA PLAYER INTERFACE & MOCK PLAYER TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    test_media_player_suite()
