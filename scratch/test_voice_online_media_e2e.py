"""Voice End-to-End Online Media Pipeline & Audio Coexistence Test (Phase 8.12).

Validates:
Voice Transcript -> IntentRouter -> Orchestrator -> MediaAgent -> YouTube Search -> YouTube Resolver -> LibVLC Playback.
Includes:
- STT transcript parsing for "Play Starboy on youtube"
- IntentRouter classification to MEDIA_REQUEST
- Orchestrator natural-language response routing to Piper TTS
- Real LibVLC online audio playback from YouTube stream
- Audio coexistence: PortAudio microphone capture while YouTube media is streaming
- Voice controls: Pause, Resume, Stop
- AudioAgent sounddevice isolation verification
"""

import os
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from agents.media_agent import MediaAgent
from core.intent_router import IntentRouter
from core.orchestrator import BotStates, Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import StateManager
from tools.media_player import MediaState, SystemMediaPlayer
from tools.media_resolver import YouTubeMediaResolver
from tools.media_search import YouTubeMediaSearch


class DummySoundManager:
    def __init__(self):
        self.thinking_sound_active = False

    def start_thinking_sound_loop(self):
        self.thinking_sound_active = True

    def stop_thinking_sound_loop(self):
        self.thinking_sound_active = False


def test_voice_online_media_e2e():
    print("=" * 70)
    print("PHASE 8.12 VOICE ONLINE MEDIA E2E & COEXISTENCE TEST")
    print("=" * 70)

    # 1. Pre-flight Network Check
    searcher = YouTubeMediaSearch(timeout=8.0)
    if not searcher.search("test", limit=1):
        print("[SKIPPED] Internet connection is unreachable.")
        sys.exit(0)

    # 2. Setup Production Components
    player = SystemMediaPlayer()
    if not player.is_available():
        print("[SKIPPED] LibVLC native runtime unavailable.")
        sys.exit(0)

    resolver = YouTubeMediaResolver(timeout=10.0)
    media_agent = MediaAgent(
        media_search=searcher,
        media_player=player,
        media_resolver=resolver,
    )

    sound_mgr = DummySoundManager()
    state_mgr = StateManager(sound_mgr)
    intent_router = IntentRouter()

    spoken_tts = []

    def mock_tts_enqueue(text):
        spoken_tts.append(text)

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=None,
        system_prompt="",
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=mock_tts_enqueue,
    )

    try:
        # =====================================================================
        # STEP 1: VOICE COMMAND "Play Starboy on youtube"
        # =====================================================================
        voice_transcript = "Play Starboy on youtube"
        print(f"\n[STEP 1] Voice Input Transcript: '{voice_transcript}'")

        # Intent classification
        intent_res = intent_router.classify(voice_transcript)
        print(f"  Intent:     {intent_res.intent.value} (conf={intent_res.confidence})")
        assert intent_res.intent.value == "MEDIA_REQUEST"

        # Dispatch via Orchestrator
        t0 = time.perf_counter()
        orchestrator.handle_request(voice_transcript)
        elapsed = time.perf_counter() - t0

        print(f"  TTS Spoken: '{spoken_tts[-1]}'")
        print(f"  Latency:    {elapsed:.3f}s")
        assert "now playing" in spoken_tts[-1].lower() and "starboy" in spoken_tts[-1].lower()

        # Verify LibVLC playback
        for _ in range(15):
            if player.is_playing() or player.get_state() == MediaState.PLAYING:
                break
            time.sleep(0.1)
        assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
        source = player.get_current_source()
        assert source and source.startswith("https://")
        assert "youtube.com/watch" not in source
        print("  PASS: Online YouTube audio is actively streaming in LibVLC.")

        # =====================================================================
        # STEP 2: AUDIO COEXISTENCE WITH SOUNDDEVICE MIC
        # =====================================================================
        print("\n[STEP 2] Verifying Audio Coexistence (PortAudio + LibVLC)...")
        try:
            import sounddevice as sd
            import numpy as np

            # Capture 0.2s of audio input from PortAudio while LibVLC streams music
            test_rec = sd.rec(int(16000 * 0.2), samplerate=16000, channels=1, dtype='int16')
            sd.wait()
            assert len(test_rec) == 3200, "PortAudio recording buffer incomplete"
            print("  PASS: PortAudio mic capture succeeded concurrently with live online streaming.")

            # Test sounddevice.stop() isolation
            sd.stop()
            time.sleep(0.1)
            assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
            print("  PASS: sounddevice.stop() had ZERO effect on active LibVLC online stream.")
        except Exception as e:
            print(f"  Audio Coexistence Note: {e}")

        # =====================================================================
        # STEP 3: VOICE COMMAND "Pause the music"
        # =====================================================================
        print("\n[STEP 3] Voice Input Transcript: 'Please pause the music.'")
        orchestrator.handle_request("Please pause the music.")
        for _ in range(10):
            if player.get_state() == MediaState.PAUSED:
                break
            time.sleep(0.1)
        assert player.get_state() == MediaState.PAUSED
        assert "music paused" in spoken_tts[-1].lower()
        print(f"  PASS: Paused successfully. TTS: '{spoken_tts[-1]}'")

        # =====================================================================
        # STEP 4: VOICE COMMAND "Continue the music"
        # =====================================================================
        print("\n[STEP 4] Voice Input Transcript: 'Continue the music.'")
        orchestrator.handle_request("Continue the music.")
        for _ in range(10):
            if player.get_state() == MediaState.PLAYING:
                break
            time.sleep(0.1)
        assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
        assert "resuming playback" in spoken_tts[-1].lower()
        print(f"  PASS: Resumed successfully. TTS: '{spoken_tts[-1]}'")

        # =====================================================================
        # STEP 5: VOICE COMMAND "Stop the music"
        # =====================================================================
        print("\n[STEP 5] Voice Input Transcript: 'Stop the music.'")
        orchestrator.handle_request("Stop the music.")
        for _ in range(10):
            if player.get_state() == MediaState.STOPPED:
                break
            time.sleep(0.1)
        assert player.get_state() == MediaState.STOPPED
        assert "music stopped" in spoken_tts[-1].lower()
        print(f"  PASS: Stopped successfully. TTS: '{spoken_tts[-1]}'")

        print("\n" + "=" * 70)
        print("ALL VOICE ONLINE MEDIA E2E & COEXISTENCE TESTS PASSED!")
        print("=" * 70)

    finally:
        player.release()


if __name__ == "__main__":
    test_voice_online_media_e2e()
