"""Regression, Grounding, and Provider-Branch Verification Suite for ARIS Live Information Path.

SCOPE AND METHODOLOGICAL LIMITATIONS:
These unit tests deterministically verify:
- Actual provider branches in WebSearchTool.search() (Tavily, Brave, DDGS) via mocked dependencies
- Bounded multi-result evidence formatting (per-snippet <= 500 chars, total <= 2500 chars)
- Provider schema compatibility and consistency with returned data
- Provider failure and empty-result handling across all three search backends
- Grounded prompt content and instructions (cannot-verify, anti-invention, mistaken premises, single-source hedging)
- Orchestrator integration and low-temperature parameter forwarding

CRITICAL NOTE:
These unit tests use test doubles (fakes/mocks) and verify deterministic structural
contracts and prompt construction. Prompt clauses (including single-source hedging and
cannot-verify instructions) represent prompt guidance only and DO NOT guarantee that Gemma,
Ollama, or any real-world LLM will follow them or avoid hallucinations. Real-model behavior
and factual reliability must be evaluated in separate live experiments.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch
import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import IntentRouter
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
    """Test double recording prompt messages and options passed to chat()."""
    def __init__(self, canned_response: str = "Verified response."):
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


class FakeSearchTool(WebSearchTool):
    """Test double providing deterministic search responses for orchestrator tests."""
    def __init__(self, canned_response: dict):
        super().__init__()
        self.canned_response = canned_response
        self.recorded_queries = []

    def search(self, query: str) -> dict:
        self.recorded_queries.append(query)
        return self.canned_response


class TestLiveInformationGrounding(unittest.TestCase):
    """Unit tests verifying evidence formatting, prompt grounding, and orchestrator handling."""

    def setUp(self):
        self.router = IntentRouter()
        self.sound_mgr = SilentSoundManager()
        self.state_mgr = StateManager(self.sound_mgr)
        self.llm = CapturingLLMManager()
        self.spoken_messages = []

    def _fake_tts(self, text: str):
        self.spoken_messages.append(text)

    # =========================================================================
    # 1. Evidence in later result (Result 2 or 3)
    # =========================================================================

    def test_evidence_formatting_includes_later_results_in_summary(self):
        """Verify evidence located in Result 2 or 3 is included in the summary passed to LLM."""
        raw_results = [
            {
                "title": "Chief Minister of Tamil Nadu - Wikipedia",
                "href": "https://en.wikipedia.org/wiki/Chief_Minister_of_Tamil_Nadu",
                "body": "The chief minister of Tamil Nadu is the head of government of Tamil Nadu.",
            },
            {
                "title": "C. Joseph Vijay - Wikipedia",
                "href": "https://en.wikipedia.org/wiki/C._Joseph_Vijay",
                "body": "Vijay was sworn in as chief minister of Tamil Nadu on 10 May 2026.",
            },
            {
                "title": "Ministers List 2026",
                "href": "https://example.com/ministers",
                "body": "Cabinet portfolios for Tamil Nadu 2026.",
            },
        ]
        summary = WebSearchTool._build_multi_result_summary("Who is the chief minister of Tamil Nadu?", raw_results)
        self.assertIn("C. Joseph Vijay", summary)
        self.assertIn("Vijay was sworn in as chief minister of Tamil Nadu on 10 May 2026.", summary)
        self.assertIn("[1] Chief Minister of Tamil Nadu", summary)
        self.assertIn("[2] C. Joseph Vijay", summary)
        self.assertIn("[3] Ministers List 2026", summary)

    # =========================================================================
    # 2. Generic definition only & Cannot-Verify Prompt Instruction
    # =========================================================================

    def test_prompt_content_unverified_instruction_on_generic_evidence(self):
        """Verify prompt contains explicit cannot-verify instruction when evidence is uninformative.
        
        Note: This verifies prompt construction contracts; it does not prove real LLM behavior.
        """
        generic_summary = (
            "SEARCH RESULTS for 'Who is the chief minister of Tamil Nadu?':\n"
            "[1] Chief Minister of Tamil Nadu - Wikipedia\n"
            "Snippet: The chief minister of Tamil Nadu is the head of government of the Indian state."
        )
        fake_search = FakeSearchTool({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Tamil Nadu?",
            "title": "Chief Minister of Tamil Nadu",
            "snippet": "The chief minister...",
            "results": [{"title": "Chief Minister", "body": "Generic definition"}],
            "summary": generic_summary,
        })
        net_agent = InternetAgent(search_tool=fake_search)
        net_agent.is_connected = lambda **kwargs: True

        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS Prompt",
            internet_agent=net_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=self._fake_tts,
        )

        orch.handle_request("Who is the chief minister of Tamil Nadu?")

        self.assertIsNotNone(self.llm.last_messages)
        system_msg = self.llm.last_messages[0]["content"]
        user_msg = self.llm.last_messages[1]["content"]

        self.assertIn("ONLY facts explicitly supported by the supplied search evidence", system_msg)
        self.assertIn("Never invent names, titles, dates, numbers", system_msg)
        self.assertIn("say that you cannot verify the answer", system_msg)
        self.assertIn("SEARCH EVIDENCE:\n" + generic_summary, user_msg)
        self.assertIn("User Question: Who is the chief minister of Tamil Nadu?", user_msg)

    # =========================================================================
    # 3. Mistaken premise instruction in prompt
    # =========================================================================

    def test_prompt_content_mistaken_premise_instruction(self):
        """Verify prompt instructs model to recognize and clarify mistaken premises."""
        milan_summary = (
            "SEARCH RESULTS for 'Who is the chief minister of Milano?':\n"
            "[1] Mayor of Milan - Wikipedia\n"
            "Snippet: The Mayor of Milan is the head of the city of Milan. Milan has no chief minister."
        )
        fake_search = FakeSearchTool({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Milano?",
            "title": "Mayor of Milan",
            "snippet": "The Mayor of Milan...",
            "results": [{"title": "Mayor of Milan", "body": "Milan has no chief minister"}],
            "summary": milan_summary,
        })
        net_agent = InternetAgent(search_tool=fake_search)
        net_agent.is_connected = lambda **kwargs: True

        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS Prompt",
            internet_agent=net_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=self._fake_tts,
        )

        orch.handle_request("Who is the chief minister of Milano?")

        system_msg = self.llm.last_messages[0]["content"]
        user_msg = self.llm.last_messages[1]["content"]

        self.assertIn("mistaken premise", system_msg)
        self.assertIn("SEARCH EVIDENCE:\n" + milan_summary, user_msg)
        self.assertIn("User Question: Who is the chief minister of Milano?", user_msg)

    # =========================================================================
    # 4. Single-source hedging instruction in prompt
    # =========================================================================

    def test_prompt_content_single_source_hedging_instruction(self):
        """Verify prompt explicitly instructs the model to qualify single-source claims with hedging.

        Note: This is prompt guidance and does not guarantee that a real LLM will follow it.
        """
        evidence_summary = (
            "SEARCH RESULTS for 'Who is the chief minister of Tamil Nadu?':\n"
            "[1] Single Source Report on Tamil Nadu\n"
            "Snippet: An independent researcher claims C. Joseph Vijay was sworn in as chief minister of Tamil Nadu in 2026."
        )
        fake_search = FakeSearchTool({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Tamil Nadu?",
            "title": "Single Source Report on Tamil Nadu",
            "snippet": "An independent researcher claims...",
            "results": [{"title": "Single Source Report on Tamil Nadu", "body": "An independent researcher claims C. Joseph Vijay was sworn in as chief minister of Tamil Nadu in 2026."}],
            "summary": evidence_summary,
        })
        net_agent = InternetAgent(search_tool=fake_search)
        net_agent.is_connected = lambda **kwargs: True

        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS Prompt",
            internet_agent=net_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=self._fake_tts,
        )

        orch.handle_request("Who is the chief minister of Tamil Nadu?")

        system_msg = self.llm.last_messages[0]["content"]
        self.assertIn("According to one source...", system_msg)
        self.assertIn("When only one source supports a factual claim", system_msg)
        self.assertIn("do not imply that a claim is true merely because it appears in a source", system_msg)

    # =========================================================================
    # 5. Schema compatibility & Speech forwarding
    # =========================================================================

    def test_schema_compatibility_and_orchestrator_speech_forwarding(self):
        """Verify public schema fields are preserved and synthesized speech is forwarded."""
        fake_res = {
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Tamil Nadu?",
            "title": "Chief Minister of Tamil Nadu",
            "snippet": "Vijay was sworn in on 10 May 2026.",
            "results": [
                {"title": "Chief Minister of Tamil Nadu", "body": "Vijay was sworn in on 10 May 2026."},
            ],
            "summary": "SEARCH RESULTS for 'Who is the chief minister of Tamil Nadu?':\n[1] Chief Minister of Tamil Nadu\nSnippet: Vijay was sworn in on 10 May 2026.",
        }
        for key in ("status", "source", "query", "title", "snippet", "results", "summary"):
            self.assertIn(key, fake_res)

        fake_search = FakeSearchTool(fake_res)
        net_agent = InternetAgent(search_tool=fake_search)
        net_agent.is_connected = lambda **kwargs: True

        capturing_llm = CapturingLLMManager(canned_response="The chief minister is C. Joseph Vijay.")
        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=capturing_llm,
            system_prompt="ARIS Prompt",
            internet_agent=net_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=self._fake_tts,
        )

        orch.handle_request("Who is the chief minister of Tamil Nadu?")
        self.assertEqual(len(self.spoken_messages), 1)
        self.assertEqual(self.spoken_messages[0], "The chief minister is C. Joseph Vijay.")

    # =========================================================================
    # 6. Low temperature parameter forwarding
    # =========================================================================

    def test_temperature_option_passed_to_chat(self):
        """Verify live-information synthesis passes options={'temperature': 0.1} to chat()."""
        fake_search = FakeSearchTool({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Tamil Nadu?",
            "title": "Chief Minister of Tamil Nadu",
            "snippet": "Info",
            "results": [{"title": "Chief Minister of Tamil Nadu", "body": "Info"}],
            "summary": "SEARCH RESULTS for 'Who is the chief minister of Tamil Nadu?':\n[1] Chief Minister of Tamil Nadu\nSnippet: Info",
        })
        net_agent = InternetAgent(search_tool=fake_search)
        net_agent.is_connected = lambda **kwargs: True

        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS Prompt",
            internet_agent=net_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=self._fake_tts,
        )

        orch.handle_request("Who is the chief minister of Tamil Nadu?")
        self.assertIsNotNone(self.llm.last_options)
        self.assertEqual(self.llm.last_options.get("temperature"), 0.1)

    # =========================================================================
    # 7. REAL PROVIDER BRANCH TESTS: TAVILY (Success, Bounds, Failure, Empty)
    # =========================================================================

    @patch("tools.web_search.requests.post")
    def test_real_tavily_branch_success_and_bounds(self, mock_post):
        """Verify the actual Tavily branch through WebSearchTool.search() enforces multi-result & caps."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key=None, max_results=3)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "answer": "Direct answer from Tavily.",
            "results": [
                {
                    "title": "Tavily Doc 1",
                    "url": "https://tavily1.com",
                    "content": "First document body. " + "T" * 700,  # Oversized snippet > 500 chars
                },
                {
                    "title": "Tavily Doc 2",
                    "url": "https://tavily2.com",
                    "content": "Second document body. " + "U" * 700,  # Oversized snippet > 500 chars
                },
                {
                    "title": "Tavily Doc 3",
                    "url": "https://tavily3.com",
                    "content": "Third document body. " + "V" * 700,  # Oversized snippet > 500 chars
                },
            ],
        }
        mock_post.return_value = mock_resp

        res = tool.search("Who is the chief minister of Tamil Nadu?")

        # 1. Assert mocked HTTP dependency was called
        mock_post.assert_called_once()
        self.assertEqual(mock_post.call_args[0][0], tool.tavily_endpoint)

        # 2. Status and source contract
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["source"], "tavily")

        # 3. Public schema keys
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

        # 4. Multi-result inclusion (multiple distinct results present)
        summary = res["summary"]
        self.assertIn("Direct Answer: Direct answer from Tavily.", summary)
        self.assertIn("[1] Tavily Doc 1", summary)
        self.assertIn("[2] Tavily Doc 2", summary)
        self.assertIn("[3] Tavily Doc 3", summary)

        # 5. Length limits: per-snippet <= 500 chars, total <= 2500 chars
        self.assertNotIn("T" * 501, summary)
        self.assertIn("T" * 450, summary)
        self.assertNotIn("U" * 501, summary)
        self.assertNotIn("V" * 501, summary)
        self.assertLessEqual(len(summary), 2500)

        # 6. Consistency with mock
        self.assertEqual(len(res["results"]), 3)
        self.assertEqual(res["title"], "Tavily Doc 1")

    @patch("tools.web_search.requests.post")
    def test_real_tavily_branch_failure_http_error(self, mock_post):
        """Verify real Tavily branch handles HTTP 500 cleanly without fabricating results."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key=None, max_results=3)

        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"
        mock_post.return_value = mock_resp

        # Patch DDGS to None so failure falls through to empty state without secondary fallback
        with patch("tools.web_search.DDGS", None):
            res = tool.search("test error query")

        mock_post.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "tavily")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No results found", res["summary"])

    @patch("tools.web_search.requests.post")
    def test_real_tavily_branch_failure_exception(self, mock_post):
        """Verify real Tavily branch catches network exceptions cleanly without crash or fabricated answer."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key=None, max_results=3)
        mock_post.side_effect = requests.RequestException("Connection timed out")

        with patch("tools.web_search.DDGS", None):
            res = tool.search("test exception query")

        mock_post.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "tavily")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No results found", res["summary"])

    @patch("tools.web_search.requests.post")
    def test_real_tavily_branch_empty_results(self, mock_post):
        """Verify real Tavily branch returning zero results returns empty status without fabrication."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key=None, max_results=3)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"answer": "", "results": []}
        mock_post.return_value = mock_resp

        res = tool.search("test empty query")

        mock_post.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "tavily")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No usable results found", res["summary"])

    # =========================================================================
    # 8. REAL PROVIDER BRANCH TESTS: BRAVE (Success, Bounds, Failure, Empty)
    # =========================================================================

    @patch("tools.web_search.requests.get")
    def test_real_brave_branch_success_and_bounds(self, mock_get):
        """Verify the actual Brave branch through WebSearchTool.search() enforces multi-result & caps."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key="mock-brave-key", max_results=3)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "web": {
                "results": [
                    {
                        "title": "Brave Page 1",
                        "url": "https://brave1.com",
                        "description": "Brave snippet 1. " + "B" * 700,  # Oversized > 500 chars
                    },
                    {
                        "title": "Brave Page 2",
                        "url": "https://brave2.com",
                        "description": "Brave snippet 2. " + "C" * 700,  # Oversized > 500 chars
                    },
                    {
                        "title": "Brave Page 3",
                        "url": "https://brave3.com",
                        "description": "Brave snippet 3. " + "D" * 700,  # Oversized > 500 chars
                    },
                ]
            }
        }
        mock_get.return_value = mock_resp

        res = tool.search("Who is the current Prime Minister of India?")

        # 1. Assert mocked HTTP dependency was called
        mock_get.assert_called_once()
        self.assertEqual(mock_get.call_args[0][0], tool.brave_endpoint)
        self.assertEqual(mock_get.call_args[1]["headers"]["X-Subscription-Token"], "mock-brave-key")

        # 2. Status and source contract
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["source"], "brave")

        # 3. Public schema keys
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

        # 4. Multi-result inclusion
        summary = res["summary"]
        self.assertIn("[1] Brave Page 1", summary)
        self.assertIn("[2] Brave Page 2", summary)
        self.assertIn("[3] Brave Page 3", summary)

        # 5. Length limits: per-snippet <= 500 chars, total <= 2500 chars
        self.assertNotIn("B" * 501, summary)
        self.assertIn("B" * 450, summary)
        self.assertNotIn("C" * 501, summary)
        self.assertNotIn("D" * 501, summary)
        self.assertLessEqual(len(summary), 2500)

        # 6. Consistency with mock
        self.assertEqual(len(res["results"]), 3)
        self.assertEqual(res["title"], "Brave Page 1")

    @patch("tools.web_search.requests.get")
    def test_real_brave_branch_failure_http_error(self, mock_get):
        """Verify real Brave branch handles HTTP 403 cleanly without fabricating results."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key="mock-brave-key", max_results=3)

        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.text = "Forbidden"
        mock_get.return_value = mock_resp

        with patch("tools.web_search.DDGS", None):
            res = tool.search("brave error query")

        mock_get.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "brave")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No results found", res["summary"])

    @patch("tools.web_search.requests.get")
    def test_real_brave_branch_failure_exception(self, mock_get):
        """Verify real Brave branch catches network exceptions cleanly without crash."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key="mock-brave-key", max_results=3)
        mock_get.side_effect = requests.RequestException("Brave API timeout")

        with patch("tools.web_search.DDGS", None):
            res = tool.search("brave timeout query")

        mock_get.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "brave")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No results found", res["summary"])

    @patch("tools.web_search.requests.get")
    def test_real_brave_branch_empty_results(self, mock_get):
        """Verify real Brave branch returning zero results returns empty status without fabrication."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key="mock-brave-key", max_results=3)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"web": {"results": []}}
        mock_get.return_value = mock_resp

        res = tool.search("brave empty query")

        mock_get.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "brave")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No usable results found", res["summary"])

    # =========================================================================
    # 9. REAL PROVIDER BRANCH TESTS: DDGS (Success, Bounds, Failure, Empty)
    # =========================================================================

    def test_real_ddgs_branch_success_and_bounds(self):
        """Verify the actual DDGS fallback branch through WebSearchTool.search() enforces multi-result & caps."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key=None, max_results=3)

        mock_ddgs_instance = MagicMock()
        mock_ddgs_instance.text.return_value = [
            {
                "title": "DDGS Doc 1",
                "href": "https://duck1.com",
                "body": "First duck snippet. " + "D" * 700,  # Oversized > 500 chars
            },
            {
                "title": "DDGS Doc 2",
                "href": "https://duck2.com",
                "body": "Second duck snippet. " + "E" * 700,  # Oversized > 500 chars
            },
            {
                "title": "DDGS Doc 3",
                "href": "https://duck3.com",
                "body": "Third duck snippet. " + "F" * 700,  # Oversized > 500 chars
            },
        ]

        mock_ddgs_cls = MagicMock()
        mock_ddgs_cls.return_value.__enter__.return_value = mock_ddgs_instance

        with patch("tools.web_search.DDGS", mock_ddgs_cls):
            res = tool.search("Who is the chief minister of Karnataka?")

        # 1. Assert mocked DDGS client was called
        mock_ddgs_instance.text.assert_called_once_with("Who is the chief minister of Karnataka?", max_results=3)

        # 2. Status and source contract
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["source"], "fallback")

        # 3. Public schema keys
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

        # 4. Multi-result inclusion
        summary = res["summary"]
        self.assertIn("[1] DDGS Doc 1", summary)
        self.assertIn("[2] DDGS Doc 2", summary)
        self.assertIn("[3] DDGS Doc 3", summary)

        # 5. Length limits: per-snippet <= 500 chars, total <= 2500 chars
        self.assertNotIn("D" * 501, summary)
        self.assertIn("D" * 450, summary)
        self.assertNotIn("E" * 501, summary)
        self.assertNotIn("F" * 501, summary)
        self.assertLessEqual(len(summary), 2500)

        # 6. Consistency with mock
        self.assertEqual(len(res["results"]), 3)
        self.assertEqual(res["title"], "DDGS Doc 1")

    def test_real_ddgs_branch_failure_exception(self):
        """Verify real DDGS branch catches internal exceptions cleanly without crash."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key=None, max_results=3)

        mock_ddgs_instance = MagicMock()
        mock_ddgs_instance.text.side_effect = Exception("DuckDuckGo 202 Ratelimit")
        mock_ddgs_cls = MagicMock()
        mock_ddgs_cls.return_value.__enter__.return_value = mock_ddgs_instance

        with patch("tools.web_search.DDGS", mock_ddgs_cls):
            res = tool.search("ddgs ratelimit query")

        mock_ddgs_instance.text.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "fallback")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No results found", res["summary"])

    def test_real_ddgs_branch_empty_results(self):
        """Verify real DDGS branch returning zero results returns empty status without fabrication."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key=None, max_results=3)

        mock_ddgs_instance = MagicMock()
        mock_ddgs_instance.text.return_value = []
        mock_ddgs_cls = MagicMock()
        mock_ddgs_cls.return_value.__enter__.return_value = mock_ddgs_instance

        with patch("tools.web_search.DDGS", mock_ddgs_cls):
            res = tool.search("ddgs empty query")

        mock_ddgs_instance.text.assert_called_once()
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "fallback")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})
        self.assertIn("No usable results found", res["summary"])

    def test_empty_query_returns_full_schema(self):
        """Verify empty query returns all seven public schema keys with empty status."""
        tool = WebSearchTool()
        res = tool.search("   ")
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["source"], "")
        self.assertEqual(res["query"], "")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(res["summary"], "")
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

    # =========================================================================
    # 10. MANDATORY FALLBACK-CHAIN TESTS (A, B, C, D)
    # =========================================================================

    @patch("tools.web_search.requests.get")
    @patch("tools.web_search.requests.post")
    def test_fallback_chain_tavily_fails_brave_succeeds(self, mock_post, mock_get):
        """Test A: Tavily fails, Brave succeeds - fallback chain selects Brave and returns its evidence."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key="mock-brave-key", max_results=3)

        # Tavily fails with HTTP 500
        mock_post_resp = MagicMock()
        mock_post_resp.status_code = 500
        mock_post_resp.text = "Internal Server Error"
        mock_post.return_value = mock_post_resp

        # Brave succeeds with distinctive results
        mock_get_resp = MagicMock()
        mock_get_resp.status_code = 200
        mock_get_resp.json.return_value = {
            "web": {
                "results": [
                    {
                        "title": "Brave Distinctive Result 1",
                        "url": "https://brave.com/distinctive1",
                        "description": "Distinctive Brave evidence about quantum computing.",
                    },
                    {
                        "title": "Brave Distinctive Result 2",
                        "url": "https://brave.com/distinctive2",
                        "description": "Second distinctive Brave snippet.",
                    },
                    {
                        "title": "Brave Distinctive Result 3",
                        "url": "https://brave.com/distinctive3",
                        "description": "Third distinctive Brave snippet.",
                    },
                ]
            }
        }
        mock_get.return_value = mock_get_resp

        res = tool.search("quantum computing")

        # Assertions
        mock_post.assert_called_once()
        mock_get.assert_called_once()
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["source"], "brave")
        self.assertEqual(res["title"], "Brave Distinctive Result 1")
        self.assertIn("Distinctive Brave evidence about quantum computing.", res["snippet"])
        self.assertEqual(len(res["results"]), 3)
        self.assertEqual(res["results"][0]["title"], "Brave Distinctive Result 1")
        self.assertIn("Distinctive Brave evidence about quantum computing.", res["summary"])
        self.assertNotIn("Tavily", res["summary"])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

    @patch("tools.web_search.requests.get")
    @patch("tools.web_search.requests.post")
    def test_fallback_chain_tavily_and_brave_fail_ddgs_succeeds(self, mock_post, mock_get):
        """Test B: Tavily and Brave fail, DDGS succeeds - fallback chain selects DDGS."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key="mock-brave-key", max_results=3)

        # Tavily fails with exception
        mock_post.side_effect = requests.RequestException("Tavily connection timed out")

        # Brave fails with HTTP 403
        mock_get_resp = MagicMock()
        mock_get_resp.status_code = 403
        mock_get_resp.text = "Forbidden"
        mock_get.return_value = mock_get_resp

        # DDGS succeeds with distinctive evidence
        mock_ddgs_instance = MagicMock()
        mock_ddgs_instance.text.return_value = [
            {
                "title": "DDGS Distinctive Result 1",
                "href": "https://ddg.com/distinctive1",
                "body": "Distinctive DuckDuckGo evidence about fusion power.",
            },
            {
                "title": "DDGS Distinctive Result 2",
                "href": "https://ddg.com/distinctive2",
                "body": "Second distinctive DDGS snippet.",
            },
            {
                "title": "DDGS Distinctive Result 3",
                "href": "https://ddg.com/distinctive3",
                "body": "Third distinctive DDGS snippet.",
            },
        ]
        mock_ddgs_cls = MagicMock()
        mock_ddgs_cls.return_value.__enter__.return_value = mock_ddgs_instance

        with patch("tools.web_search.DDGS", mock_ddgs_cls):
            res = tool.search("fusion power")

        mock_post.assert_called_once()
        mock_get.assert_called_once()
        mock_ddgs_instance.text.assert_called_once()
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["source"], "fallback")
        self.assertEqual(res["title"], "DDGS Distinctive Result 1")
        self.assertIn("Distinctive DuckDuckGo evidence about fusion power.", res["snippet"])
        self.assertEqual(len(res["results"]), 3)
        self.assertEqual(res["results"][0]["title"], "DDGS Distinctive Result 1")
        self.assertIn("Distinctive DuckDuckGo evidence about fusion power.", res["summary"])
        self.assertNotIn("Tavily", res["summary"])
        self.assertNotIn("Brave", res["summary"])
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

    @patch("tools.web_search.requests.get")
    @patch("tools.web_search.requests.post")
    def test_fallback_chain_all_providers_fail(self, mock_post, mock_get):
        """Test C: All providers fail - asserts order of calls and exact original empty status."""
        tool = WebSearchTool(tavily_api_key="mock-tavily-key", brave_api_key="mock-brave-key", max_results=3)

        call_order = []

        def fake_post(*args, **kwargs):
            call_order.append("tavily")
            resp = MagicMock()
            resp.status_code = 500
            resp.text = "Internal Server Error"
            return resp

        def fake_get(*args, **kwargs):
            call_order.append("brave")
            resp = MagicMock()
            resp.status_code = 502
            resp.text = "Bad Gateway"
            return resp

        mock_post.side_effect = fake_post
        mock_get.side_effect = fake_get

        mock_ddgs_instance = MagicMock()
        def fake_ddgs(*args, **kwargs):
            call_order.append("ddgs")
            raise Exception("DuckDuckGo 202 Ratelimit")
        mock_ddgs_instance.text.side_effect = fake_ddgs

        mock_ddgs_cls = MagicMock()
        mock_ddgs_cls.return_value.__enter__.return_value = mock_ddgs_instance

        with patch("tools.web_search.DDGS", mock_ddgs_cls):
            res = tool.search("superconductor room temperature")

        # 1. Assert call order: Tavily -> Brave -> DDGS
        self.assertEqual(call_order, ["tavily", "brave", "ddgs"])

        # 2. Assert exact original status contract: "empty"
        self.assertEqual(res["status"], "empty")

        # 3. Assert failure values
        self.assertEqual(res["source"], "fallback")
        self.assertEqual(res["title"], "")
        self.assertEqual(res["snippet"], "")
        self.assertEqual(res["results"], [])
        self.assertEqual(res["summary"], "No results found for 'superconductor room temperature'.")
        self.assertEqual(set(res.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

    @patch("tools.web_search.requests.get")
    @patch("tools.web_search.requests.post")
    def test_fallback_chain_no_api_keys_configured(self, mock_post, mock_get):
        """Test D: No API keys configured - Tavily and Brave skipped; DDGS used if available, or empty if not."""
        tool = WebSearchTool(tavily_api_key=None, brave_api_key=None, max_results=3)
        tool.tavily_api_key = None
        tool.brave_api_key = None

        # Scenario 1: DDGS is available
        mock_ddgs_instance = MagicMock()
        mock_ddgs_instance.text.return_value = [
            {
                "title": "DDGS Keyless Result",
                "href": "https://ddg.com/keyless",
                "body": "Result retrieved without any API keys.",
            }
        ]
        mock_ddgs_cls = MagicMock()
        mock_ddgs_cls.return_value.__enter__.return_value = mock_ddgs_instance

        with patch("tools.web_search.DDGS", mock_ddgs_cls):
            res_ddgs = tool.search("keyless query")

        mock_post.assert_not_called()
        mock_get.assert_not_called()
        mock_ddgs_instance.text.assert_called_once()
        self.assertEqual(res_ddgs["status"], "success")
        self.assertEqual(res_ddgs["source"], "fallback")
        self.assertEqual(res_ddgs["title"], "DDGS Keyless Result")
        self.assertEqual(len(res_ddgs["results"]), 1)
        self.assertEqual(set(res_ddgs.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})

        # Scenario 2: DDGS is unavailable (DDGS is None)
        with patch("tools.web_search.DDGS", None):
            res_no_ddgs = tool.search("keyless query without ddgs")

        mock_post.assert_not_called()
        mock_get.assert_not_called()
        self.assertEqual(res_no_ddgs["status"], "empty")
        self.assertEqual(res_no_ddgs["source"], "")
        self.assertEqual(res_no_ddgs["title"], "")
        self.assertEqual(res_no_ddgs["snippet"], "")
        self.assertEqual(res_no_ddgs["results"], [])
        self.assertEqual(res_no_ddgs["summary"], "No results found for 'keyless query without ddgs'.")
        self.assertEqual(set(res_no_ddgs.keys()), {"status", "source", "query", "title", "snippet", "results", "summary"})


if __name__ == "__main__":
    unittest.main()
