"""ARIS Phase 8.7 — Media Concurrency & Rapid State Transition Test Suite.

Validates:
1. Rapid sequential state transitions:
   - PLAY -> STOP -> PLAY
   - PLAY -> PAUSE -> RESUME -> STOP
   - PLAY -> PAUSE -> STOP -> PLAY
   - PLAY -> PLAY -> PLAY (rapid track changes)
   - STOP -> STOP -> STOP
   - PAUSE -> PAUSE
   - RESUME -> RESUME
2. Multi-threaded concurrency stress test:
   - 10 concurrent worker threads
   - Deterministic cyclical control sequence: PLAY -> PAUSE -> RESUME -> STOP
   - Over 1,000 total operations executed concurrently
   - Strict deadlock detection with thread timeouts
   - State and source consistency validation
   - MediaAgent responsiveness verification post-concurrency
"""

import os
import sys
import threading
import time
from typing import List

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent
from tools.media_player import MediaState, MockMediaPlayer
from tools.media_search import MockMediaSearch


def test_rapid_state_transitions():
    print("\n--- PART 1: RAPID SEQUENTIAL STATE TRANSITIONS ---")
    mock_search = MockMediaSearch()
    mock_player = MockMediaPlayer()
    agent = MediaAgent(media_search=mock_search, media_player=mock_player)

    # Sequence 1: PLAY -> STOP -> PLAY
    print("\n[TRANSITION 1] PLAY -> STOP -> PLAY...")
    r1 = agent.play_query("Starboy")
    assert r1.success is True and agent.get_state() == MediaState.PLAYING
    r2 = agent.stop()
    assert r2 is True and agent.get_state() == MediaState.STOPPED
    r3 = agent.play_query("Blinding Lights")
    assert r3.success is True and agent.get_state() == MediaState.PLAYING
    assert agent.get_current_track().title == "Blinding Lights"
    print("  PASS: Clean recovery to new track after stop.")

    # Sequence 2: PLAY -> PAUSE -> RESUME -> STOP
    print("\n[TRANSITION 2] PLAY -> PAUSE -> RESUME -> STOP...")
    agent.play_query("Starboy")
    assert agent.get_state() == MediaState.PLAYING
    assert agent.pause() is True and agent.get_state() == MediaState.PAUSED
    assert agent.resume() is True and agent.get_state() == MediaState.PLAYING
    assert agent.stop() is True and agent.get_state() == MediaState.STOPPED
    assert agent.get_current_track() is None
    print("  PASS: Full standard lifecycle completed without issue.")

    # Sequence 3: PLAY -> PAUSE -> STOP -> PLAY
    print("\n[TRANSITION 3] PLAY -> PAUSE -> STOP -> PLAY...")
    agent.play_query("Bohemian Rhapsody")
    assert agent.get_state() == MediaState.PLAYING
    assert agent.pause() is True and agent.get_state() == MediaState.PAUSED
    assert agent.stop() is True and agent.get_state() == MediaState.STOPPED
    assert agent.play_query("Radio Ga Ga").success is True
    assert agent.get_state() == MediaState.PLAYING
    assert agent.get_current_track().title == "Radio Ga Ga"
    print("  PASS: Stop from PAUSED successfully resets player and allows new playback.")

    # Sequence 4: PLAY -> PLAY -> PLAY (rapid track switches)
    print("\n[TRANSITION 4] PLAY -> PLAY -> PLAY (Rapid Track Switching)...")
    for track in ["Starboy", "Blinding Lights", "Bohemian Rhapsody", "Radio Ga Ga"]:
        res = agent.play_query(track)
        assert res.success is True
        assert agent.get_state() == MediaState.PLAYING
        assert agent.get_current_track().title == track
    print("  PASS: Rapid consecutive plays safely replace active track.")

    # Sequence 5: STOP -> STOP -> STOP
    print("\n[TRANSITION 5] STOP -> STOP -> STOP (Repeated Stops)...")
    assert agent.stop() is True and agent.get_state() == MediaState.STOPPED
    assert agent.stop() is True and agent.get_state() == MediaState.STOPPED
    assert agent.stop() is True and agent.get_state() == MediaState.STOPPED
    assert agent.get_current_track() is None
    print("  PASS: Repeated stops remain safely idempotent.")

    # Sequence 6: PAUSE -> PAUSE
    print("\n[TRANSITION 6] PAUSE -> PAUSE (Repeated Pause)...")
    agent.play_query("Starboy")
    assert agent.pause() is True and agent.get_state() == MediaState.PAUSED
    assert agent.pause() is False and agent.get_state() == MediaState.PAUSED
    assert agent.pause() is False and agent.get_state() == MediaState.PAUSED
    print("  PASS: Repeated pauses cleanly rejected without modifying state.")

    # Sequence 7: RESUME -> RESUME
    print("\n[TRANSITION 7] RESUME -> RESUME (Repeated Resume)...")
    assert agent.resume() is True and agent.get_state() == MediaState.PLAYING
    assert agent.resume() is False and agent.get_state() == MediaState.PLAYING
    assert agent.resume() is False and agent.get_state() == MediaState.PLAYING
    agent.stop()
    print("  PASS: Repeated resumes cleanly rejected without modifying state.")


def test_concurrent_media_stress():
    print("\n--- PART 2: MULTI-THREADED CONCURRENCY STRESS ---")
    NUM_THREADS = 10
    ITERATIONS_PER_THREAD = 30  # 4 ops per cycle * 30 = 120 control ops per thread -> 1200 total operations!
    TRACKS = ["Starboy", "Blinding Lights", "Bohemian Rhapsody", "Radio Ga Ga"]

    mock_search = MockMediaSearch()
    mock_player = MockMediaPlayer()
    agent = MediaAgent(media_search=mock_search, media_player=mock_player)

    exceptions: List[Exception] = []
    thread_op_counts = [0] * NUM_THREADS
    barrier = threading.Barrier(NUM_THREADS)

    def worker(thread_idx: int):
        barrier.wait()  # Synchronize startup of all threads
        track_query = TRACKS[thread_idx % len(TRACKS)]
        try:
            for it in range(ITERATIONS_PER_THREAD):
                # 1. PLAY
                res_play = agent.play_query(track_query)
                thread_op_counts[thread_idx] += 1
                assert isinstance(res_play.state, MediaState)

                # 2. PAUSE
                agent.pause()
                thread_op_counts[thread_idx] += 1
                curr_st = agent.get_state()
                assert isinstance(curr_st, MediaState)

                # 3. RESUME
                agent.resume()
                thread_op_counts[thread_idx] += 1
                curr_st = agent.get_state()
                assert isinstance(curr_st, MediaState)

                # 4. STOP
                agent.stop()
                thread_op_counts[thread_idx] += 1
                curr_st = agent.get_state()
                assert isinstance(curr_st, MediaState)

                # 5. Track check
                track = agent.get_current_track()
                if track is not None:
                    assert track.title in TRACKS
        except Exception as e:
            exceptions.append(e)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(NUM_THREADS)]

    print(f"Starting {NUM_THREADS} threads with barrier synchronization...")
    start_time = time.time()
    for t in threads:
        t.start()

    # Join threads with generous timeout for deadlock detection
    for i, t in enumerate(threads):
        t.join(timeout=15.0)
        assert not t.is_alive(), f"DEADLOCK DETECTED: Thread {i} did not complete within timeout!"

    elapsed = time.time() - start_time
    total_ops = sum(thread_op_counts)

    print(f"Completed {total_ops} operations across {NUM_THREADS} threads in {elapsed:.3f} seconds.")
    print(f"Exceptions caught: {len(exceptions)}")

    assert len(exceptions) == 0, f"Concurrent exceptions occurred: {exceptions}"
    assert total_ops >= 500, f"Expected >= 500 operations, got {total_ops}"

    # Verify state validity
    final_state = agent.get_state()
    assert isinstance(final_state, MediaState)
    final_source = agent.get_current_source()
    assert final_source is None or isinstance(final_source, str)

    # Verify history integrity
    history = mock_player.history
    assert len(history) > 0
    for action, src in history:
        assert action in ("play", "pause", "resume", "stop")

    # Verify post-stress responsiveness of MediaAgent
    print("Verifying post-stress responsiveness of MediaAgent...")
    resp_post = agent.play_query("Starboy")
    assert resp_post.success is True
    assert agent.is_playing() is True
    assert agent.get_current_track().title == "Starboy"
    assert agent.stop() is True
    assert agent.get_state() == MediaState.STOPPED
    assert agent.get_current_track() is None
    print("  PASS: MediaAgent remains 100% responsive and uncorrupted after concurrent stress.")


def main():
    print("=" * 80)
    print("ARIS PHASE 8.7: MEDIA CONCURRENCY & RAPID STATE TRANSITION SUITE")
    print("=" * 80)
    test_rapid_state_transitions()
    test_concurrent_media_stress()
    print("\n" + "=" * 80)
    print("ALL RAPID STATE TRANSITIONS AND CONCURRENCY TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    main()
