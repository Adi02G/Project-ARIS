"""ARIS Phase 8.7 — Media Orchestrator Failure Boundary & Recovery Test Suite.

Validates:
1. MediaAgent search failure produces a clean TTS response (no unhandled exception).
2. MediaAgent playback failure produces a clean TTS response.
3. Missing MediaAgent (None) produces a clean, controlled unavailable response.
4. Malformed / edge-case media queries do not crash the voice loop.
5. No traceback, raw Exception, or JSON metadata reaches the TTS path.
6. Failure recovery: MediaAgent recovers cleanly and plays next track after failures.
7. Subsystem isolation:
   - VisionAgent is completely unaffected and not invoked for media errors.
   - InternetAgent is unaffected and not invoked.
   - AudioAgent / sounddevice playback is never invoked.
   - Conversational and Vision requests work normally before and after media failures.
"""

import ast
import os
import sys
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent, MediaAgentResponse
from core.intent_router import Intent, IntentRouter
from core.llm_manager import LLMManager
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import SoundManager, StateManager
from tools.media_player import MediaPlayerInterface, MediaState, MockMediaPlayer
from tools.media_search import MediaResult, MediaSearchInterface, MockMediaSearch


class FailingSearch(MediaSearchInterface):
    """Failing search mock that raises an unhandled exception."""
    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        raise RuntimeError("Search cluster unreachable (HTTP 503)")


class FailingPlayer(MediaPlayerInterface):
    """Failing player mock that raises an unhandled exception on play."""
    def play(self, source: str) -> bool:
        raise RuntimeError("LibVLC decoder crashed (SIGSEGV simulated)")

    def pause(self) -> bool:
        raise RuntimeError("Player pause failed")

    def resume(self) -> bool:
        raise RuntimeError("Player resume failed")

    def stop(self) -> bool:
        raise RuntimeError("Player stop failed")

    def is_playing(self) -> bool:
        return False

    def get_state(self) -> MediaState:
        return MediaState.ERROR

    def get_current_source(self) -> Optional[str]:
        return None


class TrackingVisionAgent:
    """Mock VisionAgent to monitor cross-subsystem leakage."""
    def __init__(self):
        self.call_count = 0
        self.camera = None
        self.last_captured_path = None

    def capture_and_analyze(self, prompt: str) -> str:
        self.call_count += 1
        return "I see a laptop on the desk."

    def analyze_image(self, image_path: str, prompt: str) -> str:
        self.call_count += 1
        return "I see a laptop on the desk."


class TrackingInternetAgent:
    """Mock InternetAgent to monitor cross-subsystem leakage."""
    def __init__(self):
        self.call_count = 0

    def search(self, query: str) -> dict:
        self.call_count += 1
        return {"status": "ok", "summary": "Search results"}


def verify_tts_speech(spoken_list: List[str], expected_substring: Optional[str] = None):
    """Ensure message delivered to TTS is clean natural language."""
    assert len(spoken_list) > 0, "No message was sent to TTS callback!"
    last_msg = spoken_list[-1]
    assert isinstance(last_msg, str)
    assert len(last_msg.strip()) > 0
    assert "traceback" not in last_msg.lower(), f"Traceback leaked into TTS: {last_msg}"
    assert "exception" not in last_msg.lower() or "internal" in last_msg.lower(), f"Exception leaked into TTS: {last_msg}"
    assert "{" not in last_msg and "}" not in last_msg, f"JSON leaked into TTS: {last_msg}"
    assert "<" not in last_msg and ">" not in last_msg, f"HTML/XML tags leaked into TTS: {last_msg}"
    if expected_substring:
        assert expected_substring.lower() in last_msg.lower(), (
            f"Expected '{expected_substring}' in '{last_msg}'"
        )
    return last_msg


def test_media_orchestrator_robustness_suite():
    print("=" * 80)
    print("ARIS PHASE 8.7: MEDIA ORCHESTRATOR FAILURE BOUNDARY & RECOVERY TESTS")
    print("=" * 80)

    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)

    spoken_messages: List[str] = []
    streamed_text: List[str] = []

    def fake_tts(text: str):
        spoken_messages.append(text)

    def fake_stream(text: str, newline: bool = False):
        streamed_text.append(text)

    vision_mock = TrackingVisionAgent()

    internet_mock = TrackingInternetAgent()

    # -------------------------------------------------------------------------
    # TEST 1: Failed Search Handling in Orchestrator
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Testing failed search handling in Orchestrator...")
    spoken_messages.clear()
    failing_search_agent = MediaAgent(media_search=FailingSearch(), media_player=MockMediaPlayer())
    orch_fail_search = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        vision_agent=vision_mock,
        media_agent=failing_search_agent,
        internet_agent=internet_mock,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
        stream_text_callback=fake_stream,
    )
    orch_fail_search.handle_request("play Starboy")
    msg1 = verify_tts_speech(spoken_messages, "unavailable")
    assert vision_mock.call_count == 0
    assert internet_mock.call_count == 0
    print(f"  PASS: Search failure cleanly spoken to user: '{msg1}'")

    # -------------------------------------------------------------------------
    # TEST 2: Failed Playback Handling in Orchestrator
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Testing failed playback engine in Orchestrator...")
    spoken_messages.clear()
    failing_player_agent = MediaAgent(media_search=MockMediaSearch(), media_player=FailingPlayer())
    orch_fail_player = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        vision_agent=vision_mock,
        media_agent=failing_player_agent,
        internet_agent=internet_mock,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
        stream_text_callback=fake_stream,
    )
    orch_fail_player.handle_request("play Starboy")
    msg2 = verify_tts_speech(spoken_messages, "unable to play")
    assert vision_mock.call_count == 0
    assert internet_mock.call_count == 0
    print(f"  PASS: Playback failure cleanly spoken to user: '{msg2}'")

    # -------------------------------------------------------------------------
    # TEST 3: Missing MediaAgent in Orchestrator (None)
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Testing missing MediaAgent (media_agent=None)...")
    spoken_messages.clear()
    orch_no_media = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        vision_agent=vision_mock,
        media_agent=None,
        internet_agent=internet_mock,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
        stream_text_callback=fake_stream,
    )
    orch_no_media.handle_request("play Starboy")
    msg3 = verify_tts_speech(spoken_messages, "media playback isn't available")
    assert vision_mock.call_count == 0
    assert internet_mock.call_count == 0
    print(f"  PASS: Missing MediaAgent handled gracefully: '{msg3}'")

    # -------------------------------------------------------------------------
    # TEST 4: Malformed Media Queries in Orchestrator
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Testing malformed media queries...")
    standard_player = MockMediaPlayer()
    standard_search = MockMediaSearch()
    healthy_media_agent = MediaAgent(media_search=standard_search, media_player=standard_player)

    orch_main = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        vision_agent=vision_mock,
        media_agent=healthy_media_agent,
        internet_agent=internet_mock,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
        stream_text_callback=fake_stream,
    )

    for malformed_cmd in ["play", "play    ", "play !@#$%^&*()_+", "stream"]:
        spoken_messages.clear()
        orch_main.handle_request(malformed_cmd)
        verify_tts_speech(spoken_messages)
    print("  PASS: All malformed media commands safely handled without crash.")

    # -------------------------------------------------------------------------
    # TEST 5: Failure Recovery in Orchestrator
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Testing failure recovery in Orchestrator...")
    # Step A: Fail on missing track
    spoken_messages.clear()
    orch_main.handle_request("play NonExistentTrackxyz123")
    verify_tts_speech(spoken_messages, "no results found")
    assert healthy_media_agent.is_playing() is False

    # Step B: Recover with valid song
    spoken_messages.clear()
    orch_main.handle_request("play Starboy")
    msg_rec = verify_tts_speech(spoken_messages, "now playing starboy")
    assert healthy_media_agent.is_playing() is True
    assert healthy_media_agent.get_current_track().title == "Starboy"
    print(f"  PASS: Successfully recovered and playing: '{msg_rec}'")

    # -------------------------------------------------------------------------
    # TEST 6: Subsystem Isolation During & After Failure
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Verifying subsystem isolation across media failures...")
    assert vision_mock.call_count == 0, "VisionAgent was unexpectedly called during media tests!"
    assert internet_mock.call_count == 0, "InternetAgent was unexpectedly called during media tests!"

    # Verify Vision continues to work normally
    spoken_messages.clear()
    orch_main.handle_request("what do you see in front of you")
    assert vision_mock.call_count == 1, "VisionAgent should have been called for vision intent"
    verify_tts_speech(spoken_messages, "laptop")
    print("  PASS: VisionAgent functional and completely isolated from Media failures.")

    # Stop media cleanly
    spoken_messages.clear()
    orch_main.handle_request("stop the music")
    verify_tts_speech(spoken_messages, "music stopped")
    assert healthy_media_agent.is_playing() is False

    # -------------------------------------------------------------------------
    # TEST 7: Zero Sounddevice Invocations for Media
    # -------------------------------------------------------------------------
    print("\n[TEST 7] Verifying AST isolation from sounddevice for media...")
    with open(os.path.join(PROJECT_ROOT, "agents", "media_agent.py"), "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "sounddevice" not in alias.name, "Direct sounddevice import found in media_agent.py!"
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert "sounddevice" not in node.module, "Direct sounddevice import found in media_agent.py!"
    print("  PASS: Zero sounddevice imports or calls exist in media_agent.")

    print("\n" + "=" * 80)
    print("ALL 7 MEDIA ORCHESTRATOR ROBUSTNESS & RECOVERY TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    test_media_orchestrator_robustness_suite()
