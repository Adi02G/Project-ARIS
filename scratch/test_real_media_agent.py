"""ARIS Phase 8.4 — Real MediaAgent Integration Test Suite.

Validates end-to-end integration of MediaAgent with real SystemMediaPlayer (LibVLC)
using a local audio fixture without network or YouTube dependencies.

Steps:
1. MediaAgent receives search query.
2. MediaSearch returns valid MediaResult with local fixture path.
3. MediaAgent delegates source to SystemMediaPlayer.
4. Real LibVLC begins audio playback.
5. State transitions to MediaState.PLAYING.
6. pause() transitions state to MediaState.PAUSED.
7. resume() transitions state back to MediaState.PLAYING.
8. stop() halts playback and transitions to MediaState.STOPPED.
9. Native LibVLC resources are cleanly released.
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent, MediaAgentResponse
from tools.media_player import SystemMediaPlayer, MediaState
from tools.media_search import MockMediaSearch, MediaResult


def run_real_integration_test():
    print("=" * 80)
    print("ARIS PHASE 8.4: REAL MEDIA AGENT + SYSTEM MEDIA PLAYER INTEGRATION")
    print("=" * 80)

    # 1. Setup local audio fixture
    fixture_path = os.path.join(PROJECT_ROOT, "sounds", "greeting_sounds", "online.wav")
    assert os.path.isfile(fixture_path), f"Audio fixture missing at: {fixture_path}"

    local_catalog = [
        MediaResult(
            title="Online Greeting",
            artist_or_channel="ARIS Sound System",
            source_url=fixture_path,
            source_type="local_file",
            duration=1.5,
            metadata={"category": "system_greeting"},
        ),
    ]

    # 2. Instantiate dependencies
    print("\n[STEP 1] Initializing MockMediaSearch with local audio catalog and SystemMediaPlayer...")
    mock_search = MockMediaSearch(catalog=local_catalog)
    system_player = SystemMediaPlayer()
    assert system_player.is_available() is True, "LibVLC SystemMediaPlayer backend must be available"

    agent = MediaAgent(media_search=mock_search, media_player=system_player)
    assert agent.get_state() == MediaState.IDLE
    print("  PASS: MediaAgent instantiated with real SystemMediaPlayer.")

    # 3. Play query
    print("\n[STEP 2, 3, 4 & 5] Executing play_query('Online Greeting') via MediaAgent...")
    resp = agent.play_query("Online Greeting")

    assert isinstance(resp, MediaAgentResponse)
    assert resp.success is True, f"play_query failed: {resp.message}"
    assert "Online Greeting" in resp.message
    print(f"  MediaAgent response: '{resp.message}'")

    # Allow brief window for native audio buffer initialization
    time.sleep(0.3)
    assert agent.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {agent.get_state()}"
    assert agent.is_playing() is True, "is_playing() must return True"
    assert agent.get_current_source() == fixture_path
    assert agent.get_current_track() is not None
    assert agent.get_current_track().title == "Online Greeting"
    print("  PASS: Real LibVLC playback successfully active in PLAYING state.")

    # 4. Pause
    print("\n[STEP 6] Testing pause()...")
    pause_ok = agent.pause()
    assert pause_ok is True, "pause() should return True"
    time.sleep(0.1)
    assert agent.get_state() == MediaState.PAUSED, f"Expected PAUSED, got {agent.get_state()}"
    assert agent.is_playing() is False
    print("  PASS: Real playback successfully paused in PAUSED state.")

    # 5. Resume
    print("\n[STEP 7] Testing resume()...")
    resume_ok = agent.resume()
    assert resume_ok is True, "resume() should return True"
    time.sleep(0.1)
    assert agent.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {agent.get_state()}"
    assert agent.is_playing() is True
    print("  PASS: Real playback resumed successfully in PLAYING state.")

    # 6. Stop
    print("\n[STEP 8] Testing stop()...")
    stop_ok = agent.stop()
    assert stop_ok is True, "stop() should return True"
    time.sleep(0.1)
    assert agent.get_state() == MediaState.STOPPED, f"Expected STOPPED, got {agent.get_state()}"
    assert agent.is_playing() is False
    assert agent.get_current_source() is None
    assert agent.get_current_track() is None
    print("  PASS: Real playback stopped and track references cleared.")

    # 7. Release
    print("\n[STEP 9] Releasing SystemMediaPlayer resources...")
    system_player.release()
    assert system_player.is_available() is False
    print("  PASS: Underlying LibVLC player and instance handles cleanly released.")

    print("\n" + "=" * 80)
    print("REAL MEDIA AGENT INTEGRATION TEST PASSED SUCCESSFULLY!")
    print("=" * 80)


if __name__ == "__main__":
    run_real_integration_test()
