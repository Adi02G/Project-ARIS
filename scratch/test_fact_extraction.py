"""ARIS Phase 9.7 — Long-Term Fact Extraction & Retrieval Test Suite.

Comprehensive validation of conservative automatic fact extraction:
- Section A: High-confidence profile facts (name, city, country, college, occupation)
- Section B: High-confidence preferences (favorite color, food, genre/music)
- Section C: Rejections (speculation, uncertainty, temporary plans, third parties, questions, unrelated)
- Section D: Confidence threshold enforcement
- Section E: Strict candidate validation (categories, keys, bounds, sensitive secrets)
- Section F: Upsert and duplicate avoidance (created_at preserved, updated_at updated)
- Section G: SQLite restart persistence
- Section H: Asynchronous non-blocking execution
- Section I: Failure isolation (extractor exception, malformed LLM, storage errors)
- Section J: Duplicate protection (same turn not processed twice)
- Section K: Source direction (facts in assistant responses are never extracted)
- Section L: Phase 9.6 explicit memory command preservation
"""

from concurrent.futures import Future
import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from core.intent_router import Intent, IntentResult, IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import StateManager
from memory.fact_extractor import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    FactCandidate,
    FactExtractor,
    SUPPORTED_CATEGORIES,
    ALL_SUPPORTED_KEYS,
)
from memory.memory_interface import MemoryEntry
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore


class TestHighConfidenceProfileFacts(unittest.TestCase):
    """Section A: Validate high-confidence profile fact extraction."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_extract_name(self):
        candidates = self.extractor.extract_and_validate("My name is Aditya.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "name")
        self.assertEqual(candidates[0].value, "Aditya")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_name_i_am_called(self):
        candidates = self.extractor.extract_and_validate("I am called Aditya.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "name")
        self.assertEqual(candidates[0].value, "Aditya")

    def test_extract_city(self):
        candidates = self.extractor.extract_and_validate("I live in Bangalore.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "city")
        self.assertEqual(candidates[0].value, "Bangalore")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_country(self):
        candidates = self.extractor.extract_and_validate("I am from India.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "country")
        self.assertEqual(candidates[0].value, "India")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_college(self):
        candidates = self.extractor.extract_and_validate("I study at Stanford University.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "college")
        self.assertEqual(candidates[0].value, "Stanford University")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_occupation(self):
        candidates = self.extractor.extract_and_validate("I work as a software engineer.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "occupation")
        self.assertEqual(candidates[0].value, "software engineer")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_occupation_i_am_a(self):
        candidates = self.extractor.extract_and_validate("I am a doctor.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "profile")
        self.assertEqual(candidates[0].key, "occupation")
        self.assertEqual(candidates[0].value, "doctor")


class TestHighConfidencePreferences(unittest.TestCase):
    """Section B: Validate high-confidence preference fact extraction."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_extract_favorite_color(self):
        candidates = self.extractor.extract_and_validate("My favorite color is blue.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "preference")
        self.assertEqual(candidates[0].key, "favorite_color")
        self.assertEqual(candidates[0].value, "blue")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_repeated_sentences_and_punctuation_resilience(self):
        """Phase B Priority 1: Validate deterministic fact extraction resilience to repeated sentences and punctuation."""
        cases = [
            "My favorite color is blue. My favorite color is blue.",
            "My favorite color is blue, my favorite color is blue.",
            "My favorite color is blue... My favorite color is blue!",
            "My favorite color is blue my favorite color is blue",
            "My favorite color is blue...",
            "My favorite color is blue!",
            "My favorite color is blue now. My favorite color is blue now.",
        ]
        for utterance in cases:
            candidates = self.extractor.extract_and_validate(utterance)
            self.assertEqual(len(candidates), 1, f"Expected 1 candidate for: {utterance}")
            self.assertEqual(candidates[0].category, "preference")
            self.assertEqual(candidates[0].key, "favorite_color")
            self.assertEqual(candidates[0].value, "blue")
            self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_favorite_food(self):
        candidates = self.extractor.extract_and_validate("My favorite food is pizza.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "preference")
        self.assertEqual(candidates[0].key, "favorite_food")
        self.assertEqual(candidates[0].value, "pizza")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_music_genre_like(self):
        candidates = self.extractor.extract_and_validate("I really like rock music.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "preference")
        self.assertEqual(candidates[0].key, "favorite_genre")
        self.assertEqual(candidates[0].value, "rock")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)

    def test_extract_music_preference_favorite(self):
        candidates = self.extractor.extract_and_validate("My favorite music is jazz.")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].category, "preference")
        self.assertEqual(candidates[0].key, "favorite_music")
        self.assertEqual(candidates[0].value, "jazz")
        self.assertGreaterEqual(candidates[0].confidence, 0.85)


class TestRejectionBehavior(unittest.TestCase):
    """Section C: Validate strict rejection of speculation, uncertainty, ephemerals, third-parties, etc."""

    def setUp(self):
        self.extractor = FactExtractor()

    def tearDown(self):
        self.extractor.close()

    def test_reject_speculation(self):
        speculative_inputs = [
            "Maybe I should move to Bangalore.",
            "I might like rock.",
            "Aditya could be my name.",
            "Perhaps I will study at MIT.",
            "I am probably a designer.",
        ]
        for text in speculative_inputs:
            candidates = self.extractor.extract_and_validate(text)
            self.assertEqual(candidates, [], f"Expected rejection for speculation: '{text}'")

    def test_reject_uncertainty(self):
        uncertain_inputs = [
            "I was thinking about buying a blue car.",
            "I am considering moving to Tokyo.",
            "I wonder if I am a student.",
        ]
        for text in uncertain_inputs:
            candidates = self.extractor.extract_and_validate(text)
            self.assertEqual(candidates, [], f"Expected rejection for uncertainty: '{text}'")

    def test_reject_temporary_and_ephemeral_plans(self):
        ephemeral_inputs = [
            "I'm going to Bangalore tomorrow.",
            "I'm studying tonight.",
            "I'm hungry.",
            "I have an exam tomorrow.",
            "I am watching a movie.",
            "Right now I am tired.",
        ]
        for text in ephemeral_inputs:
            candidates = self.extractor.extract_and_validate(text)
            self.assertEqual(candidates, [], f"Expected rejection for ephemeral statement: '{text}'")

    def test_reject_third_party_facts(self):
        third_party_inputs = [
            "My friend Rahul likes rock music.",
            "My brother is a doctor.",
            "My mom lives in Delhi.",
            "He is a software engineer.",
        ]
        for text in third_party_inputs:
            candidates = self.extractor.extract_and_validate(text)
            self.assertEqual(candidates, [], f"Expected rejection for third-party fact: '{text}'")

    def test_reject_questions(self):
        questions = [
            "What is my favorite color?",
            "Do you remember my name?",
            "Can you tell me where I live?",
            "Who am I?",
        ]
        for q in questions:
            candidates = self.extractor.extract_and_validate(q)
            self.assertEqual(candidates, [], f"Expected rejection for question: '{q}'")

    def test_reject_unrelated_sentences(self):
        unrelated = [
            "The weather is nice today.",
            "Open the door.",
            "Turn on the lights.",
            "Tell me a joke.",
        ]
        for text in unrelated:
            candidates = self.extractor.extract_and_validate(text)
            self.assertEqual(candidates, [], f"Expected rejection for unrelated input: '{text}'")


class TestConfidenceThreshold(unittest.TestCase):
    """Section D: Verify confidence threshold behavior."""

    def setUp(self):
        self.extractor = FactExtractor(confidence_threshold=0.85)

    def tearDown(self):
        self.extractor.close()

    def test_above_threshold_accepted(self):
        candidate = FactCandidate(
            category="profile",
            key="name",
            value="Aditya",
            confidence=0.86,
            source_text="My name is Aditya.",
        )
        self.assertTrue(self.extractor.validate_candidate(candidate))

    def test_at_threshold_accepted(self):
        candidate = FactCandidate(
            category="profile",
            key="name",
            value="Aditya",
            confidence=0.85,
            source_text="My name is Aditya.",
        )
        self.assertTrue(self.extractor.validate_candidate(candidate))

    def test_below_threshold_rejected(self):
        candidate = FactCandidate(
            category="profile",
            key="name",
            value="Aditya",
            confidence=0.84,
            source_text="My name is Aditya.",
        )
        self.assertFalse(self.extractor.validate_candidate(candidate))


class TestCandidateValidation(unittest.TestCase):
    """Section E: Validate strict structural constraints and sensitive data filtering."""

    def setUp(self):
        self.extractor = FactExtractor()

    def tearDown(self):
        self.extractor.close()

    def test_unsupported_category_rejected(self):
        candidate = FactCandidate(
            category="finance",
            key="name",
            value="Aditya",
            confidence=0.95,
            source_text="test",
        )
        self.assertFalse(self.extractor.validate_candidate(candidate))

    def test_unsupported_key_rejected(self):
        candidate = FactCandidate(
            category="profile",
            key="unsupported_key_xyz",
            value="Aditya",
            confidence=0.95,
            source_text="test",
        )
        self.assertFalse(self.extractor.validate_candidate(candidate))

    def test_empty_or_whitespace_value_rejected(self):
        candidate = FactCandidate(
            category="profile",
            key="name",
            value="   ",
            confidence=0.95,
            source_text="test",
        )
        self.assertFalse(self.extractor.validate_candidate(candidate))

    def test_too_short_value_rejected(self):
        candidate = FactCandidate(
            category="profile",
            key="name",
            value="A",
            confidence=0.95,
            source_text="test",
        )
        self.assertFalse(self.extractor.validate_candidate(candidate))

    def test_oversized_value_rejected(self):
        long_val = "x" * 81
        candidate = FactCandidate(
            category="profile",
            key="name",
            value=long_val,
            confidence=0.95,
            source_text="test",
        )
        self.assertFalse(self.extractor.validate_candidate(candidate))

    def test_sensitive_secrets_rejected(self):
        secret_inputs = [
            "My password is secret123.",
            "My api_key is sk-proj-12345.",
            "My token is auth_token_abc.",
            "My pin is 1234.",
        ]
        for s in secret_inputs:
            candidates = self.extractor.extract_and_validate(s)
            self.assertEqual(candidates, [], f"Expected sensitive secret to be rejected: '{s}'")


class TestUpsertAndConflictHandling(unittest.TestCase):
    """Section F: Test deduplication and upsert semantics using MemoryManager."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_first_fact_creates_entry(self):
        saved = self.extractor.process_turn("My favorite color is blue.", "I like blue too.")
        self.assertEqual(len(saved), 1)
        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].category, "preference")
        self.assertEqual(memories[0].key, "favorite_color")
        self.assertEqual(memories[0].value, "blue")

    def test_same_fact_does_not_duplicate(self):
        self.extractor.process_turn("My favorite color is blue.", "Got it.")
        self.extractor._processed_turns.clear()  # reset turn cache to test upsert idempotency
        self.extractor.process_turn("My favorite color is blue.", "Understood.")

        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].value, "blue")

    def test_changed_fact_updates_existing_entry_preserving_created_at(self):
        # 1. First utterance: blue
        self.extractor.process_turn("My favorite color is blue.", "Got it.")
        mem1 = self.manager.list_memories()[0]
        created_at_orig = mem1.created_at

        time.sleep(0.01)

        # 2. Changed utterance: red now
        self.extractor.process_turn("My favorite color is red now.", "Updated!")
        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1, "Upsert must update in place rather than creating duplicate row")
        mem2 = memories[0]
        self.assertEqual(mem2.value, "red")
        self.assertEqual(mem2.created_at, created_at_orig, "created_at must be preserved on update")
        self.assertGreater(mem2.updated_at, created_at_orig, "updated_at must be advanced")


class TestPersistenceAcrossRestart(unittest.TestCase):
    """Section G: Test SQLite persistence of auto-extracted memories."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_fact_test_")
        self.db_path = os.path.join(self.temp_dir, "test_facts.db")

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_extracted_facts_persist_across_sqlite_restart(self):
        # 1. Store facts in first session
        store1 = SQLiteMemoryStore(db_path=self.db_path)
        mgr1 = MemoryManager(store=store1)
        extractor1 = FactExtractor(memory_manager=mgr1)

        extractor1.process_turn("My name is Aditya.", "Nice to meet you Aditya.")
        extractor1.process_turn("I live in Bangalore.", "Bangalore is great.")
        extractor1.close()
        mgr1.close()

        # 2. Re-open database with new manager instance
        store2 = SQLiteMemoryStore(db_path=self.db_path)
        mgr2 = MemoryManager(store=store2)

        memories = mgr2.list_memories()
        self.assertEqual(len(memories), 2)
        keys = {m.key: m.value for m in memories}
        self.assertEqual(keys["name"], "Aditya")
        self.assertEqual(keys["city"], "Bangalore")

        mgr2.close()


class TestAsyncExecution(unittest.TestCase):
    """Section H: Verify asynchronous non-blocking extraction."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_process_turn_async_returns_future_immediately(self):
        future = self.extractor.process_turn_async(
            "My name is Aditya.",
            "Nice to meet you Aditya.",
        )
        self.assertIsInstance(future, Future)
        # Wait for background completion
        result = future.result(timeout=2.0)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].key, "name")
        self.assertEqual(result[0].value, "Aditya")

        # Verify persisted in store
        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].value, "Aditya")


class TestFailureIsolation(unittest.TestCase):
    """Section I: Verify that errors in extraction or storage do not propagate to callers."""

    def test_extractor_exception_handled_safely(self):
        extractor = FactExtractor()
        with patch.object(extractor, "extract_and_validate", side_effect=RuntimeError("Extraction crashed")):
            # process_turn must return [] and not crash
            result = extractor.process_turn("My name is Aditya.", "Hi.")
            self.assertEqual(result, [])
        extractor.close()

    def test_sqlite_upsert_failure_handled_safely(self):
        failing_store = MockMemoryStore()
        failing_store.save_memory = MagicMock(side_effect=IOError("Disk I/O failure"))
        mgr = MemoryManager(failing_store)
        extractor = FactExtractor(memory_manager=mgr)

        # process_turn handles upsert exception safely, logs error, and returns without raising
        result = extractor.process_turn("My name is Aditya.", "Hi.")
        self.assertEqual(result, [])
        extractor.close()

    def test_llm_malformed_output_rejected_safely(self):
        mock_llm = MagicMock()
        mock_llm.chat.return_value = "This is not JSON at all! {invalid syntax"
        extractor = FactExtractor(llm_manager=mock_llm)

        candidates = extractor.extract_candidates_llm("My name is Aditya.")
        self.assertEqual(candidates, [], "Malformed LLM output must be rejected safely")
        extractor.close()


class TestDuplicateProtection(unittest.TestCase):
    """Section J: Duplicate protection (same turn not processed twice)."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_same_turn_not_extracted_twice(self):
        first_res = self.extractor.process_turn("My name is Aditya.", "Hello Aditya.")
        self.assertEqual(len(first_res), 1)

        # Duplicate submission with identical user utterance
        second_res = self.extractor.process_turn("My name is Aditya.", "Hello again.")
        self.assertEqual(second_res, [], "Duplicate turn must be suppressed by turn protection cache")


class TestSourceDirection(unittest.TestCase):
    """Section K: Source direction (facts in assistant responses are never stored)."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_assistant_response_facts_never_extracted(self):
        # User asks a question, assistant states its own preference or fact
        user_msg = "What is your favorite color?"
        assistant_msg = "My favorite color is blue."

        saved = self.extractor.process_turn(user_msg, assistant_msg)
        self.assertEqual(saved, [])
        self.assertEqual(self.manager.list_memories(), [])


class TestExplicitMemoryBehaviorPreserved(unittest.TestCase):
    """Section L: Phase 9.6 explicit memory commands continue working."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.state_manager = StateManager()
        self.mock_llm = MagicMock()
        self.mock_llm.text_model = "gemma3:1b"
        self.spoken_lines = []

        def capture_tts(text):
            self.spoken_lines.append(text)

        self.orch = Orchestrator(
            state_manager=self.state_manager,
            llm_manager=self.mock_llm,
            system_prompt="You are ARIS.",
            memory_manager=self.manager,
            tts_enqueue_callback=capture_tts,
        )

    def tearDown(self):
        self.orch.close()

    def test_explicit_remember_command(self):
        self.orch.handle_request("Remember that my favorite color is green.")
        self.assertTrue(any("green" in s.lower() for s in self.spoken_lines))
        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].key, "favorite_color")
        self.assertEqual(memories[0].value, "green")

    def test_explicit_recall_command(self):
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.spoken_lines.clear()
        self.orch.handle_request("What do you remember about me?")
        self.assertTrue(any("aditya" in s.lower() for s in self.spoken_lines))

    def test_explicit_forget_command(self):
        self.manager.upsert_memory("preference", "favorite_color", "green")
        self.spoken_lines.clear()
        self.orch.handle_request("Forget my favorite color.")
        self.assertTrue(any("forgotten" in s.lower() for s in self.spoken_lines))
        self.assertEqual(self.manager.list_memories(), [])

    def test_orchestrator_background_fact_extraction_e2e(self):
        """Verify Orchestrator extracts facts in background and injects into prompt context."""
        def mock_stream(messages, model=None):
            yield {"message": {"content": "Hello Aditya! Nice to meet you."}}

        self.mock_llm.chat_stream = MagicMock(side_effect=mock_stream)

        # 1. User declares name in normal conversation
        self.orch.handle_request("My name is Aditya.")

        # Allow background thread pool worker to complete
        time.sleep(0.05)

        # 2. Check memory manager has auto-extracted fact
        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].key, "name")
        self.assertEqual(memories[0].value, "Aditya")

        # 3. Next conversational turn - verify context contains [LONG-TERM MEMORY]
        context = self.manager.build_context(include_conversation=True, include_memories=True)
        self.assertIn("[LONG-TERM MEMORY]", context)
        self.assertIn("profile/name: Aditya", context)

    def test_orchestrator_background_repeated_utterance_e2e(self):
        """Phase B Priority 1: Verify background fact extraction handles repeated utterance from STT."""
        def mock_stream(messages, model=None):
            yield {"message": {"content": "Blue is a great color!"}}

        self.mock_llm.chat_stream = MagicMock(side_effect=mock_stream)

        # User statement with STT duplication
        self.orch.handle_request("My favorite color is blue. My favorite color is blue.")
        time.sleep(0.05)

        memories = self.manager.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].category, "preference")
        self.assertEqual(memories[0].key, "favorite_color")
        self.assertEqual(memories[0].value, "blue")


class TestPerformanceMetrics(unittest.TestCase):
    """Section 14: Measure extraction performance and SQLite write latency."""

    def test_extraction_latency(self):
        mock_store = MockMemoryStore()
        manager = MemoryManager(mock_store)
        extractor = FactExtractor(memory_manager=manager)

        # 1. Measure pure deterministic extraction duration
        start = time.perf_counter()
        iterations = 500
        for _ in range(iterations):
            extractor.extract_candidates_deterministic("My name is Aditya.")
        elapsed = time.perf_counter() - start
        avg_us = (elapsed / iterations) * 1_000_000

        print(f"\n[PERF] Average deterministic extraction latency: {avg_us:.2f} µs/call")
        self.assertLess(avg_us, 500, "Deterministic extraction should run in < 500 µs")

        # 2. Measure SQLite write latency
        temp_dir = tempfile.mkdtemp(prefix="aris_perf_")
        db_path = os.path.join(temp_dir, "perf.db")
        sql_store = SQLiteMemoryStore(db_path=db_path)
        sql_mgr = MemoryManager(sql_store)

        start = time.perf_counter()
        sql_mgr.upsert_memory("profile", "name", "Aditya")
        write_ms = (time.perf_counter() - start) * 1000
        print(f"[PERF] SQLite memory upsert latency: {write_ms:.2f} ms")
        self.assertLess(write_ms, 50, "SQLite upsert should take < 50 ms")

        sql_mgr.close()
        extractor.close()
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
