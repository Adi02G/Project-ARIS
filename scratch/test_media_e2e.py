"""ARIS Phase 8.8 — Media End-to-End Automated Pipeline Test.

Exercises the deterministic pipeline:
Transcript -> IntentRouter -> Orchestrator -> MediaAgent -> MediaSearch -> SystemMediaPlayer -> LibVLC

Commands tested:
1. "play Starboy"  -> PLAYING
2. "pause music"   -> PAUSED
3. "resume music"  -> PLAYING
4. "stop music"    -> STOPPED

Verifies:
- transcript accuracy
- intent classification
- orchestrator dispatch
- media agent coordination
- player state transitions
- clean TTS responses
- zero audio hardware leaks
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent
from core.intent_router import Intent, IntentRouter
from core.llm_manager import LLMManager
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import BotStates, SoundManager, StateManager
from tools.media_player import MediaState, SystemMediaPlayer
from tools.media_search import MediaResult, MockMediaSearch

LOCAL_AUDIO = os.path.abspath(os.path.join(PROJECT_ROOT, "scratch", "test_long_song.wav"))
SYSTEM_PROMPT = "You are ARIS, an offline multimodal AI assistant."


def run_media_e2e_test():
    print("=" * 80)
    print("ARIS PHASE 8.8: DETERMINISTIC MEDIA END-TO-END AUTOMATED PIPELINE TEST")
    print("=" * 80)

    assert os.path.exists(LOCAL_AUDIO), f"Audio fixture missing: {LOCAL_AUDIO}"
    print(f"Using local audio fixture: {LOCAL_AUDIO} ({os.path.getsize(LOCAL_AUDIO)} bytes)")

    # 1. Initialize subsystems
    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)

    catalog = [
        MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd",
            source_url=LOCAL_AUDIO,
            source_type="local",
            duration=30.0,
        )
    ]
    media_search = MockMediaSearch(catalog=catalog)
    media_player = SystemMediaPlayer()
    if not media_player.is_available():
        print("[FAIL] LibVLC is not available on this environment.")
        return False

    media_agent = MediaAgent(media_search=media_search, media_player=media_player)

    spoken_tts = []

    def tts_callback(text: str):
        spoken_tts.append(text)

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt=SYSTEM_PROMPT,
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
    )

    try:
        # ---------------------------------------------------------------------
        # COMMAND 1: "play Starboy"
        # ---------------------------------------------------------------------
        print("\n[STEP 1] Testing: 'play Starboy'...")
        transcript = "play Starboy"
        intent_res = intent_router.classify(transcript)
        print(f"  Transcript: '{transcript}'")
        print(f"  Intent: {intent_res.intent.value} (conf={intent_res.confidence})")
        assert intent_res.intent == Intent.MEDIA_REQUEST, f"Expected MEDIA_REQUEST, got {intent_res.intent}"

        spoken_tts.clear()
        orchestrator.handle_request(transcript)
        time.sleep(0.3)

        assert media_player.is_playing() is True
        assert media_player.get_state() == MediaState.PLAYING
        assert len(spoken_tts) > 0
        response = spoken_tts[-1]
        print(f"  MediaAgent Action: play_query -> {media_agent.get_current_track().title}")
        print(f"  Player State: {media_player.get_state().name}")
        print(f"  Response: '{response}'")
        assert "starboy" in response.lower()
        print("  PASS: Command 1 (PLAY) verified -> PLAYING")

        # ---------------------------------------------------------------------
        # COMMAND 2: "pause music"
        # ---------------------------------------------------------------------
        print("\n[STEP 2] Testing: 'pause music'...")
        transcript = "pause music"
        intent_res = intent_router.classify(transcript)
        print(f"  Transcript: '{transcript}'")
        print(f"  Intent: {intent_res.intent.value} (conf={intent_res.confidence})")
        assert intent_res.intent == Intent.MEDIA_REQUEST

        spoken_tts.clear()
        orchestrator.handle_request(transcript)
        time.sleep(0.2)

        assert media_player.get_state() == MediaState.PAUSED
        assert media_player.is_playing() is False
        assert len(spoken_tts) > 0
        response = spoken_tts[-1]
        print(f"  MediaAgent Action: pause")
        print(f"  Player State: {media_player.get_state().name}")
        print(f"  Response: '{response}'")
        assert "paused" in response.lower()
        print("  PASS: Command 2 (PAUSE) verified -> PAUSED")

        # ---------------------------------------------------------------------
        # COMMAND 3: "resume music"
        # ---------------------------------------------------------------------
        print("\n[STEP 3] Testing: 'resume music'...")
        transcript = "resume music"
        intent_res = intent_router.classify(transcript)
        print(f"  Transcript: '{transcript}'")
        print(f"  Intent: {intent_res.intent.value} (conf={intent_res.confidence})")
        assert intent_res.intent == Intent.MEDIA_REQUEST

        spoken_tts.clear()
        orchestrator.handle_request(transcript)
        time.sleep(0.2)

        assert media_player.get_state() == MediaState.PLAYING
        assert media_player.is_playing() is True
        assert len(spoken_tts) > 0
        response = spoken_tts[-1]
        print(f"  MediaAgent Action: resume")
        print(f"  Player State: {media_player.get_state().name}")
        print(f"  Response: '{response}'")
        assert "resuming" in response.lower()
        print("  PASS: Command 3 (RESUME) verified -> PLAYING")

        # ---------------------------------------------------------------------
        # COMMAND 4: "stop music"
        # ---------------------------------------------------------------------
        print("\n[STEP 4] Testing: 'stop music'...")
        transcript = "stop music"
        intent_res = intent_router.classify(transcript)
        print(f"  Transcript: '{transcript}'")
        print(f"  Intent: {intent_res.intent.value} (conf={intent_res.confidence})")
        assert intent_res.intent == Intent.MEDIA_REQUEST

        spoken_tts.clear()
        orchestrator.handle_request(transcript)
        time.sleep(0.1)

        assert media_player.get_state() == MediaState.STOPPED
        assert media_player.is_playing() is False
        assert media_agent.get_current_track() is None
        assert len(spoken_tts) > 0
        response = spoken_tts[-1]
        print(f"  MediaAgent Action: stop")
        print(f"  Player State: {media_player.get_state().name}")
        print(f"  Response: '{response}'")
        assert "stopped" in response.lower()
        print("  PASS: Command 4 (STOP) verified -> STOPPED")

        print("\n" + "=" * 80)
        print("ALL 4 DETERMINISTIC MEDIA E2E COMMANDS PASSED SUCCESSFULLY!")
        print("=" * 80)
        return True

    finally:
        media_player.release()


if __name__ == "__main__":
    success = run_media_e2e_test()
    sys.exit(0 if success else 1)
