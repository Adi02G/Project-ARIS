"""ARIS Phase 9.5 — Orchestrator Conversation Turn Integration Test Suite.

Validates:
A. Constructor Integration (Orchestrator accepts MemoryManager, default construction).
B. First Conversational Request (single turn recorded, user + assistant).
C. Symmetric Recording (complete user_message and assistant_message).
D. Multi-Turn Context (prior turns injected into subsequent LLM system prompts).
E. Bounded Context Window (sliding window bounds LLM prompt history).
F. Restart Persistence across SQLite store close/reopen cycles.
G. Error Resilience (retrieval error and recording error do not crash voice loop).
H. Duplicate Protection (one request produces exactly one stored turn).
I. Specialized Paths (MediaAgent and VisionAgent coexistence).
J. TTS Purity (no prompt or memory history blocks sent to TTS).
K. Legacy session_memory Property & reset_memory().
L. Performance Overhead Benchmark.
"""

import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.state_manager import StateManager, SilentSoundManager
from core.llm_manager import BaseLLMBackend, LLMManager
from core.intent_router import IntentRouter, Intent, IntentResult
from core.orchestrator import Orchestrator
from memory.memory_interface import ConversationTurn, MemoryEntry
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore
from memory.memory_manager import MemoryManager, DEFAULT_CONTEXT_TURNS
from tools.media_player import MockMediaPlayer
from tools.media_search import MockMediaSearch
from agents.media_agent import MediaAgent
from tools.camera import MockCamera
from core.vision_models import VisionModelInterface
from agents.vision_agent import VisionAgent


class MockLLMBackend(BaseLLMBackend):
    """Deterministic, offline LLM backend for unit testing Orchestrator memory."""

    def __init__(self, canned_response: str = "This is a helpful assistant response."):
        self.canned_response = canned_response
        self.last_messages = []
        self.call_count = 0

    def warm_up(self, model: str):
        return True

    def unload(self, model: str):
        return True

    def chat(self, model: str, messages: list, options: dict = None) -> str:
        self.last_messages = list(messages)
        self.call_count += 1
        return self.canned_response

    def chat_stream(self, model: str, messages: list, options: dict = None):
        self.last_messages = list(messages)
        self.call_count += 1
        words = self.canned_response.split(" ")
        for i, word in enumerate(words):
            yield {"message": {"content": word + (" " if i < len(words) - 1 else "")}}


class FailingMemoryStore(MockMemoryStore):
    """Store that simulates read or write failures for resilience testing."""

    def __init__(self, fail_reads: bool = False, fail_writes: bool = False):
        super().__init__()
        self.fail_reads = fail_reads
        self.fail_writes = fail_writes

    def get_recent_conversation(self, limit: int = 10):
        if self.fail_reads:
            raise RuntimeError("Simulated database read failure")
        return super().get_recent_conversation(limit)

    def save_conversation_turn(self, turn: ConversationTurn) -> int:
        if self.fail_writes:
            raise RuntimeError("Simulated database write failure")
        return super().save_conversation_turn(turn)


class MockVisionModel(VisionModelInterface):
    """Mock vision model for vision agent coexistence tests."""
    def analyze_image(self, image_path: str, prompt: str) -> str:
        return "I see a blue test object."

    def is_available(self) -> bool:
        return True


class TestOrchestratorMemoryIntegration(unittest.TestCase):
    """Integration test suite for Orchestrator and MemoryManager."""

    def setUp(self):
        self.state_manager = StateManager(SilentSoundManager())
        self.llm_backend = MockLLMBackend()
        self.llm_manager = LLMManager(backend=self.llm_backend)
        self.tts_calls = []
        self.stream_calls = []

    def _tts_callback(self, text):
        self.tts_calls.append(text)

    def _stream_callback(self, text, newline=False):
        self.stream_calls.append(text)

    def _create_orchestrator(self, memory_manager=None, system_prompt="You are ARIS."):
        return Orchestrator(
            state_manager=self.state_manager,
            llm_manager=self.llm_manager,
            system_prompt=system_prompt,
            memory_manager=memory_manager,
            tts_enqueue_callback=self._tts_callback,
            stream_text_callback=self._stream_callback,
        )

    def test_constructor_injection_and_default(self):
        """Verify Orchestrator accepts injected MemoryManager and provides safe default."""
        # 1. Injected MockMemoryStore
        mock_store = MockMemoryStore()
        mock_manager = MemoryManager(mock_store)
        orch = self._create_orchestrator(memory_manager=mock_manager)
        self.assertIs(orch.memory_manager, mock_manager)

        # 2. Injected SQLiteMemoryStore
        sqlite_store = SQLiteMemoryStore(":memory:")
        try:
            sqlite_manager = MemoryManager(sqlite_store)
            orch_sql = self._create_orchestrator(memory_manager=sqlite_manager)
            self.assertIs(orch_sql.memory_manager, sqlite_manager)
        finally:
            sqlite_store.close()

        # 3. Default (no memory_manager supplied) isolated via temp ARIS_DB_PATH
        with tempfile.TemporaryDirectory(prefix="aris_default_orch_") as tmpdir:
            temp_db = os.path.join(tmpdir, "default_test.db")
            with patch.dict(os.environ, {"ARIS_DB_PATH": temp_db}):
                orch_default = self._create_orchestrator(memory_manager=None)
                try:
                    self.assertIsNotNone(orch_default.memory_manager)
                    self.assertIsInstance(orch_default.memory_manager, MemoryManager)
                    self.assertEqual(str(orch_default.memory_manager.store.db_path), temp_db)
                finally:
                    orch_default.close()

    def test_first_conversational_request_and_symmetric_turn(self):
        """Verify processing a user request records exactly one complete, symmetric turn."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)
        self.llm_backend.canned_response = "Python is a powerful language."
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        orch.handle_request("What is Python?")

        # Check turn recorded
        turns = mem_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].user_message, "What is Python?")
        self.assertEqual(turns[0].assistant_message, "Python is a powerful language.")

    def test_multi_turn_context_injection(self):
        """Verify second turn includes first turn's context in LLM system prompt."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        # Turn 1
        self.llm_backend.canned_response = "My favorite color is green."
        orch.handle_request("What is your favorite color?")
        self.assertEqual(len(mem_mgr.get_recent_conversation()), 1)

        # Turn 2
        self.llm_backend.canned_response = "Because it represents nature."
        orch.handle_request("Why do you like it?")

        # Inspect LLM messages on Turn 2
        messages = self.llm_backend.last_messages
        system_msg = next((m for m in messages if m["role"] == "system"), None)
        user_msg = next((m for m in messages if m["role"] == "user"), None)

        self.assertIsNotNone(system_msg)
        self.assertIsNotNone(user_msg)
        self.assertEqual(user_msg["content"], "Why do you like it?")

        # Verify [CONVERSATION HISTORY] is injected into system message
        self.assertIn("[CONVERSATION HISTORY]", system_msg["content"])
        self.assertIn("User: What is your favorite color?", system_msg["content"])
        self.assertIn("Assistant: My favorite color is green.", system_msg["content"])

    def test_bounded_sliding_context_window(self):
        """Verify context window bounds history to configured DEFAULT_CONTEXT_TURNS (10)."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store, default_context_turns=10)
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        # Populate 15 turns
        for i in range(1, 16):
            self.llm_backend.canned_response = f"Answer {i}."
            orch.handle_request(f"Question {i}?")

        # Verify 15 turns total in memory
        self.assertEqual(len(mem_mgr.list_memories()), 0)  # No long term memory
        all_turns = mem_mgr.get_recent_conversation(limit=50)
        self.assertEqual(len(all_turns), 15)

        # Run 16th query and inspect injected context
        orch.handle_request("Question 16?")
        messages = self.llm_backend.last_messages
        system_msg = next(m for m in messages if m["role"] == "system")

        # Must include turns 6 to 15 (10 turns)
        self.assertIn("User: Question 6?", system_msg["content"])
        self.assertIn("User: Question 15?", system_msg["content"])

        # Must NOT include Turn 1 or Turn 5 (evicted from bounded window)
        self.assertNotIn("User: Question 1?", system_msg["content"])
        self.assertNotIn("User: Question 5?", system_msg["content"])

    def test_restart_persistence_with_sqlite(self):
        """Verify persistent SQLite store preserves conversation context across process cycles."""
        temp_dir = tempfile.mkdtemp()
        db_path = os.path.join(temp_dir, "test_orch_persist.db")

        try:
            # Session 1: Process conversation and close
            store1 = SQLiteMemoryStore(db_path)
            mgr1 = MemoryManager(store1)
            orch1 = self._create_orchestrator(memory_manager=mgr1)

            self.llm_backend.canned_response = "I have recorded that you live in Berlin."
            orch1.handle_request("Remember that I live in Berlin.")
            orch1.close()

            # Session 2: Fresh instance pointing to same DB
            store2 = SQLiteMemoryStore(db_path)
            mgr2 = MemoryManager(store2)
            orch2 = self._create_orchestrator(memory_manager=mgr2)

            self.llm_backend.canned_response = "You live in Berlin."
            orch2.handle_request("Where do I live?")

            # Inspect LLM messages for Session 2
            messages = self.llm_backend.last_messages
            system_msg = next(m for m in messages if m["role"] == "system")
            self.assertIn("[CONVERSATION HISTORY]", system_msg["content"])
            self.assertIn("User: Remember that I live in Berlin.", system_msg["content"])
            self.assertIn("Assistant: I will remember that you live in Berlin.", system_msg["content"])

            orch2.close()
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_error_resilience_on_read_failure(self):
        """Verify that a database read failure does not crash the conversation loop."""
        failing_store = FailingMemoryStore(fail_reads=True)
        mgr = MemoryManager(failing_store)
        orch = self._create_orchestrator(memory_manager=mgr)

        self.llm_backend.canned_response = "I am answering despite read failure."
        # Should not raise exception
        orch.handle_request("Test question during read error")

        # Response still delivered to TTS
        self.assertIn("I am answering despite read failure.", self.tts_calls)

    def test_error_resilience_on_write_failure(self):
        """Verify that a database write failure preserves assistant speech without crashing."""
        failing_store = FailingMemoryStore(fail_writes=True)
        mgr = MemoryManager(failing_store)
        orch = self._create_orchestrator(memory_manager=mgr)

        self.llm_backend.canned_response = "I am answering despite write failure."
        # Should not raise exception
        orch.handle_request("Test question during write error")

        # Response still delivered to TTS
        self.assertIn("I am answering despite write failure.", self.tts_calls)

    def test_duplicate_protection(self):
        """Verify one request generates exactly one stored turn even with multiple callbacks."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        self.llm_backend.canned_response = "One sentence. Two sentence. Three sentence."
        orch.handle_request("Single user query")

        turns = mem_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)

    def test_tts_purity(self):
        """Verify that conversation history blocks are never spoken by Piper TTS."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        self.llm_backend.canned_response = "First answer."
        orch.handle_request("First question.")

        self.llm_backend.canned_response = "Second answer."
        orch.handle_request("Second question.")

        for spoken in self.tts_calls:
            self.assertNotIn("[CONVERSATION HISTORY]", spoken)
            self.assertNotIn("User:", spoken)
            self.assertNotIn("Assistant:", spoken)
            self.assertNotIn("First question", spoken)

    def test_legacy_session_memory_property_and_reset(self):
        """Verify backward compatibility of session_memory property and reset_memory()."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        self.llm_backend.canned_response = "Hello there!"
        orch.handle_request("Hi ARIS")

        # session_memory reflects the recorded turn
        mem = orch.session_memory
        self.assertEqual(len(mem), 2)
        self.assertEqual(mem[0], {"role": "user", "content": "Hi ARIS"})
        self.assertEqual(mem[1], {"role": "assistant", "content": "Hello there!"})

        # reset_memory() clears conversation
        orch.reset_memory()
        self.assertEqual(orch.session_memory, [])
        self.assertEqual(len(mem_mgr.get_recent_conversation()), 0)

    def test_specialized_media_agent_coexistence(self):
        """Verify MediaAgent operations coexist without interference or corruption."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)

        player = MockMediaPlayer()
        search = MockMediaSearch()
        media_agent = MediaAgent(media_search=search, media_player=player)

        orch = Orchestrator(
            state_manager=self.state_manager,
            llm_manager=self.llm_manager,
            system_prompt="ARIS",
            media_agent=media_agent,
            memory_manager=mem_mgr,
            tts_enqueue_callback=self._tts_callback,
        )

        orch.handle_request("please stop the music")
        self.assertIn("Music stopped.", self.tts_calls)
        turns = mem_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].user_message, "please stop the music")
        self.assertEqual(turns[0].assistant_message, "Music stopped.")
        orch.close()

    def test_vision_media_and_fallback_paths_record_turns_cleanly(self):
        """Stage A Step 3: Vision, Media, Search fallback, and Action fallback paths record exactly one turn cleanly."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)

        player = MockMediaPlayer()
        search = MockMediaSearch()
        media_agent = MediaAgent(media_search=search, media_player=player)
        vision_agent = VisionAgent(camera=MockCamera(), vision_model=MockVisionModel())

        from agents.internet_agent import InternetAgent
        offline_net = InternetAgent()
        offline_net.is_connected = lambda **kwargs: False

        orch = Orchestrator(
            state_manager=self.state_manager,
            llm_manager=self.llm_manager,
            system_prompt="ARIS",
            internet_agent=offline_net,
            media_agent=media_agent,
            vision_agent=vision_agent,
            memory_manager=mem_mgr,
            tts_enqueue_callback=self._tts_callback,
        )

        # 1. Media play & control paths record turns without creating false music_preference facts
        orch.handle_request("Play I love rock music")
        time.sleep(0.05)
        self.assertEqual(len(mem_mgr.get_recent_conversation()), 1)
        self.assertEqual(len(mem_mgr.list_memories()), 0, "Media song title must not trigger FactExtractor")

        # 2. Vision path records turn (with isolated temp capture path or existing MockCamera check)
        orch_no_vis = self._create_orchestrator(memory_manager=mem_mgr)
        orch_no_vis.handle_request("What do you see?")
        turns = mem_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[-1].assistant_message, "My vision system is not currently configured.")

        # 3. Vision with mock VisionAgent (analyze_image path via img_path)
        mock_img = os.path.join(tempfile.gettempdir(), "aris_stage_a_test_img.png")
        with open(mock_img, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        try:
            orch.handle_request("Describe this photo", img_path=mock_img)
            turns = mem_mgr.get_recent_conversation()
            self.assertEqual(len(turns), 3)
            self.assertEqual(turns[-1].user_message, "Describe this photo")
            self.assertEqual(turns[-1].assistant_message, "I see a blue test object.")
        finally:
            if os.path.exists(mock_img):
                os.remove(mock_img)

        # 4. Offline web search fallback records turn
        orch.handle_request("Search for robotics news")
        turns = mem_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 4)
        self.assertEqual(turns[-1].assistant_message, "I cannot search the web because I am offline.")

        # 5. LLM action fallback path (CHAT_FALLBACK / INVALID_ACTION) records exactly once
        self.llm_backend.canned_response = '{"action": "unknown_fake_tool", "value": "x"}'
        orch.handle_request("Do something unknown")
        turns = mem_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 5)
        self.assertEqual(turns[-1].assistant_message, "I am not sure how to do that.")

        orch_no_vis.close()
        orch.close()

    def test_performance_overhead_benchmark(self):
        """Benchmark overhead of context retrieval and turn recording relative to mock LLM."""
        mock_store = MockMemoryStore()
        mem_mgr = MemoryManager(mock_store)
        orch = self._create_orchestrator(memory_manager=mem_mgr)

        iterations = 50
        t0 = time.perf_counter()
        for i in range(iterations):
            orch.handle_request(f"Test query {i}?")
        total_time = time.perf_counter() - t0
        avg_ms = (total_time / iterations) * 1000

        print("\n" + "=" * 60)
        print("ARIS Phase 9.5 — Orchestrator Memory Integration Overhead")
        print("=" * 60)
        print(f"  Total time for {iterations} turns: {total_time:.4f} s")
        print(f"  Average dispatch + memory latency: {avg_ms:.3f} ms / turn")
        print("=" * 60)

        # Average latency per turn with mock LLM and memory should be under 5ms
        self.assertLess(avg_ms, 5.0)


if __name__ == "__main__":
    unittest.main()
