"""ARIS Phase 8.5 — MediaAgent + Orchestrator Unit Test Suite.

Validates:
1. MEDIA_REQUEST reaches MediaAgent.
2. Play request calls MediaAgent.play_query().
3. Pause request calls MediaAgent.pause().
4. Resume request calls MediaAgent.resume().
5. Stop request calls MediaAgent.stop().
6. MediaAgent response reaches Orchestrator response path (TTS callback).
7. No media request reaches VisionAgent.
8. No media request reaches InternetAgent.
9. No sounddevice playback is introduced (AST check and zero sd calls).
10. Media failure produces clean natural-language response.
11. Missing MediaAgent produces controlled unavailable response.
12. Existing non-media routing remains unchanged.
"""

import ast
import os
import sys
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.state_manager import StateManager, SoundManager
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter, Intent
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from agents.media_agent import MediaAgent, MediaAgentResponse
from tools.media_player import MockMediaPlayer, MediaState
from tools.media_search import MockMediaSearch, MediaResult


class TrackingVisionAgent:
    """Mock VisionAgent to verify media queries never leak to vision."""
    def __init__(self):
        self.call_count = 0

    def capture_and_analyze(self, prompt: str) -> str:
        self.call_count += 1
        return "Vision response"

    def analyze_image(self, image_path: str, prompt: str) -> str:
        self.call_count += 1
        return "Vision response"


class TrackingInternetAgent:
    """Mock InternetAgent to verify media queries never trigger web searches."""
    def __init__(self):
        self.call_count = 0

    def search(self, query: str) -> dict:
        self.call_count += 1
        return {"status": "ok", "summary": "Web search result"}


class TrackingMediaAgent(MediaAgent):
    """MediaAgent mock that tracks all delegated invocations."""
    def __init__(self, search_impl=None, player_impl=None):
        super().__init__(
            media_search=search_impl or MockMediaSearch(),
            media_player=player_impl or MockMediaPlayer(),
        )
        self.play_query_calls: List[str] = []
        self.pause_calls = 0
        self.resume_calls = 0
        self.stop_calls = 0

    def play_query(self, query: str) -> MediaAgentResponse:
        self.play_query_calls.append(query)
        return super().play_query(query)

    def pause(self) -> bool:
        self.pause_calls += 1
        return super().pause()

    def resume(self) -> bool:
        self.resume_calls += 1
        return super().resume()

    def stop(self) -> bool:
        self.stop_calls += 1
        return super().stop()


def run_tests():
    print("=" * 80)
    print("ARIS PHASE 8.5: MEDIA AGENT + ORCHESTRATOR INTEGRATION UNIT TESTS")
    print("=" * 80)

    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)

    spoken_messages = []
    def fake_tts(text: str):
        spoken_messages.append(text)

    # -------------------------------------------------------------------------
    # TEST 1 & 2: MEDIA_REQUEST reaches MediaAgent and calls play_query()
    # -------------------------------------------------------------------------
    print("\n[TEST 1 & 2] Testing play request routing to MediaAgent.play_query()...")
    tracking_media = TrackingMediaAgent()
    tracking_vision = TrackingVisionAgent()
    tracking_internet = TrackingInternetAgent()

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS test prompt",
        intent_router=intent_router,
        vision_agent=tracking_vision,
        media_agent=tracking_media,
        internet_agent=tracking_internet,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
    )

    spoken_messages.clear()
    orchestrator.handle_request("play Starboy")

    assert len(tracking_media.play_query_calls) == 1, f"Expected 1 play_query call, got {tracking_media.play_query_calls}"
    assert "Starboy" in tracking_media.play_query_calls[0]
    assert tracking_media.is_playing() is True
    assert len(spoken_messages) >= 1
    assert "Now playing Starboy" in spoken_messages[-1]
    print(f"  PASS: 'play Starboy' dispatched to play_query and responded: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 3: Pause request calls MediaAgent.pause()
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Testing pause request routing...")
    spoken_messages.clear()
    orchestrator.handle_request("pause music")

    assert tracking_media.pause_calls == 1
    assert tracking_media.get_state() == MediaState.PAUSED
    assert "Music paused" in spoken_messages[-1]
    print(f"  PASS: 'pause music' called pause() and responded: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 4: Resume request calls MediaAgent.resume()
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Testing resume request routing...")
    spoken_messages.clear()
    orchestrator.handle_request("resume music")

    assert tracking_media.resume_calls == 1
    assert tracking_media.get_state() == MediaState.PLAYING
    assert "Resuming playback" in spoken_messages[-1]
    print(f"  PASS: 'resume music' called resume() and responded: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 5: Stop request calls MediaAgent.stop()
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Testing stop request routing...")
    spoken_messages.clear()
    orchestrator.handle_request("stop music")

    assert tracking_media.stop_calls == 1
    assert tracking_media.get_state() == MediaState.STOPPED
    assert "Music stopped" in spoken_messages[-1]
    print(f"  PASS: 'stop music' called stop() and responded: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 6: MediaAgent response reaches Orchestrator response path (TTS)
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Verifying MediaAgent response arrives cleanly at TTS...")
    spoken_messages.clear()
    orchestrator.handle_request("play Bohemian Rhapsody")

    assert len(spoken_messages) >= 1
    assert "Bohemian Rhapsody" in spoken_messages[-1]
    # Ensure no technical leaking
    assert "{" not in spoken_messages[-1]
    assert "http" not in spoken_messages[-1]
    print(f"  PASS: Spoken text is clean natural language: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 7 & 8: No media request reaches VisionAgent or InternetAgent
    # -------------------------------------------------------------------------
    print("\n[TEST 7 & 8] Verifying complete agent isolation...")
    assert tracking_vision.call_count == 0, f"VisionAgent was erroneously called: {tracking_vision.call_count}"
    assert tracking_internet.call_count == 0, f"InternetAgent was erroneously called: {tracking_internet.call_count}"
    print("  PASS: Zero media requests leaked to VisionAgent or InternetAgent.")

    # -------------------------------------------------------------------------
    # TEST 9: No sounddevice playback is introduced
    # -------------------------------------------------------------------------
    print("\n[TEST 9] Verifying zero sounddevice imports in agents/media_agent.py...")
    media_agent_path = os.path.join(PROJECT_ROOT, "agents", "media_agent.py")
    with open(media_agent_path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                imported.add(n.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])

    assert "sounddevice" not in imported, "MediaAgent must never import sounddevice!"
    print(f"  Imported in MediaAgent: {sorted(list(imported))}")
    print("  PASS: Zero sounddevice coupling in MediaAgent.")

    # -------------------------------------------------------------------------
    # TEST 10: Media failure produces clean natural response
    # -------------------------------------------------------------------------
    print("\n[TEST 10] Testing clean failure handling for nonexistent song...")
    spoken_messages.clear()
    orchestrator.handle_request("play NonexistentTrack987654")

    assert len(spoken_messages) >= 1
    assert "No results found" in spoken_messages[-1] or "couldn't find" in spoken_messages[-1].lower()
    assert "{" not in spoken_messages[-1]
    print(f"  PASS: Nonexistent track responded gracefully: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 11: Missing MediaAgent produces controlled response
    # -------------------------------------------------------------------------
    print("\n[TEST 11] Testing unconfigured MediaAgent fallback...")
    no_media_orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS test prompt",
        intent_router=intent_router,
        media_agent=None,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
    )
    spoken_messages.clear()
    no_media_orchestrator.handle_request("play Starboy")

    assert len(spoken_messages) >= 1
    assert "media playback isn't available" in spoken_messages[-1].lower()
    print(f"  PASS: Unconfigured media responded: '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 12: Existing non-media routing remains unchanged
    # -------------------------------------------------------------------------
    print("\n[TEST 12] Testing existing non-media routing (System time command)...")
    spoken_messages.clear()
    orchestrator.handle_request("what time is it")

    assert len(spoken_messages) >= 1
    assert "current time is" in spoken_messages[-1].lower()
    print(f"  PASS: System command routed correctly: '{spoken_messages[-1]}'")

    print("\n" + "=" * 80)
    print("ALL 12 MEDIA AGENT + ORCHESTRATOR UNIT TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_tests()
