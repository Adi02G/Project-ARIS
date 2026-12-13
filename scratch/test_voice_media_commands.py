"""ARIS Phase 8.6: Controlled Voice Media Commands Integration Test.

Tests the production voice routing pipeline for media commands:
Whisper Transcript -> IntentRouter -> MEDIA_REQUEST -> Orchestrator -> MediaAgent -> TTS callback.

Verifies:
1. "play Starboy" -> Intent.MEDIA_REQUEST -> MediaAgent.play_query()
2. "pause music" -> Intent.MEDIA_REQUEST -> MediaAgent.pause()
3. "resume music" -> Intent.MEDIA_REQUEST -> MediaAgent.resume()
4. "stop music" -> Intent.MEDIA_REQUEST -> MediaAgent.stop()
5. Response cleanliness (no JSON, no raw URLs, no tracebacks sent to TTS)
6. Negative tests (non-media queries like "play with me", "tell me a story")
"""

import sys
import os
import re

sys.path.insert(0, ".")

from core.state_manager import StateManager, SoundManager
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter, Intent
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from tools.media_player import MockMediaPlayer, MediaState
from tools.media_search import MockMediaSearch
from agents.media_agent import MediaAgent

SYSTEM_PROMPT = "You are ARIS, an offline multimodal AI assistant."


def run_tests():
    print("=" * 80)
    print("ARIS PHASE 8.6: VOICE MEDIA COMMANDS TEST SUITE")
    print("=" * 80)

    # 1. Setup production components with mock media backend
    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)
    mock_search = MockMediaSearch()
    mock_player = MockMediaPlayer()
    media_agent = MediaAgent(media_search=mock_search, media_player=mock_player)

    spoken_tts_chunks = []

    def tts_callback(text):
        spoken_tts_chunks.append(text)

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt=SYSTEM_PROMPT,
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
    )

    def assert_clean_speech(text: str):
        assert "{" not in text and "}" not in text, f"Leaked JSON: {text}"
        assert "http://" not in text and "https://" not in text, f"Leaked URL: {text}"
        assert "Traceback" not in text and "Error:" not in text, f"Leaked exception/error: {text}"

    # -------------------------------------------------------------------------
    # TEST 1: "play Starboy"
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Testing transcript: 'play Starboy'...")
    spoken_tts_chunks.clear()
    intent_res = intent_router.classify("play Starboy")
    assert intent_res.intent == Intent.MEDIA_REQUEST, f"Expected MEDIA_REQUEST, got {intent_res.intent}"
    print(f"  PASS: Intent correctly classified as {intent_res.intent.value}")

    orchestrator.handle_request("play Starboy")
    assert mock_player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {mock_player.get_state()}"
    assert len(spoken_tts_chunks) > 0, "No response sent to TTS"
    spoken = spoken_tts_chunks[-1]
    assert_clean_speech(spoken)
    assert "Starboy" in spoken and "The Weeknd" in spoken, f"Unexpected response: {spoken}"
    print(f"  PASS: Playback started (PLAYING). TTS received: '{spoken}'")

    # -------------------------------------------------------------------------
    # TEST 2: "pause music"
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Testing transcript: 'pause music'...")
    spoken_tts_chunks.clear()
    intent_res = intent_router.classify("pause music")
    assert intent_res.intent == Intent.MEDIA_REQUEST, f"Expected MEDIA_REQUEST, got {intent_res.intent}"
    print(f"  PASS: Intent correctly classified as {intent_res.intent.value}")

    orchestrator.handle_request("pause music")
    assert mock_player.get_state() == MediaState.PAUSED, f"Expected PAUSED, got {mock_player.get_state()}"
    assert len(spoken_tts_chunks) > 0, "No response sent to TTS"
    spoken = spoken_tts_chunks[-1]
    assert_clean_speech(spoken)
    assert "paused" in spoken.lower(), f"Unexpected response: {spoken}"
    print(f"  PASS: Playback paused (PAUSED). TTS received: '{spoken}'")

    # -------------------------------------------------------------------------
    # TEST 3: "resume music"
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Testing transcript: 'resume music'...")
    spoken_tts_chunks.clear()
    intent_res = intent_router.classify("resume music")
    assert intent_res.intent == Intent.MEDIA_REQUEST, f"Expected MEDIA_REQUEST, got {intent_res.intent}"
    print(f"  PASS: Intent correctly classified as {intent_res.intent.value}")

    orchestrator.handle_request("resume music")
    assert mock_player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {mock_player.get_state()}"
    assert len(spoken_tts_chunks) > 0, "No response sent to TTS"
    spoken = spoken_tts_chunks[-1]
    assert_clean_speech(spoken)
    assert "resum" in spoken.lower(), f"Unexpected response: {spoken}"
    print(f"  PASS: Playback resumed (PLAYING). TTS received: '{spoken}'")

    # -------------------------------------------------------------------------
    # TEST 4: "stop music"
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Testing transcript: 'stop music'...")
    spoken_tts_chunks.clear()
    intent_res = intent_router.classify("stop music")
    assert intent_res.intent == Intent.MEDIA_REQUEST, f"Expected MEDIA_REQUEST, got {intent_res.intent}"
    print(f"  PASS: Intent correctly classified as {intent_res.intent.value}")

    orchestrator.handle_request("stop music")
    assert mock_player.get_state() == MediaState.STOPPED, f"Expected STOPPED, got {mock_player.get_state()}"
    assert len(spoken_tts_chunks) > 0, "No response sent to TTS"
    spoken = spoken_tts_chunks[-1]
    assert_clean_speech(spoken)
    assert "stopped" in spoken.lower(), f"Unexpected response: {spoken}"
    print(f"  PASS: Playback stopped (STOPPED). TTS received: '{spoken}'")

    # -------------------------------------------------------------------------
    # TEST 5: Speech-to-Text Punctuation Robustness
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Testing Whisper STT transcripts with punctuation ('Play Starboy!', 'Pause music.')...")
    spoken_tts_chunks.clear()
    intent_res = intent_router.classify("Play Starboy!")
    assert intent_res.intent == Intent.MEDIA_REQUEST
    orchestrator.handle_request("Play Starboy!")
    assert mock_player.get_state() == MediaState.PLAYING
    spoken = spoken_tts_chunks[-1]
    assert_clean_speech(spoken)
    print(f"  PASS: 'Play Starboy!' handled cleanly -> '{spoken}'")

    spoken_tts_chunks.clear()
    intent_res = intent_router.classify("Pause music.")
    assert intent_res.intent == Intent.MEDIA_REQUEST
    orchestrator.handle_request("Pause music.")
    assert mock_player.get_state() == MediaState.PAUSED
    spoken = spoken_tts_chunks[-1]
    assert_clean_speech(spoken)
    print(f"  PASS: 'Pause music.' handled cleanly -> '{spoken}'")

    # Clean up mock player
    mock_player.stop()

    # -------------------------------------------------------------------------
    # TEST 6: Negative Routing Tests
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Testing negative commands (must NOT route to MEDIA_REQUEST)...")
    negative_queries = [
        "play with me",
        "let's play a game",
        "what is the play store",
        "tell me a story",
    ]
    for nq in negative_queries:
        res = intent_router.classify(nq)
        assert res.intent != Intent.MEDIA_REQUEST, (
            f"Query '{nq}' was incorrectly routed to MEDIA_REQUEST!"
        )
        print(f"  PASS: '{nq}' routed to {res.intent.value} (NOT MEDIA_REQUEST)")

    print("\n" + "=" * 80)
    print("ALL PHASE 8.6 CONTROLLED VOICE MEDIA COMMAND TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_tests()
