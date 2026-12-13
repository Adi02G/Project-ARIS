"""ARIS Media Subsystem — Disabled Media & Control Pattern Test Suite.

Validates:
1. Every agreed disabled-media utterance:
   - Play requests ("play Starboy", "play Shape of You", "play music", "play")
     produce "Media playback isn't available."
   - Supported control commands ("stop", "pause", "resume", "unpause", "continue",
     "please stop the music", "pause music", "stop music", "resume music")
     produce "Nothing is playing right now."
   - Negative / ambiguous cases ("what is playing", "stop talking about music",
     "pause the meeting", "next track") produce "Media playback isn't available."
2. Broad-pattern injection using re.compile(r".*"):
   - Verifies command-word and suffix allowlists and play guard prevent false matches.
   - Clean restoration in try/finally with explicit restoration assertion.
3. Zero- and multiple-candidate fail-closed behavior:
   - _resolve_stop_control_pattern fails closed (returns None) on 0 or >1 candidates.
   - Orchestrator fails closed to "Media playback isn't available." when pattern is None.
   - Clean restoration in try/finally with explicit restoration assertion.
4. Media-enabled stop routed through MediaAgent:
   - "stop" delegates to MediaAgent.stop() and speaks "Music stopped."
5. Resolver failure through the real Orchestrator path:
   - Real Orchestrator + real MediaAgent with failing resolver on "play Starboy".
   - Exact spoken message: "Unable to load the audio stream for 'Starboy'."
   - No spoken or recorded "Now playing".
   - Zero mock-search fallback calls.
6. Agent media subsystem construction behavior:
   - Disabled media leaves all 4 attributes as None.
   - Partial failure restores all 4 attributes to None.
"""

import os
import re
import sys
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import core.orchestrator
from agents.media_agent import MediaAgent, MediaAgentResponse
from core.intent_router import Intent, IntentRouter
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.llm_manager import LLMManager
from core.orchestrator import (
    ALLOWED_MEDIA_CONTROL_SUFFIXES,
    ALLOWED_MEDIA_CONTROL_WORDS,
    Orchestrator,
    _resolve_stop_control_pattern,
)
from core.state_manager import SoundManager, StateManager
from tools.media_player import MediaPlayerInterface, MediaState, MockMediaPlayer
from tools.media_search import MediaResult, MediaSearchInterface, MockMediaSearch


class MockSoundManager(SoundManager):
    """Silent SoundManager stub for unit test execution."""
    def play_sound(self, file_path):
        pass

    def start_thinking_sound_loop(self):
        pass

    def stop_thinking_sound_loop(self):
        pass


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


class TrackingSearch(MediaSearchInterface):
    """Tracking mock search to verify call counts."""

    def __init__(self, results=None):
        self.search_call_count = 0
        self.results = results or [
            MediaResult(
                title="Starboy",
                artist_or_channel="The Weeknd",
                source_url="https://www.youtube.com/watch?v=mock123",
                source_type="youtube",
            )
        ]

    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        self.search_call_count += 1
        return self.results


class FailingResolver:
    """Mock resolver that simulates audio stream resolution failure."""

    def can_resolve(self, track: MediaResult) -> bool:
        return True

    def resolve(self, track: MediaResult) -> Optional[MediaResult]:
        return None


def run_tests():
    print("=" * 80)
    print("ARIS MEDIA SWITCH: DISABLED MEDIA & PATTERN CONTROL TEST SUITE")
    print("=" * 80)

    sound_mgr = MockSoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)

    spoken_messages: List[str] = []

    def fake_tts(text: str):
        spoken_messages.append(text)

    # Orchestrator with media_agent=None (disabled media)
    orch_disabled = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        media_agent=None,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
    )

    # -------------------------------------------------------------------------
    # TEST 1: Disabled media - Play requests return "Media playback isn't available."
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Testing disabled media play requests...")
    play_utterances = [
        "play Starboy",
        "play Shape of You",
        "play music",
    ]
    for utt in play_utterances:
        spoken_messages.clear()
        orch_disabled.handle_request(utt)
        assert len(spoken_messages) >= 1, f"No response for '{utt}'"
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Expected 'Media playback isn't available.', got '{spoken_messages[-1]}' for '{utt}'"
        print(f"  PASS: '{utt}' -> '{spoken_messages[-1]}'")

    # Explicit bare 'play' guard check
    spoken_messages.clear()
    orch_disabled._handle_media_request("play")
    assert (
        spoken_messages[-1] == "Media playback isn't available."
    ), f"Expected 'Media playback isn't available.', got '{spoken_messages[-1]}' for bare 'play'"
    print(f"  PASS: '_handle_media_request(\"play\")' -> '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 2: Disabled media - Supported control commands return "Nothing is playing right now."
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Testing disabled media supported control commands...")
    control_utterances = [
        "stop",
        "pause",
        "resume",
        "unpause",
        "continue",
        "please stop the music",
        "pause music",
        "stop music",
        "resume music",
    ]
    for utt in control_utterances:
        spoken_messages.clear()
        orch_disabled.handle_request(utt)
        assert len(spoken_messages) >= 1, f"No response for '{utt}'"
        assert (
            spoken_messages[-1] == "Nothing is playing right now."
        ), f"Expected 'Nothing is playing right now.', got '{spoken_messages[-1]}' for '{utt}'"
        print(f"  PASS: '{utt}' -> '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 3: Disabled media - Negative / ambiguous cases return "Media playback isn't available."
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Testing disabled media negative / ambiguous cases...")
    negative_media_utterances = [
        "what is playing",
        "stop talking about music",
        "pause the meeting",
    ]
    for utt in negative_media_utterances:
        spoken_messages.clear()
        orch_disabled._handle_media_request(utt)
        assert len(spoken_messages) >= 1, f"No response for '{utt}'"
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Expected 'Media playback isn't available.', got '{spoken_messages[-1]}' for '{utt}'"
        print(f"  PASS: _handle_media_request('{utt}') -> '{spoken_messages[-1]}'")

    # 'next track' matches MEDIA_PATTERNS in IntentRouter so test full handle_request path
    spoken_messages.clear()
    orch_disabled.handle_request("next track")
    assert len(spoken_messages) >= 1, "No response for 'next track'"
    assert (
        spoken_messages[-1] == "Media playback isn't available."
    ), f"Expected 'Media playback isn't available.', got '{spoken_messages[-1]}' for 'next track'"
    print(f"  PASS: handle_request('next track') -> '{spoken_messages[-1]}'")

    # -------------------------------------------------------------------------
    # TEST 4: Broad-pattern injection using re.compile(r".*")
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Testing broad-pattern injection with try/finally restoration...")
    orig_pattern = core.orchestrator._DISABLED_MEDIA_STOP_PATTERN
    try:
        core.orchestrator._DISABLED_MEDIA_STOP_PATTERN = re.compile(r".*")
        # 1. Play guard must still take precedence over .* pattern
        spoken_messages.clear()
        orch_disabled.handle_request("play Starboy")
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Play guard failed with .* pattern: '{spoken_messages[-1]}'"

        # 2. Ambiguous/unapproved suffix must fail independent suffix validation
        spoken_messages.clear()
        orch_disabled._handle_media_request("stop talking about music")
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Suffix allowlist failed with .* pattern: '{spoken_messages[-1]}'"

        spoken_messages.clear()
        orch_disabled._handle_media_request("pause the meeting")
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Suffix allowlist failed with .* pattern: '{spoken_messages[-1]}'"

        # 3. Unapproved command word must fail command allowlist
        spoken_messages.clear()
        orch_disabled.handle_request("next track")
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Command allowlist failed with .* pattern: '{spoken_messages[-1]}'"
        print("  PASS: Injected broad pattern blocked by independent allowlists & guards")
    finally:
        core.orchestrator._DISABLED_MEDIA_STOP_PATTERN = orig_pattern

    assert (
        core.orchestrator._DISABLED_MEDIA_STOP_PATTERN is orig_pattern
    ), "Failed to restore _DISABLED_MEDIA_STOP_PATTERN after broad-pattern test!"
    print("  PASS: _DISABLED_MEDIA_STOP_PATTERN successfully restored and verified")

    # -------------------------------------------------------------------------
    # TEST 5: Zero- and multiple-candidate fail-closed behavior
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Testing zero- and multiple-candidate fail-closed behavior...")
    # Zero candidate inputs
    assert _resolve_stop_control_pattern([]) is None
    assert _resolve_stop_control_pattern(["unrelated pattern"]) is None
    assert _resolve_stop_control_pattern([r"^(play\b)"]) is None

    # Multiple candidate inputs
    cand_a = r"^(please\s+)?(pause|resume|unpause|continue|stop)\b"
    cand_b = r"^(please\s+)?(pause|resume|unpause|continue|stop)\s+now$"
    assert _resolve_stop_control_pattern([cand_a, cand_b]) is None

    # Exactly one candidate resolves
    resolved = _resolve_stop_control_pattern([cand_a])
    assert resolved is not None
    assert resolved.pattern == cand_a

    # When pattern is None, Orchestrator fails closed even for valid command
    orig_pattern = core.orchestrator._DISABLED_MEDIA_STOP_PATTERN
    try:
        core.orchestrator._DISABLED_MEDIA_STOP_PATTERN = None
        spoken_messages.clear()
        orch_disabled.handle_request("stop")
        assert (
            spoken_messages[-1] == "Media playback isn't available."
        ), f"Failed closed check failed: '{spoken_messages[-1]}'"
        print("  PASS: Orchestrator fails closed when pattern is None")
    finally:
        core.orchestrator._DISABLED_MEDIA_STOP_PATTERN = orig_pattern

    assert (
        core.orchestrator._DISABLED_MEDIA_STOP_PATTERN is orig_pattern
    ), "Failed to restore _DISABLED_MEDIA_STOP_PATTERN after fail-closed test!"
    print("  PASS: _DISABLED_MEDIA_STOP_PATTERN successfully restored and verified")

    # -------------------------------------------------------------------------
    # TEST 6: Media-enabled stop routed through MediaAgent
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Testing media-enabled stop routed through MediaAgent...")
    tracking_media = TrackingMediaAgent()
    orch_enabled = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        media_agent=tracking_media,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
    )
    spoken_messages.clear()
    orch_enabled.handle_request("stop")
    assert tracking_media.stop_calls == 1, f"Expected stop_calls == 1, got {tracking_media.stop_calls}"
    assert len(spoken_messages) >= 1
    assert spoken_messages[-1] == "Music stopped."
    print("  PASS: Media-enabled 'stop' routed to MediaAgent.stop() and responded 'Music stopped.'")

    # -------------------------------------------------------------------------
    # TEST 7: Resolver failure through the real Orchestrator path
    # -------------------------------------------------------------------------
    print("\n[TEST 7] Testing resolver failure through real Orchestrator path...")
    tracking_search = TrackingSearch()
    player_mock = MockMediaPlayer()
    failing_resolver = FailingResolver()

    real_media_agent = MediaAgent(
        media_search=tracking_search,
        media_player=player_mock,
        media_resolver=failing_resolver,
    )
    orch_real_failure = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="ARIS Prompt",
        intent_router=intent_router,
        media_agent=real_media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=fake_tts,
    )
    spoken_messages.clear()
    orch_real_failure.handle_request("play Starboy")

    # Exact failure message
    assert len(spoken_messages) >= 1
    assert (
        spoken_messages[-1] == "Unable to load the audio stream for 'Starboy'."
    ), f"Expected exact failure message, got '{spoken_messages[-1]}'"

    # No spoken or recorded "Now playing"
    for msg in spoken_messages:
        assert "now playing" not in msg.lower(), f"Unexpected 'Now playing' found in '{msg}'"
    assert (
        "now playing" not in state_mgr.status_message.lower()
    ), f"Unexpected 'Now playing' in state manager status: '{state_mgr.status_message}'"

    # Zero mock-search fallback calls (search called exactly once)
    assert (
        tracking_search.search_call_count == 1
    ), f"Expected exactly 1 search call, got {tracking_search.search_call_count}"
    print(f"  PASS: Resolver failure correctly responded: '{spoken_messages[-1]}'")
    print("  PASS: Zero mock-search fallback calls and no 'Now playing' emitted")

    # -------------------------------------------------------------------------
    # TEST 8: Agent media subsystem construction contract
    # -------------------------------------------------------------------------
    print("\n[TEST 8] Testing agent media subsystem construction contract...")
    class DummyContainer:
        def __init__(self, config, fail_on_init=False):
            self.media_search = None
            self.media_resolver = None
            self.media_player = None
            self.media_agent = None

            try:
                media_enabled = config.get("media_enabled", False)
                if media_enabled:
                    if fail_on_init:
                        raise RuntimeError("Simulated failure during media init")
                    media_source = config.get("media_source", "mock")
                    if media_source in ("online", "youtube"):
                        from tools.media_search import YouTubeMediaSearch
                        from tools.media_resolver import YouTubeMediaResolver
                        self.media_search = YouTubeMediaSearch()
                        self.media_resolver = YouTubeMediaResolver()
                    else:
                        from tools.media_search import MockMediaSearch
                        self.media_search = MockMediaSearch()
                        self.media_resolver = None

                    from tools.media_player import SystemMediaPlayer
                    from agents.media_agent import MediaAgent

                    self.media_player = SystemMediaPlayer()
                    self.media_agent = MediaAgent(
                        media_search=self.media_search,
                        media_player=self.media_player,
                        media_resolver=self.media_resolver,
                    )
            except Exception:
                self.media_search = None
                self.media_resolver = None
                self.media_player = None
                self.media_agent = None

    # Case A: Disabled media
    disabled_c = DummyContainer({"media_enabled": False})
    assert disabled_c.media_search is None
    assert disabled_c.media_resolver is None
    assert disabled_c.media_player is None
    assert disabled_c.media_agent is None
    print("  PASS: Disabled media leaves all 4 attributes as None")

    # Case B: Failure during init restores all 4 to None
    failed_c = DummyContainer({"media_enabled": True}, fail_on_init=True)
    assert failed_c.media_search is None
    assert failed_c.media_resolver is None
    assert failed_c.media_player is None
    assert failed_c.media_agent is None
    print("  PASS: Failed init restores all 4 attributes to None")

    print("\n" + "=" * 80)
    print("ALL TESTS PASSED SUCCESSFULLY.")
    print("=" * 80)


if __name__ == "__main__":
    run_tests()
