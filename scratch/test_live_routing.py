"""Focused test suite for live-information intent routing and orchestrator dispatch.

Tests:
1. Deterministic classification of rows 1-12 and 3B variations.
2. End-to-end dispatch through Orchestrator.handle_request using REAL IntentRouter
   and REAL Orchestrator, with external doubles (SilentSoundManager, CapturingLLMManager,
   FakeSearchTool, TrackingMediaAgent, TrackingVisionAgent).
3. Call-count assertions on search tool and spies on _handle_media_request,
   _handle_vision_request, and _handle_memory_request.
4. Verbatim query capture for internet search invocations.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import Intent, IntentRouter
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import StateManager, SoundManager
from agents.internet_agent import InternetAgent
from tools.web_search import WebSearchTool


class SilentSoundManager(SoundManager):
    """Silent sound manager stub for test isolation."""
    def play_sound(self, file_path): pass
    def start_thinking_sound_loop(self): pass
    def stop_thinking_sound_loop(self): pass


class CapturingLLMManager:
    """Test double capturing messages sent to chat() or chat_stream()."""
    def __init__(self, canned_response: str = "Verified response from evidence."):
        self.canned_response = canned_response
        self.text_model = "test-text-model"
        self.vision_model = "test-vision-model"
        self.last_messages = None
        self.last_model = None
        self.last_options = None
        self.call_count = 0

    def chat(self, messages: list, model: str = None, options: dict = None) -> str:
        self.call_count += 1
        self.last_messages = messages
        self.last_model = model or self.text_model
        self.last_options = options
        return self.canned_response

    def chat_stream(self, messages: list, model: str = None):
        self.call_count += 1
        self.last_messages = messages
        self.last_model = model or self.text_model
        yield {"message": {"content": self.canned_response}}


class FakeSearchTool(WebSearchTool):
    """Test double recording verbatim search queries and returning canned summary."""
    def __init__(self):
        super().__init__()
        self.recorded_queries = []

    def search(self, query: str) -> dict:
        self.recorded_queries.append(query)
        return {
            "status": "success",
            "source": "fake_search",
            "query": query,
            "title": f"Results for {query}",
            "snippet": f"Summary details regarding {query}",
            "results": [{"title": f"Info: {query}", "body": f"Detailed factual evidence for {query}."}],
            "summary": f"SEARCH EVIDENCE for {query}:\n[1] Factual details about {query}.",
        }


class TestLiveRoutingClassification(unittest.TestCase):
    """Classification tests for rows 1-12 and 3B variations."""

    def setUp(self):
        self.router = IntentRouter()

    def test_row_01_target_live_information(self):
        # Whisper transcript: dropped plural and extra article
        res = self.router.classify("What are the latest development in the Java?")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)
        self.assertEqual(res.classification_method, "deterministic")

    def test_row_02_target_live_information(self):
        res = self.router.classify("What are the latest developments in Java?")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)
        self.assertEqual(res.classification_method, "deterministic")

    def test_row_03_target_live_information(self):
        res = self.router.classify("What are the latest developments in Python?")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)
        self.assertEqual(res.classification_method, "deterministic")

    def test_row_04_target_live_information(self):
        res = self.router.classify("Show me the latest AI research papers.")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)
        self.assertEqual(res.classification_method, "deterministic")

    def test_row_05_target_live_information(self):
        res = self.router.classify("What are the recent developments in React?")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)
        self.assertEqual(res.classification_method, "deterministic")

    def test_row_06_keep_baseline_media_request(self):
        res = self.router.classify("play the latest songs by The Weeknd")
        self.assertEqual(res.intent, Intent.MEDIA_REQUEST)

    def test_row_07_keep_baseline_general_local_query(self):
        res = self.router.classify("what is the latest version of my notes")
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_row_08_keep_baseline_memory_request(self):
        res = self.router.classify("remember the latest thing I said")
        self.assertEqual(res.intent, Intent.MEMORY_REQUEST)

    def test_row_09_keep_baseline_system_command(self):
        res = self.router.classify("what time is it")
        self.assertEqual(res.intent, Intent.SYSTEM_COMMAND)

    def test_row_10_keep_baseline_web_search(self):
        res = self.router.classify("search for the latest Java news")
        self.assertEqual(res.intent, Intent.WEB_SEARCH)

    def test_row_11_keep_baseline_general_local_query(self):
        res = self.router.classify("what is Java?")
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_row_12_keep_baseline_general_local_query(self):
        res = self.router.classify("explain Java loops")
        self.assertEqual(res.intent, Intent.GENERAL_LOCAL_QUERY)

    def test_step_3b_variation_01(self):
        res = self.router.classify("what are the latest developments in the java")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_step_3b_variation_02(self):
        res = self.router.classify("what's the latest development in Java")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_negative_topicless_01_latest_research_papers(self):
        res = self.router.classify("What are the latest research papers?")
        self.assertNotEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_negative_topicless_02_any_new_updates(self):
        res = self.router.classify("any new updates")
        self.assertNotEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_negative_topicless_03_new_version_updates(self):
        res = self.router.classify("new version updates")
        self.assertNotEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_negative_topicless_04_latest_news_updates(self):
        res = self.router.classify("latest news updates")
        self.assertNotEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_legitimate_latest_news_in_india(self):
        res = self.router.classify("latest news in India")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)

    def test_legitimate_latest_news_about_java(self):
        res = self.router.classify("latest news about Java")
        self.assertEqual(res.intent, Intent.LIVE_INFORMATION)


class TestLiveRoutingDispatch(unittest.TestCase):
    """End-to-end dispatch tests using REAL IntentRouter and REAL Orchestrator."""

    def setUp(self):
        self.router = IntentRouter()
        self.search_tool = FakeSearchTool()
        self.net_agent = InternetAgent(search_tool=self.search_tool)
        self.net_agent.is_connected = lambda **kwargs: True

        self.sound_mgr = SilentSoundManager()
        self.state_mgr = StateManager(self.sound_mgr)
        self.llm = CapturingLLMManager()

        self.media_agent = MagicMock()
        self.media_agent.play_query.return_value = "Playing track."
        self.vision_agent = MagicMock()
        self.vision_agent.analyze_image.return_value = "Vision description."
        self.vision_agent.capture_and_analyze.return_value = "Vision capture description."

        self.spoken = []
        self.orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS System Prompt",
            internet_agent=self.net_agent,
            media_agent=self.media_agent,
            vision_agent=self.vision_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=lambda text: self.spoken.append(text),
        )

    def _dispatch_and_spy(self, text: str):
        with patch.object(self.orch, "_handle_media_request", wraps=self.orch._handle_media_request) as spy_media, \
             patch.object(self.orch, "_handle_vision_request", wraps=self.orch._handle_vision_request) as spy_vision, \
             patch.object(self.orch, "_handle_memory_request", wraps=self.orch._handle_memory_request) as spy_memory:
            self.orch.handle_request(text)
            return spy_media, spy_vision, spy_memory

    def test_dispatch_rows_1_to_5_live_information(self):
        cases = [
            (1, "What are the latest development in the Java?", "java"),
            (2, "What are the latest developments in Java?", "java"),
            (3, "What are the latest developments in Python?", "python"),
            (4, "Show me the latest AI research papers.", "ai"),
            (5, "What are the recent developments in React?", "react"),
        ]

        for row_num, text, topic_word in cases:
            with self.subTest(row=row_num, text=text):
                self.search_tool.recorded_queries.clear()
                self.llm.call_count = 0
                self.llm.last_messages = None
                self.media_agent.reset_mock()
                self.vision_agent.reset_mock()

                # Router classification
                res = self.router.classify(text)
                self.assertEqual(res.intent, Intent.LIVE_INFORMATION)

                # Dispatch
                spy_media, spy_vision, spy_memory = self._dispatch_and_spy(text)

                # Search called EXACTLY ONCE
                self.assertEqual(len(self.search_tool.recorded_queries), 1)
                verbatim_query = self.search_tool.recorded_queries[0]
                print(f"[TEST_DISPATCH_QUERY] Row {row_num}: verbatim search query = {verbatim_query!r}")

                # Query contains topic word case-insensitively
                self.assertIn(topic_word.lower(), verbatim_query.lower())

                # LLM received evidence block
                self.assertIsNotNone(self.llm.last_messages)
                user_msg = self.llm.last_messages[1]["content"]
                self.assertIn("SEARCH EVIDENCE:", user_msg)

                # Handlers called ZERO times
                self.assertEqual(spy_media.call_count, 0)
                self.assertEqual(spy_vision.call_count, 0)
                self.assertEqual(spy_memory.call_count, 0)

                # Fake agents called ZERO times
                self.assertEqual(len(self.media_agent.method_calls), 0)
                self.assertEqual(len(self.vision_agent.method_calls), 0)

    def test_dispatch_row_10_web_search(self):
        text = "search for the latest Java news"
        self.search_tool.recorded_queries.clear()
        self.llm.call_count = 0
        self.media_agent.reset_mock()
        self.vision_agent.reset_mock()

        res = self.router.classify(text)
        self.assertEqual(res.intent, Intent.WEB_SEARCH)

        spy_media, spy_vision, spy_memory = self._dispatch_and_spy(text)

        self.assertEqual(len(self.search_tool.recorded_queries), 1)
        verbatim_query = self.search_tool.recorded_queries[0]
        print(f"[TEST_DISPATCH_QUERY] Row 10: verbatim search query = {verbatim_query!r}")
        self.assertIn("java", verbatim_query.lower())

        self.assertEqual(spy_media.call_count, 0)
        self.assertEqual(spy_vision.call_count, 0)
        self.assertEqual(spy_memory.call_count, 0)
        self.assertEqual(len(self.media_agent.method_calls), 0)
        self.assertEqual(len(self.vision_agent.method_calls), 0)

    def test_dispatch_rows_6_to_9_11_12_zero_searches(self):
        zero_search_cases = [
            (6, "play the latest songs by The Weeknd", Intent.MEDIA_REQUEST),
            (7, "what is the latest version of my notes", Intent.GENERAL_LOCAL_QUERY),
            (8, "remember the latest thing I said", Intent.MEMORY_REQUEST),
            (9, "what time is it", Intent.SYSTEM_COMMAND),
            (11, "what is Java?", Intent.GENERAL_LOCAL_QUERY),
            (12, "explain Java loops", Intent.GENERAL_LOCAL_QUERY),
        ]

        for row_num, text, expected_intent in zero_search_cases:
            with self.subTest(row=row_num, text=text):
                self.search_tool.recorded_queries.clear()
                res = self.router.classify(text)
                self.assertEqual(res.intent, expected_intent)

                self._dispatch_and_spy(text)
                self.assertEqual(
                    len(self.search_tool.recorded_queries),
                    0,
                    f"Row {row_num} ({text}) triggered unexpected search call",
                )


if __name__ == "__main__":
    unittest.main()
