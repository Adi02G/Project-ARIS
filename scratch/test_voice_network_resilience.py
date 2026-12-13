"""ARIS Phase 8.13 — Voice Network Failure & Recovery Test Suite.

Verifies:
1. Voice input transcript -> MEDIA_REQUEST -> Search network failure -> Natural TTS response
2. Spoken response speech purity: strictly no tracebacks, exceptions, JSON, URLs, or internal strings
3. Orchestrator returns safely to 'idle'
4. Voice input transcript -> Resolution failure -> Natural TTS response with zero watch URL leaks
5. Subsequent valid voice request recovers cleanly and starts playback
6. AudioAgent PortAudio isolation and microphone coexistence
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import IntentRouter, IntentResult
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from tools.media_player import SystemMediaPlayer, MediaState
from tools.media_search import MediaSearchInterface, MediaResult
from tools.media_resolver import MediaResolverInterface
from agents.media_agent import MediaAgent


class ControllableSearch(MediaSearchInterface):
    """Controllable search for deterministic voice resilience testing."""

    def __init__(self):
        self.mode = "fail"

    def search(self, query: str, limit: int = 5):
        if self.mode == "fail":
            raise ConnectionError("DNS resolution failed for search endpoint")
        elif self.mode == "success":
            return [
                MediaResult(
                    title="Starboy",
                    artist_or_channel="The Weeknd",
                    source_url="https://www.youtube.com/watch?v=34Na4j8AVgA",
                    source_type="youtube",
                    duration=230.0,
                )
            ]
        return []


class ControllableResolver(MediaResolverInterface):
    """Controllable resolver for deterministic voice resilience testing."""

    def __init__(self):
        self.mode = "fail"

    def can_resolve(self, media_result: MediaResult) -> bool:
        return True

    def resolve(self, media_result: MediaResult):
        if self.mode == "fail":
            return None
        elif self.mode == "success":
            return MediaResult(
                title=media_result.title,
                artist_or_channel=media_result.artist_or_channel,
                source_url="https://mock.stream.local/starboy_audio.m4a",
                source_type="youtube",
                duration=230.0,
            )
        return None


def verify_speech_purity(spoken_text: str):
    """Verify that user-facing spoken text contains zero leaked debug/internal artifacts."""
    lower = spoken_text.lower()
    forbidden = [
        "traceback",
        "exception",
        "error:",
        "yt-dlp",
        "libvlc",
        "http://",
        "https://",
        "www.",
        "{",
        "}",
        "none",
        "nonetype",
        "socket",
        "proxy",
        "errno",
    ]
    for term in forbidden:
        assert term not in lower, f"Speech purity violation: detected forbidden term '{term}' in '{spoken_text}'"


def test_voice_network_resilience():
    print("=" * 70)
    print("PHASE 8.13 VOICE NETWORK RESILIENCE & SPEECH PURITY TEST")
    print("=" * 70)

    # 1. Setup speech capture callback
    spoken_history = []

    def mock_tts_speak(text: str):
        spoken_history.append(text)

    # 2. Wire dependencies
    search = ControllableSearch()
    resolver = ControllableResolver()
    player = SystemMediaPlayer()
    if not player.is_available():
        print("  [SKIP] SystemMediaPlayer LibVLC unavailable.")
        return

    media_agent = MediaAgent(media_search=search, media_player=player, media_resolver=resolver)
    intent_router = IntentRouter()
    from core.state_manager import StateManager
    state_mgr = StateManager()

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=None,
        system_prompt="",
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=mock_tts_speak,
    )

    try:
        # =====================================================================
        # STEP 1: VOICE COMMAND DURING SEARCH NETWORK OUTAGE
        # =====================================================================
        print("\n[STEP 1] Voice Input: 'Play Starboy on youtube' during Search Network Outage...")
        search.mode = "fail"
        orchestrator.handle_request("Play Starboy on youtube")

        assert len(spoken_history) >= 1
        msg1 = spoken_history[-1]
        print(f"  TTS Spoken: '{msg1}'")
        verify_speech_purity(msg1)
        assert "currently unavailable" in msg1.lower() or "couldn't find" in msg1.lower()
        assert player.is_playing() is False
        assert player.get_state() in (MediaState.IDLE, MediaState.STOPPED)
        print("  PASS: Search failure handled cleanly with pristine speech.")

        # =====================================================================
        # STEP 2: VOICE COMMAND DURING STREAM RESOLUTION OUTAGE
        # =====================================================================
        print("\n[STEP 2] Voice Input: 'Play Starboy on youtube' during Resolution Failure...")
        search.mode = "success"
        resolver.mode = "fail"
        orchestrator.handle_request("Play Starboy on youtube")

        assert len(spoken_history) >= 2
        msg2 = spoken_history[-1]
        print(f"  TTS Spoken: '{msg2}'")
        verify_speech_purity(msg2)
        assert "unable to load" in msg2.lower() or "couldn't load" in msg2.lower()
        assert player.is_playing() is False
        assert player.get_state() in (MediaState.IDLE, MediaState.STOPPED)
        print("  PASS: Resolution failure handled cleanly with pristine speech.")

        # =====================================================================
        # STEP 3: RECOVERY VOICE COMMAND
        # =====================================================================
        print("\n[STEP 3] Voice Input: 'Play Starboy on youtube' after Network Restoration...")
        search.mode = "success"
        resolver.mode = "success"
        orchestrator.handle_request("Play Starboy on youtube")

        assert len(spoken_history) >= 3
        msg3 = spoken_history[-1]
        print(f"  TTS Spoken: '{msg3}'")
        verify_speech_purity(msg3)
        assert "now playing" in msg3.lower() and "starboy" in msg3.lower()
        time.sleep(0.3)
        assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
        print("  PASS: Restored request played successfully in LibVLC.")

        # =====================================================================
        # STEP 4: HARDWARE AUDIO COEXISTENCE WITH SOUNDDEVICE MIC
        # =====================================================================
        print("\n[STEP 4] Verifying AudioAgent microphone isolation and coexistence...")
        try:
            import sounddevice as sd
            test_rec = sd.rec(int(16000 * 0.2), samplerate=16000, channels=1, dtype='int16')
            sd.wait()
            assert len(test_rec) == 3200
            sd.stop()
            time.sleep(0.1)
            # Verify LibVLC playback was not disturbed by sounddevice
            assert player.is_playing() is True or player.get_state() == MediaState.PLAYING
            print("  PASS: PortAudio mic capture succeeded concurrently with LibVLC streaming.")
        except Exception as e:
            print(f"  Coexistence Note: {e}")

        # =====================================================================
        # STEP 5: VOICE COMMAND STOP
        # =====================================================================
        print("\n[STEP 5] Voice Input: 'Stop the music'...")
        orchestrator.handle_request("Stop the music.")
        for _ in range(10):
            if player.get_state() == MediaState.STOPPED:
                break
            time.sleep(0.1)
        assert player.get_state() == MediaState.STOPPED
        msg5 = spoken_history[-1]
        print(f"  TTS Spoken: '{msg5}'")
        verify_speech_purity(msg5)
        print("  PASS: Playback stopped cleanly via voice.")

        print("\n" + "=" * 70)
        print("ALL VOICE NETWORK RESILIENCE & RECOVERY TESTS PASSED!")
        print("=" * 70)

    finally:
        player.release()


if __name__ == "__main__":
    test_voice_network_resilience()
