"""Focused offline regression test suite for ARIS Search Evidence Relevance Gate.

Verifies:
1. Direct rule evaluation in check_search_relevance():
   - "practicum" vs Isle of Man evidence -> reject.
   - "Atlantis" vs Isle of Man evidence -> reject.
   - "Karnataka" query with Karnataka evidence -> accept.
   - Non-exact phrasing (e.g. "head of government of Tamil Nadu", "California's") -> accept.
   - Topic/news queries (e.g. React developments) -> accept.
   - Empty, whitespace, header-only, or unusable search summaries -> reject safely.
2. End-to-end Orchestrator dispatch via test doubles:
   - Oct 20 incident ("chief minister of the practicum"): Gate halts synthesis, LLM is NOT called,
     and ARIS speaks a clear verification failure message.
   - Fictional/unsupported jurisdiction ("Atlantis"): Same rejection behavior.
   - Valid jurisdiction ("Karnataka"): Gate accepts, LLM is called, single-source hedging preserved.
   - Handled safely when search returns empty without crashing.

Note:
This gate checks relevance and support signals only; it does not verify factual truth.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator, check_search_relevance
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
    """Test double recording messages passed to chat()."""
    def __init__(self, canned_response: str = "Verified answer from search evidence."):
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
    """Test double returning deterministic canned search responses."""
    def __init__(self, canned_response: dict):
        super().__init__()
        self.canned_response = canned_response
        self.recorded_queries = []

    def search(self, query: str) -> dict:
        self.recorded_queries.append(query)
        return self.canned_response


class TestSearchRelevanceGateRule(unittest.TestCase):
    """Unit tests verifying check_search_relevance() deterministic contracts."""

    def setUp(self):
        self.isle_of_man_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of the practicum?':\n"
            "[1] Chief Minister of the Isle of Man - Wikipedia\n"
            "Snippet: The Chief Minister of the Isle of Man is the person who is the executive head "
            "of the Isle of Man Government."
        )

        self.karnataka_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Karnataka?':\n"
            "[1] Siddaramaiah - Wikipedia\n"
            "Snippet: Siddaramaiah is an Indian politician who is the current Chief Minister of Karnataka since 2023."
        )

        self.tamil_nadu_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Tamil Nadu?':\n"
            "[1] C. Joseph Vijay - Wikipedia\n"
            "Snippet: Vijay was sworn in as head of government of Tamil Nadu in May 2026."
        )

        self.california_evidence = (
            "SEARCH RESULTS for 'Who is the governor of California?':\n"
            "[1] Gavin Newsom - Wikipedia\n"
            "Snippet: Newsom serves as California's 40th governor."
        )

        self.react_evidence = (
            "SEARCH RESULTS for 'What are the latest developments in React?':\n"
            "[1] React 19 Release Notes\n"
            "Snippet: The frontend library React introduced React Server Components and compiler improvements."
        )

    # 1. October 20 Primary Regression: "practicum" vs Isle of Man evidence
    def test_relevance_reject_practicum_vs_isle_of_man(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of the practicum?",
            evidence_summary=self.isle_of_man_evidence,
        )
        self.assertFalse(is_relevant)
        self.assertIn("jurisdiction_mismatch", reason)
        self.assertIn("practicum", reason)

    # 2. Fictional / Unsupported Jurisdiction: "Atlantis" vs Isle of Man evidence
    def test_relevance_reject_atlantis_vs_isle_of_man(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Atlantis?",
            evidence_summary=self.isle_of_man_evidence,
        )
        self.assertFalse(is_relevant)
        self.assertIn("jurisdiction_mismatch", reason)
        self.assertIn("Atlantis", reason)

    # 3. Valid Karnataka Query with Relevant Karnataka Evidence
    def test_relevance_accept_karnataka_query_with_karnataka_evidence(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Karnataka?",
            evidence_summary=self.karnataka_evidence,
        )
        self.assertTrue(is_relevant)
        self.assertEqual(reason, "ok")

    # 4a. Phrasing Differs: Tamil Nadu with "head of government" instead of verbatim "chief minister"
    def test_relevance_accept_differing_phrasing_tamil_nadu(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Tamil Nadu?",
            evidence_summary=self.tamil_nadu_evidence,
        )
        self.assertTrue(is_relevant)
        self.assertEqual(reason, "ok")

    # 4b. Morphological Variation: "California" query matching "California's"
    def test_relevance_accept_possessive_california(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the governor of California?",
            evidence_summary=self.california_evidence,
        )
        self.assertTrue(is_relevant)
        self.assertEqual(reason, "ok")

    # 4c. Topic Query: React developments
    def test_relevance_accept_topic_react_developments(self):
        is_relevant, reason = check_search_relevance(
            query="What are the latest developments in React?",
            evidence_summary=self.react_evidence,
        )
        self.assertTrue(is_relevant)
        self.assertEqual(reason, "ok")

    # 5. Empty and Unusable Results Fail Safely
    def test_relevance_reject_empty_string(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Karnataka?",
            evidence_summary="",
        )
        self.assertFalse(is_relevant)
        self.assertEqual(reason, "empty_evidence")

    def test_relevance_reject_whitespace(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Karnataka?",
            evidence_summary="    \n   ",
        )
        self.assertFalse(is_relevant)
        self.assertEqual(reason, "empty_evidence")

    def test_relevance_reject_no_usable_results_summary(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Karnataka?",
            evidence_summary="No usable results found for 'Who is the chief minister of Karnataka?'.",
        )
        self.assertFalse(is_relevant)
        self.assertEqual(reason, "unusable_evidence")

    def test_relevance_reject_header_only_summary(self):
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Karnataka?",
            evidence_summary="SEARCH RESULTS for 'Who is the chief minister of Karnataka?':",
        )
        self.assertFalse(is_relevant)
        self.assertEqual(reason, "empty_evidence_body")

    # 6. Hardened Case 1: Reject North Dakota queries when evidence refers only to North Carolina
    def test_relevance_reject_north_dakota_vs_north_carolina(self):
        evidence = (
            "SEARCH RESULTS for 'Who is the governor of North Dakota?':\n"
            "[1] Governor of North Carolina - Wikipedia\n"
            "Snippet: Roy Cooper is the governor of North Carolina, serving since 2017."
        )
        is_relevant, reason = check_search_relevance(
            query="Who is the governor of North Dakota?",
            evidence_summary=evidence,
        )
        self.assertFalse(is_relevant)
        self.assertIn("jurisdiction_mismatch", reason)
        self.assertIn("North Dakota", reason)

    # 7. Hardened Case 2: Reject India queries when evidence refers only to Indiana
    def test_relevance_reject_india_vs_indiana(self):
        evidence = (
            "SEARCH RESULTS for 'Who is the prime minister of India?':\n"
            "[1] Governor of Indiana\n"
            "Snippet: Eric Holcomb is the governor of the state of Indiana."
        )
        is_relevant, reason = check_search_relevance(
            query="Who is the prime minister of India?",
            evidence_summary=evidence,
        )
        self.assertFalse(is_relevant)
        self.assertIn("jurisdiction_mismatch", reason)
        self.assertIn("India", reason)

    # 8. Hardened Case 3: Reject Chief Minister of Karnataka query when evidence only describes wildlife/tourism
    def test_relevance_reject_karnataka_wildlife_without_office_support(self):
        evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Karnataka?':\n"
            "[1] Karnataka Forest Reserves - Wildlife Guide\n"
            "Snippet: Karnataka is home to Bandipur and Nagarhole national parks, supporting major tiger populations."
        )
        is_relevant, reason = check_search_relevance(
            query="Who is the chief minister of Karnataka?",
            evidence_summary=evidence,
        )
        self.assertFalse(is_relevant)
        self.assertIn("office_support_missing", reason)
        self.assertIn("chief minister", reason)

    # 9. Hardened Case 4: Accept United States presidential evidence using recognized forms "US" or "USA"
    def test_relevance_accept_united_states_presidential_with_us_or_usa(self):
        evidence = (
            "SEARCH RESULTS for 'Who is the president of the United States?':\n"
            "[1] White House Briefing\n"
            "Snippet: Joe Biden serves as the 46th US president, leading the American executive branch."
        )
        is_relevant, reason = check_search_relevance(
            query="Who is the president of the United States?",
            evidence_summary=evidence,
        )
        self.assertTrue(is_relevant)
        self.assertEqual(reason, "ok")

    # 10. Hardened Case 5: Accept biology evidence phrased as "biological", without broad prefix matches
    def test_relevance_accept_biology_with_biological(self):
        evidence = (
            "SEARCH RESULTS for 'What are the latest developments in biology?':\n"
            "[1] Biological Advances 2026\n"
            "Snippet: New biological research reveals revolutionary enzyme mechanisms."
        )
        is_relevant, reason = check_search_relevance(
            query="What are the latest developments in biology?",
            evidence_summary=evidence,
        )
        self.assertTrue(is_relevant)
        self.assertEqual(reason, "ok")


class TestSearchRelevanceGateOrchestrator(unittest.TestCase):
    """End-to-end integration tests verifying Orchestrator handling with the relevance gate."""

    def setUp(self):
        self.router = IntentRouter()
        self.sound_mgr = SilentSoundManager()
        self.state_mgr = StateManager(self.sound_mgr)
        self.llm = CapturingLLMManager(canned_response="Siddaramaiah is the Chief Minister of Karnataka.")
        self.spoken_messages = []

    def _fake_tts(self, text: str):
        self.spoken_messages.append(text)

    def _build_orchestrator(self, canned_search: dict) -> Orchestrator:
        fake_search = FakeSearchTool(canned_search)
        net_agent = InternetAgent(search_tool=fake_search)
        net_agent.is_connected = lambda **kwargs: True
        return Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS System Prompt",
            internet_agent=net_agent,
            intent_router=self.router,
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=self._fake_tts,
        )

    # 1. October 20 Incident: "practicum" vs Isle of Man evidence
    def test_orchestrator_oct20_practicum_incident_rejected_without_llm(self):
        isle_of_man_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of the practicum?':\n"
            "[1] Chief Minister of the Isle of Man - Wikipedia\n"
            "Snippet: The Chief Minister of the Isle of Man is the executive head of the Isle of Man Government."
        )
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of the practicum?",
            "title": "Chief Minister of the Isle of Man",
            "snippet": "The Chief Minister of the Isle of Man...",
            "results": [{"title": "Chief Minister of the Isle of Man", "body": "Executive head of Isle of Man."}],
            "summary": isle_of_man_evidence,
        })

        orch.handle_request("Who is the chief minister of the practicum?")

        # Synthesis must NOT be triggered
        self.assertEqual(self.llm.call_count, 0)
        self.assertIsNone(self.llm.last_messages)

        # ARIS must return a concise verification failure message, not Isle of Man facts
        self.assertEqual(len(self.spoken_messages), 1)
        self.assertEqual(
            self.spoken_messages[0],
            "I searched, but I could not verify that information from the results."
        )
        self.assertNotIn("Isle of Man", self.spoken_messages[0])

    # 2. "Atlantis" vs Isle of Man evidence
    def test_orchestrator_atlantis_incident_rejected_without_llm(self):
        isle_of_man_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Atlantis?':\n"
            "[1] Chief Minister of the Isle of Man - Wikipedia\n"
            "Snippet: The Chief Minister of the Isle of Man is the executive head of the Isle of Man Government."
        )
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Atlantis?",
            "title": "Chief Minister of the Isle of Man",
            "snippet": "The Chief Minister of the Isle of Man...",
            "results": [{"title": "Chief Minister of the Isle of Man", "body": "Executive head of Isle of Man."}],
            "summary": isle_of_man_evidence,
        })

        orch.handle_request("Who is the chief minister of Atlantis?")

        self.assertEqual(self.llm.call_count, 0)
        self.assertEqual(
            self.spoken_messages[0],
            "I searched, but I could not verify that information from the results."
        )

    # 3. Valid Karnataka Query: Gate accepts, LLM synthesizes, single-source qualification preserved
    def test_orchestrator_valid_karnataka_accepted_and_hedged(self):
        karnataka_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Karnataka?':\n"
            "[1] Government of Karnataka\n"
            "Snippet: Siddaramaiah serves as the Chief Minister of Karnataka since May 2023."
        )
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Karnataka?",
            "title": "Government of Karnataka",
            "snippet": "Siddaramaiah serves as the Chief Minister...",
            "results": [{"title": "Government of Karnataka", "body": "Siddaramaiah serves as Chief Minister."}],
            "summary": karnataka_evidence,
        })

        orch.handle_request("Who is the chief minister of Karnataka?")

        # LLM MUST be called exactly once
        self.assertEqual(self.llm.call_count, 1)
        self.assertIsNotNone(self.llm.last_messages)

        system_prompt = self.llm.last_messages[0]["content"]
        # Single-source hedging instruction is preserved
        self.assertIn("When only one source supports a factual claim", system_prompt)
        self.assertIn("According to one source...", system_prompt)
        self.assertIn("Never invent names, titles, dates, numbers", system_prompt)

        # Spoken response is the synthesized answer
        self.assertEqual(len(self.spoken_messages), 1)
        self.assertEqual(self.spoken_messages[0], "Siddaramaiah is the Chief Minister of Karnataka.")

    # 4. Relevant evidence with non-exact wording is accepted
    def test_orchestrator_differing_wording_accepted(self):
        tamil_nadu_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Tamil Nadu?':\n"
            "[1] Tamil Nadu Governance - Wikipedia\n"
            "Snippet: C. Joseph Vijay assumed office as head of government of Tamil Nadu."
        )
        self.llm.canned_response = "C. Joseph Vijay is the head of government of Tamil Nadu."
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Tamil Nadu?",
            "title": "Tamil Nadu Governance",
            "snippet": "C. Joseph Vijay assumed office...",
            "results": [{"title": "Tamil Nadu Governance", "body": "Vijay assumed office."}],
            "summary": tamil_nadu_evidence,
        })

        orch.handle_request("Who is the chief minister of Tamil Nadu?")

        self.assertEqual(self.llm.call_count, 1)
        self.assertEqual(self.spoken_messages[0], "C. Joseph Vijay is the head of government of Tamil Nadu.")

    # 5. Empty search results fail safely
    def test_orchestrator_empty_search_status_fails_safely(self):
        orch = self._build_orchestrator({
            "status": "empty",
            "source": "fallback",
            "query": "Who is the chief minister of Karnataka?",
            "title": "",
            "snippet": "",
            "results": [],
            "summary": "No usable results found for 'Who is the chief minister of Karnataka?'.",
        })

        orch.handle_request("Who is the chief minister of Karnataka?")

        self.assertEqual(self.llm.call_count, 0)
        self.assertEqual(len(self.spoken_messages), 1)
        self.assertEqual(
            self.spoken_messages[0],
            "I searched, but I could not find any information about that."
        )

    # 6. Hardened Case 1: Reject North Dakota when evidence refers only to North Carolina
    def test_orchestrator_reject_north_dakota_with_north_carolina(self):
        nc_evidence = (
            "SEARCH RESULTS for 'Who is the governor of North Dakota?':\n"
            "[1] Governor of North Carolina\n"
            "Snippet: Roy Cooper is the governor of North Carolina, serving since 2017."
        )
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the governor of North Dakota?",
            "title": "Governor of North Carolina",
            "snippet": "Roy Cooper is the governor of North Carolina...",
            "results": [{"title": "Governor of North Carolina", "body": "Roy Cooper is governor."}],
            "summary": nc_evidence,
        })
        orch.handle_request("Who is the governor of North Dakota?")
        self.assertEqual(self.llm.call_count, 0)
        self.assertEqual(
            self.spoken_messages[0],
            "I searched, but I could not verify that information from the results."
        )
        self.assertNotIn("North Carolina", self.spoken_messages[0])

    # 7. Hardened Case 2: Reject India when evidence refers only to Indiana
    def test_orchestrator_reject_india_with_indiana(self):
        indiana_evidence = (
            "SEARCH RESULTS for 'Who is the prime minister of India?':\n"
            "[1] Governor of Indiana\n"
            "Snippet: Eric Holcomb is the governor of the state of Indiana."
        )
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the prime minister of India?",
            "title": "Governor of Indiana",
            "snippet": "Eric Holcomb is the governor...",
            "results": [{"title": "Governor of Indiana", "body": "Eric Holcomb is governor."}],
            "summary": indiana_evidence,
        })
        orch.handle_request("Who is the prime minister of India?")
        self.assertEqual(self.llm.call_count, 0)
        self.assertEqual(
            self.spoken_messages[0],
            "I searched, but I could not verify that information from the results."
        )
        self.assertNotIn("Indiana", self.spoken_messages[0])

    # 8. Hardened Case 3: Reject Karnataka wildlife/tourism without governance terms
    def test_orchestrator_reject_karnataka_wildlife_only(self):
        wildlife_evidence = (
            "SEARCH RESULTS for 'Who is the chief minister of Karnataka?':\n"
            "[1] Karnataka Forest Reserves - Wildlife Guide\n"
            "Snippet: Karnataka is home to Bandipur and Nagarhole national parks, supporting major tiger populations."
        )
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the chief minister of Karnataka?",
            "title": "Karnataka Forest Reserves",
            "snippet": "Karnataka is home to Bandipur...",
            "results": [{"title": "Karnataka Forest Reserves", "body": "Wildlife populations."}],
            "summary": wildlife_evidence,
        })
        orch.handle_request("Who is the chief minister of Karnataka?")
        self.assertEqual(self.llm.call_count, 0)
        self.assertEqual(
            self.spoken_messages[0],
            "I searched, but I could not verify that information from the results."
        )

    # 9. Hardened Case 4: Accept United States presidential evidence with recognized alias
    def test_orchestrator_accept_united_states_with_us_alias(self):
        us_evidence = (
            "SEARCH RESULTS for 'Who is the president of the United States?':\n"
            "[1] White House Briefing\n"
            "Snippet: Joe Biden serves as the 46th US president, leading the American executive branch."
        )
        self.llm.canned_response = "Joe Biden is the 46th president of the United States."
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "Who is the president of the United States?",
            "title": "White House Briefing",
            "snippet": "Joe Biden serves as the 46th US president...",
            "results": [{"title": "White House Briefing", "body": "Joe Biden serves as 46th US president."}],
            "summary": us_evidence,
        })
        orch.handle_request("Who is the president of the United States?")
        self.assertEqual(self.llm.call_count, 1)
        self.assertEqual(self.spoken_messages[0], "Joe Biden is the 46th president of the United States.")

    # 10. Hardened Case 5: Accept biology evidence with biological morphology
    def test_orchestrator_accept_biology_with_biological_morphology(self):
        bio_evidence = (
            "SEARCH RESULTS for 'What are the latest developments in biology?':\n"
            "[1] Biological Advances 2026\n"
            "Snippet: New biological research reveals revolutionary enzyme mechanisms."
        )
        self.llm.canned_response = "Recent biological research reveals revolutionary enzyme mechanisms."
        orch = self._build_orchestrator({
            "status": "success",
            "source": "fallback",
            "query": "What are the latest developments in biology?",
            "title": "Biological Advances 2026",
            "snippet": "New biological research reveals...",
            "results": [{"title": "Biological Advances 2026", "body": "New biological research reveals."}],
            "summary": bio_evidence,
        })
        orch.handle_request("What are the latest developments in biology?")
        self.assertEqual(self.llm.call_count, 1)
        self.assertEqual(
            self.spoken_messages[0],
            "Recent biological research reveals revolutionary enzyme mechanisms."
        )


if __name__ == "__main__":
    unittest.main()
