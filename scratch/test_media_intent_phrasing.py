"""ARIS Media Subsystem — Intent Phrasing & Entity Normalization Regression Test Suite.

Validates:
1. Positive media playback requests with conversational lead-in phrases:
   - "play Starboy"
   - "I want you to play star boy"
   - "I want to play Starboy" (ambiguous case intentionally interpreted as playback request in voice assistant context)
   - "Can you play Starboy?"
   - "Could you play some music?"
   - "please play Starboy"
   - "play a song"
   - "stop"
   - "can you please play Starboy"
   - "could you please play some music"
   - "CAN YOU PLAY Starboy"
   - "can you  play Starboy"
2. Non-media requests and false-positive prevention:
   - "I want to play football"
   - "can you play chess with me"
   - "play a game"
   - "who plays the guitar in Queen"
   - "what time is it"
   - "can you search for Starboy"
   - "can you play badminton with me"
   - "I want to play volleyball"
   - "play football" (deliberately changed from baseline bare-command media match)
   - "play chess" (deliberately changed from baseline bare-command media match)
   - "play cricket highlights" (explicitly documented behavior decision: media request)
3. Precedence and unchanged behavior:
   - "can you search for Starboy and play it" (retains WEB_SEARCH precedence)
   - "stop" (retains MEDIA_REQUEST control classification)
   - "can you stop the music" (retains GENERAL_LOCAL_QUERY; outside approved scope)
4. Media-disabled behavior through Orchestrator:
   - "I want you to play star boy" with media_agent=None produces "Media playback isn't available."
5. Stop control pattern resolution invariance:
   - Orchestrator's _resolve_stop_control_pattern resolves exactly 1 candidate.
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import Intent, IntentRouter
from core.orchestrator import Orchestrator, _resolve_stop_control_pattern
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import SoundManager, StateManager
from core.llm_manager import LLMManager
from agents.media_agent import MediaAgent
from tools.media_player import MockMediaPlayer, MediaState
from tools.media_search import MockMediaSearch


class TrackingMediaAgent(MediaAgent):
    """MediaAgent test double that records control method call counts."""

    def __init__(self, search_impl=None, player_impl=None):
        self.mock_player = player_impl or MockMediaPlayer()
        self.mock_search = search_impl or MockMediaSearch()
        super().__init__(
            media_search=self.mock_search,
            media_player=self.mock_player,
        )
        self.stop_calls = 0
        self.pause_calls = 0
        self.resume_calls = 0

    def stop(self) -> bool:
        self.stop_calls += 1
        return super().stop()

    def pause(self) -> bool:
        self.pause_calls += 1
        return super().pause()

    def resume(self) -> bool:
        self.resume_calls += 1
        return super().resume()


class SilentSoundManager(SoundManager):
    """Silent sound manager stub for test isolation."""

    def play_sound(self, file_path):
        pass

    def start_thinking_sound_loop(self):
        pass

    def stop_thinking_sound_loop(self):
        pass


class FakeLLMManager:
    """Narrowly scoped test-safe LLM stub to prevent model/server access during handler dispatch."""

    def __init__(self, canned: str = "Mock LLM conversational response."):
        self.canned = canned
        self.text_model = "fake-text-model"
        self.vision_model = "fake-vision-model"

    def chat(self, prompt, model=None, stream=False):
        return self.canned

    def chat_stream(self, messages, model=None):
        yield {"message": {"content": self.canned}}


class TestMediaIntentPhrasing(unittest.TestCase):
    """Comprehensive regression tests for media intent routing and entity normalization."""

    def setUp(self):
        self.router = IntentRouter()

    # =========================================================================
    # A. POSITIVE MEDIA REQUESTS & ENTITY NORMALIZATION
    # =========================================================================

    def test_positive_play_starboy(self):
        res = self.router.classify("play Starboy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_i_want_you_to_play_star_boy(self):
        """Fix target: spoken request 'I want you to play star boy' must route to MEDIA_REQUEST."""
        res = self.router.classify("I want you to play star boy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "star boy")

    def test_positive_i_want_to_play_starboy_voice_assistant_intent(self):
        """Ambiguous phrasing 'I want to play Starboy' is intentionally interpreted as media playback."""
        res = self.router.classify("I want to play Starboy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_can_you_play_starboy_with_question_mark(self):
        res = self.router.classify("Can you play Starboy?")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_could_you_play_some_music(self):
        res = self.router.classify("Could you play some music?")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "some music")

    def test_positive_please_play_starboy(self):
        res = self.router.classify("please play Starboy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_play_a_song(self):
        res = self.router.classify("play a song")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "a song")

    def test_positive_stop_control(self):
        res = self.router.classify("stop")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "stop")

    def test_positive_can_you_please_play_starboy(self):
        res = self.router.classify("can you please play Starboy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_could_you_please_play_some_music(self):
        res = self.router.classify("could you please play some music")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "some music")

    def test_positive_can_you_play_starboy_all_caps(self):
        res = self.router.classify("CAN YOU PLAY Starboy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_can_you_play_starboy_multiple_spaces(self):
        res = self.router.classify("can you  play Starboy")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "Starboy")

    def test_positive_repeated_stop_stop(self):
        """Repeated control phrase 'stop stop' classifies as MEDIA_REQUEST with entity 'stop'."""
        res = self.router.classify("stop stop")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "stop")

    def test_positive_repeated_stop_stop_with_punctuation(self):
        """Repeated control phrase 'stop. stop.' classifies as MEDIA_REQUEST with entity 'stop'."""
        res = self.router.classify("stop. stop.")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "stop")

    def test_positive_repeated_pause_the_music(self):
        """Repeated 'pause the music pause the music' classifies as MEDIA_REQUEST with entity 'pause the music'."""
        res = self.router.classify("pause the music pause the music")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "pause the music")

    def test_positive_repeated_three_times_stop(self):
        """3 repetitions 'stop stop stop' classifies as MEDIA_REQUEST with entity 'stop'."""
        res = self.router.classify("stop stop stop")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "stop")

    def test_positive_repeated_three_times_stop_with_punctuation(self):
        """3 repetitions 'stop. stop. stop.' classifies as MEDIA_REQUEST with entity 'stop'."""
        res = self.router.classify("stop. stop. stop.")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "stop")

    # =========================================================================
    # B. NON-MEDIA REQUESTS, FALSE POSITIVES & SPORT BLOCKLIST
    # =========================================================================

    def test_negative_i_want_to_play_football(self):
        res = self.router.classify("I want to play football")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_can_you_play_chess_with_me(self):
        res = self.router.classify("can you play chess with me")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_play_a_game(self):
        res = self.router.classify("play a game")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_who_plays_the_guitar_in_queen(self):
        res = self.router.classify("who plays the guitar in Queen")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_what_time_is_it_system_precedence(self):
        res = self.router.classify("what time is it")
        self.assertEqual(res.intent, Intent.SYSTEM_COMMAND)

    def test_negative_can_you_search_for_starboy_search_precedence(self):
        res = self.router.classify("can you search for Starboy")
        self.assertEqual(res.intent, Intent.WEB_SEARCH)
        self.assertEqual(res.entity, "Starboy")

    def test_negative_can_you_play_badminton_with_me(self):
        """Verifies 'with me' exclusion after object blocks interactive game request."""
        res = self.router.classify("can you play badminton with me")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_i_want_to_play_volleyball(self):
        res = self.router.classify("I want to play volleyball")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_play_football_deliberate_change(self):
        """Deliberate change: bare 'play football' blocked from media playback by sport blocklist."""
        res = self.router.classify("play football")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_negative_play_chess_deliberate_change(self):
        """Deliberate change: bare 'play chess' blocked from media playback by game blocklist."""
        res = self.router.classify("play chess")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_play_cricket_highlights_explicit_behavior_decision(self):
        """Explicit decision: 'play cricket highlights' is classified as MEDIA_REQUEST.

        Requests for sports highlights/clips represent legitimate audio/video playback
        intent rather than physical activity, so the sport blocklist allows them through.
        """
        res = self.router.classify("play cricket highlights")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "cricket highlights")

    def test_negative_play_cricket(self):
        """Bare 'play cricket' is blocked from media playback by sport blocklist."""
        res = self.router.classify("play cricket")
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_play_cricket_match_highlights(self):
        """Singular 'play cricket match highlights' must route to MEDIA_REQUEST."""
        res = self.router.classify("play cricket match highlights")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "cricket match highlights")

    def test_play_cricket_matches_highlights(self):
        """Plural/unusual phrasing 'play cricket matches highlights' observation test."""
        res = self.router.classify("play cricket matches highlights")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "cricket matches highlights")

    def test_negative_repeated_four_times_disallowed(self):
        """4 repetitions exceed supported 2-3 limit and must not be normalized to media request."""
        res = self.router.classify("stop stop stop stop")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)

    def test_negative_mixed_commands_not_normalized(self):
        """Mixed control commands like 'stop pause' or 'pause stop' must not be normalized."""
        res1 = self.router.classify("stop pause")
        self.assertNotEqual(res1.intent, Intent.MEDIA_REQUEST)
        res2 = self.router.classify("pause stop")
        self.assertNotEqual(res2.intent, Intent.MEDIA_REQUEST)

    def test_negative_trailing_text_not_normalized(self):
        """Commands with arbitrary trailing text like 'stop playing games' must not be normalized."""
        res = self.router.classify("stop playing games")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)

    def test_negative_repeated_pause_the_meeting(self):
        """Repeated non-media phrase 'pause the meeting pause the meeting' must not route to MEDIA_REQUEST."""
        res = self.router.classify("pause the meeting pause the meeting")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertNotIn(res.entity, {"pause", "pause the meeting", "stop"})

    def test_negative_repeated_stop_talking_about_music(self):
        """Repeated non-media phrase 'stop talking about music stop talking about music' must not route to MEDIA_REQUEST."""
        res = self.router.classify("stop talking about music stop talking about music")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertNotIn(res.entity, {"stop", "stop talking about music", "pause"})

    def test_negative_mixed_pause_the_music_stop_the_music(self):
        """Mixed commands 'pause the music stop the music' must not be normalized or route to MEDIA_REQUEST."""
        res = self.router.classify("pause the music stop the music")
        self.assertNotEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertNotIn(res.entity, {"pause the music", "stop the music", "pause", "stop"})


    # =========================================================================
    # C. PRECEDENCE & UNCHANGED BEHAVIOR
    # =========================================================================

    def test_unchanged_can_you_search_for_starboy_and_play_it(self):
        """Verifies search precedence is preserved: retains WEB_SEARCH."""
        res = self.router.classify("can you search for Starboy and play it")
        self.assertEqual(res.intent, Intent.WEB_SEARCH)
        self.assertEqual(res.entity, "Starboy and play it")

    def test_unchanged_can_you_stop_the_music_outside_scope(self):
        """Verifies 'can you stop the music' classification is untouched (outside approved scope)."""
        res = self.router.classify("can you stop the music")
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_higher_priority_intents_not_intercepted(self):
        """Confirm vision, memory, system, search, and live-info intents are preserved."""
        # Vision
        self.assertEqual(self.router.classify("Describe what you see").intent, Intent.VISION_REQUEST)
        self.assertEqual(self.router.classify("Look at this").intent, Intent.VISION_REQUEST)
        # Memory
        self.assertEqual(self.router.classify("Remember that my favorite color is blue").intent, Intent.MEMORY_REQUEST)
        self.assertEqual(self.router.classify("What is my name?").intent, Intent.MEMORY_REQUEST)
        # System
        self.assertEqual(self.router.classify("battery level").intent, Intent.SYSTEM_COMMAND)
        # Live info
        self.assertEqual(self.router.classify("what is the weather today").intent, Intent.LIVE_INFORMATION)

    # =========================================================================
    # D. MEDIA-DISABLED FAIL-CLOSED BEHAVIOR
    # =========================================================================

    def test_media_disabled_i_want_you_to_play_star_boy(self):
        """Verifies 'I want you to play star boy' fails closed when media is disabled."""
        spoken_messages = []

        def fake_tts(text: str):
            spoken_messages.append(text)

        sound_mgr = SilentSoundManager()
        state_mgr = StateManager(sound_mgr)
        llm_mgr = LLMManager()

        orch_disabled = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt="ARIS Prompt",
            intent_router=self.router,
            media_agent=None,  # Disabled media
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=fake_tts,
        )

        orch_disabled.handle_request("I want you to play star boy")
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(spoken_messages[-1], "Media playback isn't available.")

    def test_disabled_media_repeated_stop_known_limitation(self):
        """Disabled-media behavior for repeated 'stop stop': known limitation fail-closed result.

        Expected behavior:
        1. 'stop stop' is normalized by the router to MEDIA_REQUEST with entity 'stop'.
        2. The disabled-media handler receives the original text 'stop stop' and normalized entity 'stop'.
        3. The handler's existing validation uses the original text, so suffix is 'stop', which is not in
           the disabled-media suffix allowlist.
        4. The response is 'Media playback isn't available.' rather than 'Nothing is playing right now.'
        5. No media-player method is invoked.

        This is an accepted known limitation, not a regression.
        """
        res = self.router.classify("stop stop")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(res.entity, "stop")

        spoken_messages = []

        def fake_tts(text: str):
            spoken_messages.append(text)

        sound_mgr = SilentSoundManager()
        state_mgr = StateManager(sound_mgr)
        llm_mgr = LLMManager()

        orch_disabled = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt="ARIS Prompt",
            intent_router=self.router,
            media_agent=None,  # Disabled media fixture
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=fake_tts,
        )

        orch_disabled.handle_request("stop stop")
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(spoken_messages[-1], "Media playback isn't available.")

    # =========================================================================
    # E. PATTERN INVARIANT CHECK
    # =========================================================================

    def test_resolve_stop_control_pattern_invariant(self):
        """Verifies _resolve_stop_control_pattern continues to find exactly 1 candidate."""
        pat = _resolve_stop_control_pattern()
        self.assertIsNotNone(pat)
        self.assertTrue(bool(pat.fullmatch("stop")))
        self.assertTrue(bool(pat.fullmatch("pause music")))
        self.assertTrue(bool(pat.fullmatch("resume music")))

    # =========================================================================
    # F. REAL HANDLER PATH EXACTLY-ONCE EXECUTION
    # =========================================================================

    def test_real_handler_repeated_stop_executes_stop_exactly_once(self):
        """Verifies 'stop stop' through the real Orchestrator handler path invokes stop() exactly once."""
        spoken_messages = []

        def fake_tts(text: str):
            spoken_messages.append(text)

        sound_mgr = SilentSoundManager()
        state_mgr = StateManager(sound_mgr)
        llm_mgr = LLMManager()
        tracking_media = TrackingMediaAgent()

        orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt="ARIS Prompt",
            intent_router=self.router,
            media_agent=tracking_media,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=fake_tts,
        )

        orch.handle_request("stop stop")
        self.assertEqual(tracking_media.stop_calls, 1)
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(spoken_messages[-1], "Music stopped.")

    def test_real_handler_repeated_stop_with_punctuation_executes_stop_exactly_once(self):
        """Verifies 'stop. stop.' through real Orchestrator handler invokes stop() exactly once."""
        spoken_messages = []

        def fake_tts(text: str):
            spoken_messages.append(text)

        sound_mgr = SilentSoundManager()
        state_mgr = StateManager(sound_mgr)
        llm_mgr = LLMManager()
        tracking_media = TrackingMediaAgent()

        orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt="ARIS Prompt",
            intent_router=self.router,
            media_agent=tracking_media,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=fake_tts,
        )

        orch.handle_request("stop. stop.")
        self.assertEqual(tracking_media.stop_calls, 1)
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(spoken_messages[-1], "Music stopped.")

    def test_real_handler_repeated_pause_executes_pause_exactly_once(self):
        """Verifies 'pause the music pause the music' invokes pause() exactly once."""
        spoken_messages = []

        def fake_tts(text: str):
            spoken_messages.append(text)

        sound_mgr = SilentSoundManager()
        state_mgr = StateManager(sound_mgr)
        llm_mgr = LLMManager()
        tracking_media = TrackingMediaAgent()
        tracking_media.mock_player._state = MediaState.PLAYING

        orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt="ARIS Prompt",
            intent_router=self.router,
            media_agent=tracking_media,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=fake_tts,
        )

        orch.handle_request("pause the music pause the music")
        self.assertEqual(tracking_media.pause_calls, 1)
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(spoken_messages[-1], "Music paused.")

    def test_real_handler_mixed_stop_pause_executes_neither_control(self):
        """Verifies 'stop the music pause' routes outside media and executes neither stop() nor pause()."""
        # 1. Record and verify router classification
        classification = self.router.classify("stop the music pause")
        self.assertNotEqual(classification.intent, Intent.MEDIA_REQUEST)
        self.assertEqual(classification.intent, Intent.GENERAL_LOCAL_QUERY)
        self.assertEqual(classification.entity, "stop the music pause")

        # 2. Exercise real Orchestrator.handle_request dispatch path with TrackingMediaAgent
        spoken_messages = []
        sound_mgr = SilentSoundManager()
        state_mgr = StateManager(sound_mgr)
        fake_llm = FakeLLMManager(canned="Mock response for general query.")
        tracking_media = TrackingMediaAgent()

        orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=fake_llm,
            system_prompt="ARIS Prompt",
            intent_router=self.router,
            media_agent=tracking_media,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=lambda msg: spoken_messages.append(msg),
        )

        orch.handle_request("stop the music pause")

        # 3. Assert control call counts are strictly zero
        self.assertEqual(tracking_media.stop_calls, 0)
        self.assertEqual(tracking_media.pause_calls, 0)

        # 4. Verify conversational fallback reached without media execution
        self.assertTrue(len(spoken_messages) >= 1)
        self.assertEqual(spoken_messages[-1], "Mock response for general query.")


if __name__ == "__main__":
    unittest.main()
