"""ARIS Phase 8.5 — Real MediaAgent + Orchestrator Integration Test.

Tests the full production execution pipeline:
Orchestrator -> IntentRouter (MEDIA_REQUEST) -> MediaAgent -> SystemMediaPlayer (LibVLC).
Uses a local WAV audio fixture without network or microphone dependencies.

Steps:
1. Orchestrator receives 'play Online Ready'.
2. IntentRouter classifies as MEDIA_REQUEST.
3. MediaAgent resolves track and starts real LibVLC playback.
4. Orchestrator receives 'pause music' -> LibVLC pauses.
5. Orchestrator receives 'resume music' -> LibVLC resumes.
6. Orchestrator receives 'stop music' -> LibVLC stops.
7. SystemMediaPlayer resources released cleanly.
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.state_manager import StateManager, SoundManager
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from agents.media_agent import MediaAgent
from tools.media_player import SystemMediaPlayer, MediaState
from tools.media_search import MockMediaSearch, MediaResult


def run_real_orchestrator_media_test():
    print("=" * 80)
    print("ARIS PHASE 8.5: REAL ORCHESTRATOR -> MEDIA AGENT -> LIBVLC INTEGRATION")
    print("=" * 80)

    fixture_path = os.path.join(PROJECT_ROOT, "sounds", "greeting_sounds", "online.wav")
    assert os.path.isfile(fixture_path), f"Audio fixture missing at: {fixture_path}"

    catalog = [
        MediaResult(
            title="Online Ready",
            artist_or_channel="ARIS Audio Engine",
            source_url=fixture_path,
            source_type="local_file",
            duration=1.5,
        )
    ]

    mock_search = MockMediaSearch(catalog=catalog)
    system_player = SystemMediaPlayer()
    assert system_player.is_available() is True, "LibVLC backend must be available"

    media_agent = MediaAgent(media_search=mock_search, media_player=system_player)

    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)

    spoken_log = []
    def record_tts(text: str):
        spoken_log.append(text)

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS test prompt",
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=record_tts,
    )

    # -------------------------------------------------------------------------
    # STEP 1 & 2: Play Request -> Playback Starts
    # -------------------------------------------------------------------------
    print("\n[STEP 1 & 2] Dispatching: 'play Online Ready' through Orchestrator...")
    spoken_log.clear()
    orchestrator.handle_request("play Online Ready")

    time.sleep(0.3)
    assert media_agent.is_playing() is True, "MediaAgent should be playing"
    assert media_agent.get_state() == MediaState.PLAYING
    assert len(spoken_log) >= 1
    assert "Now playing Online Ready" in spoken_log[-1]
    print(f"  PASS: Playback successfully started. Spoken response: '{spoken_log[-1]}'")

    # -------------------------------------------------------------------------
    # STEP 3: Pause Request
    # -------------------------------------------------------------------------
    print("\n[STEP 3] Dispatching: 'pause music' through Orchestrator...")
    spoken_log.clear()
    orchestrator.handle_request("pause music")

    time.sleep(0.1)
    assert media_agent.get_state() == MediaState.PAUSED
    assert media_agent.is_playing() is False
    assert len(spoken_log) >= 1
    assert "Music paused" in spoken_log[-1]
    print(f"  PASS: Playback successfully paused. Spoken response: '{spoken_log[-1]}'")

    # -------------------------------------------------------------------------
    # STEP 4: Resume Request
    # -------------------------------------------------------------------------
    print("\n[STEP 4] Dispatching: 'resume music' through Orchestrator...")
    spoken_log.clear()
    orchestrator.handle_request("resume music")

    time.sleep(0.1)
    assert media_agent.get_state() == MediaState.PLAYING
    assert media_agent.is_playing() is True
    assert len(spoken_log) >= 1
    assert "Resuming playback" in spoken_log[-1]
    print(f"  PASS: Playback successfully resumed. Spoken response: '{spoken_log[-1]}'")

    # -------------------------------------------------------------------------
    # STEP 5: Stop Request
    # -------------------------------------------------------------------------
    print("\n[STEP 5] Dispatching: 'stop music' through Orchestrator...")
    spoken_log.clear()
    orchestrator.handle_request("stop music")

    time.sleep(0.1)
    assert media_agent.get_state() == MediaState.STOPPED
    assert media_agent.is_playing() is False
    assert len(spoken_log) >= 1
    assert "Music stopped" in spoken_log[-1]
    print(f"  PASS: Playback successfully stopped. Spoken response: '{spoken_log[-1]}'")

    # -------------------------------------------------------------------------
    # STEP 6: Release Resources
    # -------------------------------------------------------------------------
    print("\n[STEP 6] Releasing SystemMediaPlayer resources...")
    system_player.release()
    assert system_player.is_available() is False
    print("  PASS: LibVLC resources successfully released.")

    print("\n" + "=" * 80)
    print("ALL REAL ORCHESTRATOR + MEDIA AGENT INTEGRATION STEPS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_real_orchestrator_media_test()
