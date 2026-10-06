"""ARIS Phase 9.4 — MemoryManager and Context Builder Unit Tests.

Validates:
A. Construction & Dependency Injection (MockMemoryStore, SQLiteMemoryStore, type safety).
B. Conversation Management (record complete turns, retrieve, chronological order, clear).
C. Bounded Context Window (10-turn default sliding window, oldest-to-newest ordering).
D. Long-Term Memory (remember, get_memory, get_memory_by_key, list, filter, forget, clear).
E. Context Builder Formatting (conversation-only, memory-only, combined, empty, determinism).
F. Domain Isolation (clearing conversation preserves memory; clearing memory preserves conversation).
G. Mock vs. SQLite Backend Parity.
H. SQLite Persistence & Restart Simulation.
I. Decoupling Verification (zero imports of Ollama, LLMManager, AudioAgent, MediaAgent, VisionAgent).
J. Performance Baseline Benchmark.
"""

import ast
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from memory.memory_interface import (
    BaseMemoryStore,
    ConversationTurn,
    MemoryEntry,
)
from memory.memory_manager import (
    DEFAULT_CONTEXT_TURNS,
    MemoryManager,
)
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore


class TestMemoryManagerConstruction(unittest.TestCase):
    """Test MemoryManager instantiation, dependency injection, and validations."""

    def test_construction_with_mock_store(self):
        """Verify initialization with MockMemoryStore."""
        mock_store = MockMemoryStore()
        manager = MemoryManager(mock_store)
        self.assertIs(manager.store, mock_store)
        self.assertEqual(manager.default_context_turns, DEFAULT_CONTEXT_TURNS)

    def test_construction_with_sqlite_store(self):
        """Verify initialization with SQLiteMemoryStore."""
        sqlite_store = SQLiteMemoryStore(":memory:")
        try:
            manager = MemoryManager(sqlite_store, default_context_turns=8)
            self.assertIs(manager.store, sqlite_store)
            self.assertEqual(manager.default_context_turns, 8)
        finally:
            sqlite_store.close()

    def test_invalid_store_raises_type_error(self):
        """Verify TypeError when store is not a BaseMemoryStore."""
        with self.assertRaises(TypeError):
            MemoryManager(None)  # type: ignore

        with self.assertRaises(TypeError):
            MemoryManager({"not": "a_store"})  # type: ignore

        with self.assertRaises(TypeError):
            MemoryManager("invalid_store")  # type: ignore

    def test_invalid_context_turns_raises_value_error(self):
        """Verify ValueError when default_context_turns is non-positive or non-integer."""
        mock_store = MockMemoryStore()
        with self.assertRaises(ValueError):
            MemoryManager(mock_store, default_context_turns=0)

        with self.assertRaises(ValueError):
            MemoryManager(mock_store, default_context_turns=-5)

        with self.assertRaises(ValueError):
            MemoryManager(mock_store, default_context_turns="10")  # type: ignore


class TestConversationManagement(unittest.TestCase):
    """Test recording turns, retrieving, and clearing conversation history."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)

    def test_record_turn_validation(self):
        """Verify record_conversation_turn validates messages and assigns ID."""
        turn_id = self.manager.record_conversation_turn("Hello ARIS", "Greetings!")
        self.assertIsInstance(turn_id, int)
        self.assertGreater(turn_id, 0)

        # Empty user message rejected
        with self.assertRaises(ValueError):
            self.manager.record_conversation_turn("", "Assistant reply")

        # Empty assistant message rejected
        with self.assertRaises(ValueError):
            self.manager.record_conversation_turn("User message", "   ")

    def test_record_turn_with_metadata_and_timestamp(self):
        """Verify optional metadata and timestamp are recorded."""
        turn_id = self.manager.record_conversation_turn(
            user_message="What is the weather?",
            assistant_message="It is sunny.",
            metadata={"intent": "LIVE_INFORMATION"},
            timestamp=1700000000.0,
        )
        turns = self.manager.get_recent_conversation(limit=1)
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].id, turn_id)
        self.assertEqual(turns[0].metadata.get("intent"), "LIVE_INFORMATION")
        self.assertEqual(turns[0].timestamp, 1700000000.0)

    def test_clear_conversation(self):
        """Verify clearing removes turns and returns correct count."""
        self.manager.record_conversation_turn("U1", "A1")
        self.manager.record_conversation_turn("U2", "A2")
        self.assertEqual(len(self.manager.get_recent_conversation()), 2)

        cleared = self.manager.clear_conversation()
        self.assertEqual(cleared, 2)
        self.assertEqual(len(self.manager.get_recent_conversation()), 0)


class TestBoundedContextWindow(unittest.TestCase):
    """Test sliding context window logic, boundaries, and chronological ordering."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store, default_context_turns=10)

    def test_bounded_window_sliding_behavior(self):
        """Record 15 turns; verify default retrieval returns exactly the 10 newest in chronological order."""
        for i in range(1, 16):
            self.manager.record_conversation_turn(f"User {i}", f"Assistant {i}")

        recent = self.manager.get_recent_conversation()
        self.assertEqual(len(recent), 10)

        # Should be turns 6 to 15
        self.assertEqual(recent[0].user_message, "User 6")
        self.assertEqual(recent[0].assistant_message, "Assistant 6")
        self.assertEqual(recent[-1].user_message, "User 15")
        self.assertEqual(recent[-1].assistant_message, "Assistant 15")

        # Verify strict chronological progression
        for idx in range(len(recent) - 1):
            curr_num = int(recent[idx].user_message.split()[1])
            next_num = int(recent[idx + 1].user_message.split()[1])
            self.assertEqual(next_num, curr_num + 1)

    def test_custom_limit_override(self):
        """Verify explicit limit parameter overrides default_context_turns."""
        for i in range(1, 10):
            self.manager.record_conversation_turn(f"User {i}", f"Assistant {i}")

        recent_3 = self.manager.get_recent_conversation(limit=3)
        self.assertEqual(len(recent_3), 3)
        self.assertEqual(recent_3[0].user_message, "User 7")
        self.assertEqual(recent_3[2].user_message, "User 9")


class TestLongTermMemoryOperations(unittest.TestCase):
    """Test remember, get, key lookup, update, forget, and listing."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)

    def test_remember_and_get(self):
        """Verify remember creates valid memory and get retrieves it."""
        m_id = self.manager.remember(
            category="profile",
            key="user_name",
            value="Aditya",
            confidence=0.98,
            metadata={"source": "voice"},
        )
        self.assertIsInstance(m_id, int)
        entry = self.manager.get_memory(m_id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.key, "user_name")
        self.assertEqual(entry.value, "Aditya")
        self.assertAlmostEqual(entry.confidence, 0.98)
        self.assertEqual(entry.metadata.get("source"), "voice")

    def test_get_memory_by_key(self):
        """Verify get_memory_by_key finds entry case-insensitively."""
        self.manager.remember("preference", "favorite_music", "Queen")
        self.manager.remember("preference", "theme", "dark")

        entry = self.manager.get_memory_by_key("preference", "Favorite_Music")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.value, "Queen")

        missing = self.manager.get_memory_by_key("preference", "non_existent")
        self.assertIsNone(missing)

    def test_update_memory(self):
        """Verify update_memory modifies entry and updates timestamp."""
        m_id = self.manager.remember("preference", "volume", "70")
        entry = self.manager.get_memory(m_id)
        self.assertIsNotNone(entry)

        entry.value = "85"
        updated = self.manager.update_memory(entry)
        self.assertTrue(updated)

        retrieved = self.manager.get_memory(m_id)
        self.assertEqual(retrieved.value, "85")

    def test_forget(self):
        """Verify forget removes memory and returns True; missing returns False."""
        m_id = self.manager.remember("fact", "planet", "Earth")
        self.assertTrue(self.manager.forget(m_id))
        self.assertIsNone(self.manager.get_memory(m_id))
        self.assertFalse(self.manager.forget(m_id))

    def test_list_and_clear_memories(self):
        """Verify listing all and clearing by category."""
        self.manager.remember("cat_a", "k1", "v1")
        self.manager.remember("cat_a", "k2", "v2")
        self.manager.remember("cat_b", "k3", "v3")

        self.assertEqual(len(self.manager.list_memories()), 3)
        self.assertEqual(len(self.manager.list_memories("cat_a")), 2)

        cleared_a = self.manager.clear_memories("cat_a")
        self.assertEqual(cleared_a, 2)
        self.assertEqual(len(self.manager.list_memories()), 1)

        cleared_all = self.manager.clear_memories()
        self.assertEqual(cleared_all, 1)
        self.assertEqual(len(self.manager.list_memories()), 0)


class TestContextBuilderFormatting(unittest.TestCase):
    """Test format_conversation_context, format_memory_context, and build_context."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)

    def test_empty_context_behavior(self):
        """Verify build_context returns empty string when store has no data."""
        self.assertEqual(self.manager.format_conversation_context(), "")
        self.assertEqual(self.manager.format_memory_context(), "")
        self.assertEqual(self.manager.build_context(), "")

    def test_conversation_only_context(self):
        """Verify conversation formatting with section header and turns."""
        self.manager.record_conversation_turn("Hello ARIS", "Hello! How can I help?")
        self.manager.record_conversation_turn("Play music", "Playing your music.")

        ctx = self.manager.format_conversation_context()
        self.assertTrue(ctx.startswith("[CONVERSATION HISTORY]"))
        self.assertIn("User: Hello ARIS", ctx)
        self.assertIn("Assistant: Hello! How can I help?", ctx)
        self.assertIn("User: Play music", ctx)
        self.assertIn("Assistant: Playing your music.", ctx)

    def test_memory_only_context(self):
        """Verify memory formatting with section header and sorted entries."""
        self.manager.remember("profile", "user_name", "Aditya")
        self.manager.remember("preference", "favorite_genre", "Rock")

        ctx = self.manager.format_memory_context()
        self.assertTrue(ctx.startswith("[LONG-TERM MEMORY]"))
        self.assertIn("- preference/favorite_genre: Rock", ctx)
        self.assertIn("- profile/user_name: Aditya", ctx)

    def test_combined_context_formatting(self):
        """Verify build_context combines both sections separated cleanly."""
        self.manager.record_conversation_turn("Hi", "Hello")
        self.manager.remember("profile", "name", "Aditya")

        ctx = self.manager.build_context(include_conversation=True, include_memories=True)
        self.assertIn("[CONVERSATION HISTORY]", ctx)
        self.assertIn("[LONG-TERM MEMORY]", ctx)

        # Check section ordering: conversation first, then long-term memory
        conv_idx = ctx.find("[CONVERSATION HISTORY]")
        mem_idx = ctx.find("[LONG-TERM MEMORY]")
        self.assertLess(conv_idx, mem_idx)

    def test_context_toggles(self):
        """Verify include_conversation and include_memories toggle flags."""
        self.manager.record_conversation_turn("Hi", "Hello")
        self.manager.remember("profile", "name", "Aditya")

        # Conversation only
        c_only = self.manager.build_context(include_conversation=True, include_memories=False)
        self.assertIn("[CONVERSATION HISTORY]", c_only)
        self.assertNotIn("[LONG-TERM MEMORY]", c_only)

        # Memory only
        m_only = self.manager.build_context(include_conversation=False, include_memories=True)
        self.assertNotIn("[CONVERSATION HISTORY]", m_only)
        self.assertIn("[LONG-TERM MEMORY]", m_only)

        # Neither
        none_ctx = self.manager.build_context(include_conversation=False, include_memories=False)
        self.assertEqual(none_ctx, "")

    def test_deterministic_output(self):
        """Verify repeated calls to build_context produce 100% identical outputs."""
        self.manager.record_conversation_turn("Query 1", "Response 1")
        self.manager.record_conversation_turn("Query 2", "Response 2")
        self.manager.remember("cat_b", "k2", "v2")
        self.manager.remember("cat_a", "k1", "v1")

        call1 = self.manager.build_context()
        call2 = self.manager.build_context()
        call3 = self.manager.build_context()

        self.assertEqual(call1, call2)
        self.assertEqual(call2, call3)


class TestDomainIsolation(unittest.TestCase):
    """Verify isolation between short-term conversation and long-term memory."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)

    def test_clear_conversation_preserves_memories(self):
        self.manager.record_conversation_turn("Hi", "Hello")
        self.manager.remember("fact", "k", "v")

        self.manager.clear_conversation()
        self.assertEqual(len(self.manager.get_recent_conversation()), 0)
        self.assertEqual(len(self.manager.list_memories()), 1)

    def test_clear_memories_preserves_conversation(self):
        self.manager.record_conversation_turn("Hi", "Hello")
        self.manager.remember("fact", "k", "v")

        self.manager.clear_memories()
        self.assertEqual(len(self.manager.list_memories()), 0)
        self.assertEqual(len(self.manager.get_recent_conversation()), 1)


class TestBackendParityAndRestartPersistence(unittest.TestCase):
    """Verify MemoryManager behaves identically across Mock and SQLite backends, and persists."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_manager_persist.db")
        self.mock_store = MockMemoryStore()
        self.sqlite_store = SQLiteMemoryStore(self.db_path)

        self.mock_manager = MemoryManager(self.mock_store)
        self.sqlite_manager = MemoryManager(self.sqlite_store)

    def tearDown(self):
        self.sqlite_manager.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_backend_parity(self):
        """Execute identical sequence on Mock and SQLite managers; verify identical results."""
        # 1. Record turns
        t1_m = self.mock_manager.record_conversation_turn("Turn 1", "Reply 1")
        t1_s = self.sqlite_manager.record_conversation_turn("Turn 1", "Reply 1")
        self.assertEqual(t1_m, t1_s)

        # 2. Remember facts
        m1_m = self.mock_manager.remember("profile", "city", "Mumbai")
        m1_s = self.sqlite_manager.remember("profile", "city", "Mumbai")
        self.assertEqual(m1_m, m1_s)

        # 3. Context string output parity
        mock_ctx = self.mock_manager.build_context()
        sqlite_ctx = self.sqlite_manager.build_context()
        self.assertEqual(mock_ctx, sqlite_ctx)

    def test_restart_persistence(self):
        """Close SQLite manager, create a new manager on same DB, verify persistence."""
        self.sqlite_manager.record_conversation_turn(
            user_message="Remember I like jazz",
            assistant_message="Noted, you like jazz.",
        )
        self.sqlite_manager.remember(
            category="preference",
            key="music",
            value="jazz",
        )
        ctx_before = self.sqlite_manager.build_context()
        self.sqlite_manager.close()

        # Reopen in new manager instance
        reopened_store = SQLiteMemoryStore(self.db_path)
        try:
            reopened_manager = MemoryManager(reopened_store)
            ctx_after = reopened_manager.build_context()
            self.assertEqual(ctx_before, ctx_after)

            # Verify specific objects
            mem = reopened_manager.get_memory_by_key("preference", "music")
            self.assertIsNotNone(mem)
            self.assertEqual(mem.value, "jazz")

            turns = reopened_manager.get_recent_conversation()
            self.assertEqual(len(turns), 1)
            self.assertEqual(turns[0].user_message, "Remember I like jazz")
        finally:
            reopened_store.close()


class TestDecouplingAndIndependence(unittest.TestCase):
    """Verify MemoryManager has zero imports or dependencies on LLM models or agents."""

    def test_ast_imports_audit(self):
        """Inspect memory/memory_manager.py AST to verify zero coupling to LLM or domain agents."""
        manager_file = os.path.join(PROJECT_ROOT, "memory", "memory_manager.py")
        with open(manager_file, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename="memory_manager.py")

        imported_modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_modules.add(node.module.split(".")[0])

        forbidden = {
            "agents",
            "audio_agent",
            "media_agent",
            "vision_agent",
            "orchestrator",
            "intent_router",
            "ollama",
            "gemma",
            "llm_manager",
            "core",
            "tools",
        }
        intersection = imported_modules.intersection(forbidden)
        self.assertEqual(
            intersection,
            set(),
            f"MemoryManager improperly imports prohibited modules: {intersection}",
        )


class TestPerformanceBenchmark(unittest.TestCase):
    """Benchmark MemoryManager overhead across basic operations."""

    def setUp(self):
        self.store = SQLiteMemoryStore(":memory:")
        self.manager = MemoryManager(self.store)

    def tearDown(self):
        self.manager.close()

    def test_measure_manager_latency(self):
        n = 100

        # Benchmark record_conversation_turn
        t0 = time.perf_counter()
        for i in range(n):
            self.manager.record_conversation_turn(f"User utterance {i}", f"Assistant reply {i}")
        t_record = (time.perf_counter() - t0) / n

        # Benchmark get_recent_conversation (bounded 10 turns)
        t0 = time.perf_counter()
        for _ in range(n):
            self.manager.get_recent_conversation(limit=10)
        t_get_conv = (time.perf_counter() - t0) / n

        # Benchmark remember
        t0 = time.perf_counter()
        m_ids = []
        for i in range(n):
            m_ids.append(self.manager.remember("perf", f"k_{i}", f"val_{i}"))
        t_remember = (time.perf_counter() - t0) / n

        # Benchmark get_memory
        t0 = time.perf_counter()
        for mid in m_ids:
            self.manager.get_memory(mid)
        t_get_mem = (time.perf_counter() - t0) / n

        # Benchmark build_context (both conversation + memory)
        t0 = time.perf_counter()
        for _ in range(n):
            self.manager.build_context()
        t_build_ctx = (time.perf_counter() - t0) / n

        print("\n" + "=" * 60)
        print("ARIS Phase 9.4 — MemoryManager Performance Baseline (100 ops)")
        print("=" * 60)
        print(f"  record_conversation_turn(): {t_record * 1000:6.3f} ms ({t_record * 1e6:6.1f} us)")
        print(f"  get_recent_conversation():  {t_get_conv * 1000:6.3f} ms ({t_get_conv * 1e6:6.1f} us)")
        print(f"  remember():                 {t_remember * 1000:6.3f} ms ({t_remember * 1e6:6.1f} us)")
        print(f"  get_memory():               {t_get_mem * 1000:6.3f} ms ({t_get_mem * 1e6:6.1f} us)")
        print(f"  build_context():            {t_build_ctx * 1000:6.3f} ms ({t_build_ctx * 1e6:6.1f} us)")
        print("=" * 60)

        # Ensure manager overhead is negligible (< 5ms per op)
        self.assertLess(t_record, 0.005)
        self.assertLess(t_get_conv, 0.005)
        self.assertLess(t_remember, 0.005)
        self.assertLess(t_get_mem, 0.005)
        self.assertLess(t_build_ctx, 0.005)


if __name__ == "__main__":
    unittest.main()
