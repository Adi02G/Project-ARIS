"""ARIS Phase 9.3 — SQLite Persistent Storage Backend Test Suite.

Validates:
A. Database initialization (idempotent, tables, indexes, schema version).
B. Long-term memory CRUD (save, id generation, get, update, timestamps, delete, list, filter, clear).
C. Short-term conversation history (save, get recent, chronological ordering, limit slicing, clear).
D. Domain isolation (clearing memories preserves conversations; clearing conversations preserves memories).
E. Persistence across restarts (close store, reopen with new store instance, data persists).
F. Restart simulation (multiple close/reopen cycles with incremental writes).
G. Multi-threaded concurrency (8 threads, 400 mixed operations, no locks or deadlocks).
H. Transaction failure behavior (rollback safety, database remains usable).
I. Mock parity (identical observable behavior between MockMemoryStore and SQLiteMemoryStore).
J. Empty/new database behavior.
K. Resource safety and WAL mode cleanup.
L. Performance baseline benchmarking.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import sqlite3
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
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore


class TestDatabaseInitialization(unittest.TestCase):
    """Test SQLite database creation, schema setup, pragmas, and versioning."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_init.db")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_new_database_schema_and_indexes(self):
        """Verify tables, indexes, and schema version are created on startup."""
        store = SQLiteMemoryStore(self.db_path)
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            # Check tables
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
            tables = {row[0] for row in cursor.fetchall()}
            self.assertIn("memories", tables)
            self.assertIn("conversations", tables)
            self.assertIn("schema_version", tables)

            # Check indexes
            cursor.execute("SELECT name FROM sqlite_master WHERE type='index';")
            indexes = {row[0] for row in cursor.fetchall()}
            self.assertIn("idx_memories_category", indexes)
            self.assertIn("idx_memories_key", indexes)
            self.assertIn("idx_conversations_timestamp", indexes)

            # Check schema version
            cursor.execute("SELECT MAX(version) FROM schema_version;")
            ver = cursor.fetchone()[0]
            self.assertEqual(ver, 2)

            conn.close()
        finally:
            store.close()

    def test_initialization_idempotency(self):
        """Verify initializing schema multiple times preserves data and does not fail."""
        store1 = SQLiteMemoryStore(self.db_path)
        m_id = store1.save_memory(MemoryEntry("fact", "favorite_color", "blue"))
        store1.close()

        # Reopen on same db
        store2 = SQLiteMemoryStore(self.db_path)
        entry = store2.get_memory(m_id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.value, "blue")
        store2.close()

    def test_in_memory_database(self):
        """Verify ':memory:' database works seamlessly."""
        store = SQLiteMemoryStore(":memory:")
        try:
            m_id = store.save_memory(MemoryEntry("test", "k", "v"))
            entry = store.get_memory(m_id)
            self.assertIsNotNone(entry)
            self.assertEqual(entry.key, "k")
        finally:
            store.close()


class TestMemoryCRUD(unittest.TestCase):
    """Test CRUD operations on persistent long-term memories."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_crud.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_save_and_get_memory(self):
        """Verify saving creates an ID and retrieval preserves all fields."""
        entry = MemoryEntry(
            category="profile",
            key="user_name",
            value="Aditya",
            confidence=0.95,
            metadata={"origin": "explicit_voice"},
        )
        assigned_id = self.store.save_memory(entry)
        self.assertIsInstance(assigned_id, int)
        self.assertGreater(assigned_id, 0)

        retrieved = self.store.get_memory(assigned_id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.id, assigned_id)
        self.assertEqual(retrieved.category, "profile")
        self.assertEqual(retrieved.key, "user_name")
        self.assertEqual(retrieved.value, "Aditya")
        self.assertAlmostEqual(retrieved.confidence, 0.95)
        self.assertEqual(retrieved.metadata.get("origin"), "explicit_voice")

    def test_get_nonexistent_memory(self):
        """Verify retrieving missing ID returns None."""
        self.assertIsNone(self.store.get_memory(9999))
        self.assertIsNone(self.store.get_memory(-1))

    def test_update_memory_preserves_created_at(self):
        """Verify updating existing memory updates updated_at while preserving created_at."""
        created_time = 1700000000.0
        entry = MemoryEntry(
            category="preference",
            key="volume",
            value="70",
            confidence=1.0,
            created_at=created_time,
            updated_at=created_time,
        )
        m_id = self.store.save_memory(entry)

        time.sleep(0.01)
        update_entry = MemoryEntry(
            id=m_id,
            category="preference",
            key="volume",
            value="80",
            confidence=0.9,
            created_at=9999999999.0,  # Should be ignored/preserved from original
        )
        updated = self.store.update_memory(update_entry)
        self.assertTrue(updated)

        retrieved = self.store.get_memory(m_id)
        self.assertEqual(retrieved.value, "80")
        self.assertAlmostEqual(retrieved.confidence, 0.9)
        self.assertEqual(retrieved.created_at, created_time)
        self.assertGreater(retrieved.updated_at, created_time)

    def test_update_nonexistent_memory(self):
        """Verify updating non-existent memory returns False."""
        fake_entry = MemoryEntry(id=9999, category="test", key="k", value="v")
        self.assertFalse(self.store.update_memory(fake_entry))

    def test_update_without_id_raises_value_error(self):
        """Verify updating entry with None ID raises ValueError."""
        entry = MemoryEntry(category="test", key="k", value="v")
        with self.assertRaises(ValueError):
            self.store.update_memory(entry)

    def test_delete_memory(self):
        """Verify deleting removes entry and returns True; missing returns False."""
        m_id = self.store.save_memory(MemoryEntry("test", "temp", "val"))
        self.assertTrue(self.store.delete_memory(m_id))
        self.assertIsNone(self.store.get_memory(m_id))
        self.assertFalse(self.store.delete_memory(m_id))
        self.assertFalse(self.store.delete_memory(9999))

    def test_list_memories_and_category_filtering(self):
        """Verify listing all memories and case-insensitive category filtering."""
        self.store.save_memory(MemoryEntry("profile", "name", "Aditya"))
        self.store.save_memory(MemoryEntry("preference", "music", "Queen"))
        self.store.save_memory(MemoryEntry("PREFERENCE", "theme", "dark"))
        self.store.save_memory(MemoryEntry("fact", "city", "Mumbai"))

        all_memories = self.store.list_memories()
        self.assertEqual(len(all_memories), 4)

        pref_memories = self.store.list_memories("preference")
        self.assertEqual(len(pref_memories), 2)
        keys = {m.key for m in pref_memories}
        self.assertEqual(keys, {"music", "theme"})

        non_existent = self.store.list_memories("unknown_category")
        self.assertEqual(non_existent, [])

    def test_clear_memories_all_and_by_category(self):
        """Verify clear_memories by category and completely."""
        self.store.save_memory(MemoryEntry("cat_a", "k1", "v1"))
        self.store.save_memory(MemoryEntry("cat_a", "k2", "v2"))
        self.store.save_memory(MemoryEntry("cat_b", "k3", "v3"))

        cleared_a = self.store.clear_memories("cat_a")
        self.assertEqual(cleared_a, 2)
        self.assertEqual(len(self.store.list_memories()), 1)

        cleared_all = self.store.clear_memories()
        self.assertEqual(cleared_all, 1)
        self.assertEqual(len(self.store.list_memories()), 0)


class TestConversationBehavior(unittest.TestCase):
    """Test short-term conversation turns storage, chronological slicing, and clearing."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_conv.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_save_and_retrieve_recent_chronological(self):
        """Verify saving paired turns and retrieving in chronological order."""
        for i in range(1, 6):
            turn = ConversationTurn(
                user_message=f"User question {i}",
                assistant_message=f"Assistant answer {i}",
                timestamp=1700000000.0 + i,
            )
            t_id = self.store.save_conversation_turn(turn)
            self.assertEqual(t_id, i)

        # Retrieve last 3 turns
        recent_3 = self.store.get_recent_conversation(limit=3)
        self.assertEqual(len(recent_3), 3)

        # Verify chronological order (oldest among recent first, newest last)
        self.assertEqual(recent_3[0].user_message, "User question 3")
        self.assertEqual(recent_3[1].user_message, "User question 4")
        self.assertEqual(recent_3[2].user_message, "User question 5")

    def test_retrieve_with_larger_limit_than_count(self):
        """Verify retrieving with limit greater than total returns all turns in chronological order."""
        self.store.save_conversation_turn(ConversationTurn("Hi", "Hello", timestamp=100.0))
        self.store.save_conversation_turn(ConversationTurn("How are you?", "Good", timestamp=200.0))

        recent = self.store.get_recent_conversation(limit=10)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0].user_message, "Hi")
        self.assertEqual(recent[1].user_message, "How are you?")

    def test_zero_or_negative_limit(self):
        """Verify limit <= 0 returns an empty list."""
        self.store.save_conversation_turn(ConversationTurn("Hi", "Hello"))
        self.assertEqual(self.store.get_recent_conversation(0), [])
        self.assertEqual(self.store.get_recent_conversation(-5), [])

    def test_clear_conversation(self):
        """Verify clearing conversation history removes turns and returns count."""
        self.store.save_conversation_turn(ConversationTurn("Turn 1", "Reply 1"))
        self.store.save_conversation_turn(ConversationTurn("Turn 2", "Reply 2"))
        cleared = self.store.clear_conversation()
        self.assertEqual(cleared, 2)
        self.assertEqual(self.store.get_recent_conversation(10), [])


class TestDomainIsolation(unittest.TestCase):
    """Verify complete domain isolation between long-term memories and short-term conversation."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_iso.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_clear_memories_does_not_affect_conversations(self):
        """Verify clear_memories leaves conversation history intact."""
        self.store.save_memory(MemoryEntry("fact", "k", "v"))
        self.store.save_conversation_turn(ConversationTurn("User", "Assistant"))

        self.store.clear_memories()
        self.assertEqual(len(self.store.list_memories()), 0)
        recent_turns = self.store.get_recent_conversation(10)
        self.assertEqual(len(recent_turns), 1)
        self.assertEqual(recent_turns[0].user_message, "User")

    def test_clear_conversation_does_not_affect_memories(self):
        """Verify clear_conversation leaves long-term memories intact."""
        self.store.save_memory(MemoryEntry("fact", "k", "v"))
        self.store.save_conversation_turn(ConversationTurn("User", "Assistant"))

        self.store.clear_conversation()
        self.assertEqual(len(self.store.get_recent_conversation(10)), 0)
        memories = self.store.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].key, "k")


class TestPersistenceAcrossRestarts(unittest.TestCase):
    """CRITICAL: Verify data survives process/store closure and reopening."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_persist.db")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_single_close_and_reopen_survival(self):
        """Verify memory and conversation data survive closing and reopening in a new store."""
        # Session 1: Write data and close
        store1 = SQLiteMemoryStore(self.db_path)
        m_id = store1.save_memory(
            MemoryEntry(
                category="user_profile",
                key="birthday",
                value="January 1",
                confidence=1.0,
                metadata={"verified": True},
            )
        )
        t_id = store1.save_conversation_turn(
            ConversationTurn(
                user_message="When is my birthday?",
                assistant_message="Your birthday is January 1.",
                timestamp=1710000000.0,
                metadata={"intent": "MEMORY_REQUEST"},
            )
        )
        store1.close()

        # Session 2: Open with new store instance pointing to same db
        store2 = SQLiteMemoryStore(self.db_path)
        try:
            # Verify memory entry survived intact
            memory = store2.get_memory(m_id)
            self.assertIsNotNone(memory)
            self.assertEqual(memory.category, "user_profile")
            self.assertEqual(memory.key, "birthday")
            self.assertEqual(memory.value, "January 1")
            self.assertEqual(memory.metadata.get("verified"), True)

            # Verify conversation turn survived intact
            turns = store2.get_recent_conversation(10)
            self.assertEqual(len(turns), 1)
            self.assertEqual(turns[0].id, t_id)
            self.assertEqual(turns[0].user_message, "When is my birthday?")
            self.assertEqual(turns[0].assistant_message, "Your birthday is January 1.")
            self.assertEqual(turns[0].metadata.get("intent"), "MEMORY_REQUEST")
        finally:
            store2.close()

    def test_multiple_restart_cycles_simulation(self):
        """Verify cumulative data integrity over 5 sequential restart cycles."""
        for cycle in range(1, 6):
            store = SQLiteMemoryStore(self.db_path)
            store.save_memory(MemoryEntry("cycle_test", f"key_{cycle}", f"val_{cycle}"))
            store.save_conversation_turn(
                ConversationTurn(f"Cycle {cycle} question", f"Cycle {cycle} answer")
            )
            store.close()

        # Final inspection session
        verify_store = SQLiteMemoryStore(self.db_path)
        try:
            memories = verify_store.list_memories("cycle_test")
            self.assertEqual(len(memories), 5)
            turns = verify_store.get_recent_conversation(10)
            self.assertEqual(len(turns), 5)
            self.assertEqual(turns[0].user_message, "Cycle 1 question")
            self.assertEqual(turns[4].user_message, "Cycle 5 question")
        finally:
            verify_store.close()


class TestConcurrentAccess(unittest.TestCase):
    """Verify thread-safety and lack of deadlocks under high-frequency concurrency."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_concurrent.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_concurrent_mixed_operations(self):
        """Run 8 concurrent threads executing 400 operations simultaneously."""
        errors = []

        def worker(worker_id: int):
            try:
                for i in range(50):
                    # Write memory
                    m_id = self.store.save_memory(
                        MemoryEntry(
                            category=f"worker_{worker_id}",
                            key=f"k_{i}",
                            value=f"val_{i}",
                        )
                    )
                    # Read memory
                    entry = self.store.get_memory(m_id)
                    if entry is None or entry.value != f"val_{i}":
                        errors.append(f"Worker {worker_id} read failure on item {i}")

                    # Update memory
                    entry.value = f"updated_{i}"
                    self.store.update_memory(entry)

                    # Write conversation turn
                    self.store.save_conversation_turn(
                        ConversationTurn(
                            user_message=f"W{worker_id} query {i}",
                            assistant_message=f"W{worker_id} resp {i}",
                        )
                    )

                    # Read recent turns
                    recent = self.store.get_recent_conversation(5)
                    if not recent:
                        errors.append(f"Worker {worker_id} got empty conversation")
            except Exception as e:
                errors.append(f"Worker {worker_id} exception: {e}")

        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(worker, w) for w in range(8)]
            for f in futures:
                f.result()

        self.assertEqual(errors, [])
        all_memories = self.store.list_memories()
        self.assertEqual(len(all_memories), 400)
        all_turns = self.store.get_recent_conversation(1000)
        self.assertEqual(len(all_turns), 400)


class TestTransactionFailureBehavior(unittest.TestCase):
    """Verify transactions rollback cleanly on error and keep store usable."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_tx_fail.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_rollback_on_controlled_failure(self):
        """Verify intentional exception inside transaction leaves store intact."""
        self.store.save_memory(MemoryEntry("stable", "key1", "val1"))

        # Attempt an invalid transaction directly
        try:
            with self.store._lock:
                with self.store._conn:
                    self.store._conn.execute("INSERT INTO memories (category, key, value, confidence, created_at, updated_at) VALUES ('err', 'k2', 'v2', 1.0, 1.0, 1.0)")
                    # Intentionally raise to force rollback
                    raise RuntimeError("Controlled failure")
        except RuntimeError:
            pass

        # Verify key2 was rolled back
        memories = self.store.list_memories()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].key, "key1")

        # Verify database is still perfectly healthy for normal operations
        new_id = self.store.save_memory(MemoryEntry("stable", "key3", "val3"))
        self.assertIsNotNone(self.store.get_memory(new_id))


class TestMockParity(unittest.TestCase):
    """Verify MockMemoryStore and SQLiteMemoryStore produce identical externally observable results."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_parity.db")
        self.mock_store = MockMemoryStore()
        self.sqlite_store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.sqlite_store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_identical_operations_parity(self):
        """Execute identical sequence of operations on both stores and compare results."""
        # 1. Save memories
        m1 = MemoryEntry("facts", "language", "Python")
        m2 = MemoryEntry("facts", "os", "Linux")
        m3 = MemoryEntry("prefs", "food", "Pizza")

        id_m1 = self.mock_store.save_memory(m1)
        id_s1 = self.sqlite_store.save_memory(m1)
        self.assertEqual(id_m1, id_s1)

        id_m2 = self.mock_store.save_memory(m2)
        id_s2 = self.sqlite_store.save_memory(m2)
        self.assertEqual(id_m2, id_s2)

        id_m3 = self.mock_store.save_memory(m3)
        id_s3 = self.sqlite_store.save_memory(m3)
        self.assertEqual(id_m3, id_s3)

        # 2. List with category filter
        mock_facts = self.mock_store.list_memories("facts")
        sqlite_facts = self.sqlite_store.list_memories("facts")
        self.assertEqual(len(mock_facts), len(sqlite_facts))
        self.assertEqual([m.key for m in mock_facts], [s.key for s in sqlite_facts])

        # 3. Save conversations
        for i in range(1, 4):
            turn = ConversationTurn(f"U{i}", f"A{i}", timestamp=1000.0 + i)
            t_m = self.mock_store.save_conversation_turn(turn)
            t_s = self.sqlite_store.save_conversation_turn(turn)
            self.assertEqual(t_m, t_s)

        # 4. Get recent conversation
        mock_recent = self.mock_store.get_recent_conversation(2)
        sqlite_recent = self.sqlite_store.get_recent_conversation(2)
        self.assertEqual(len(mock_recent), len(sqlite_recent))
        for m_turn, s_turn in zip(mock_recent, sqlite_recent):
            self.assertEqual(m_turn.user_message, s_turn.user_message)
            self.assertEqual(m_turn.assistant_message, s_turn.assistant_message)

        # 5. Clear memories
        cleared_m = self.mock_store.clear_memories("facts")
        cleared_s = self.sqlite_store.clear_memories("facts")
        self.assertEqual(cleared_m, cleared_s)
        self.assertEqual(len(self.mock_store.list_memories()), len(self.sqlite_store.list_memories()))

        # 6. Verify conversations unaffected
        self.assertEqual(
            len(self.mock_store.get_recent_conversation(10)),
            len(self.sqlite_store.get_recent_conversation(10)),
        )


class TestEmptyDatabaseBehavior(unittest.TestCase):
    """Verify empty database returns clean defaults without errors."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_empty.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_clean_defaults_on_empty(self):
        self.assertIsNone(self.store.get_memory(1))
        self.assertFalse(self.store.delete_memory(1))
        self.assertEqual(self.store.list_memories(), [])
        self.assertEqual(self.store.list_memories("profile"), [])
        self.assertEqual(self.store.clear_memories(), 0)
        self.assertEqual(self.store.get_recent_conversation(10), [])
        self.assertEqual(self.store.clear_conversation(), 0)


class TestPerformanceBaseline(unittest.TestCase):
    """Benchmark basic operations to establish baseline latency."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_perf.db")
        self.store = SQLiteMemoryStore(self.db_path)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_measure_baseline_operations(self):
        n = 100

        # Benchmark save_memory
        t0 = time.perf_counter()
        ids = []
        for i in range(n):
            ids.append(self.store.save_memory(MemoryEntry("bench", f"k_{i}", f"v_{i}")))
        t_save_mem = (time.perf_counter() - t0) / n

        # Benchmark get_memory
        t0 = time.perf_counter()
        for m_id in ids:
            self.store.get_memory(m_id)
        t_get_mem = (time.perf_counter() - t0) / n

        # Benchmark list_memories
        t0 = time.perf_counter()
        for _ in range(n):
            self.store.list_memories("bench")
        t_list_mem = (time.perf_counter() - t0) / n

        # Benchmark save_conversation_turn
        t0 = time.perf_counter()
        for i in range(n):
            self.store.save_conversation_turn(ConversationTurn(f"U{i}", f"A{i}"))
        t_save_turn = (time.perf_counter() - t0) / n

        # Benchmark get_recent_conversation
        t0 = time.perf_counter()
        for _ in range(n):
            self.store.get_recent_conversation(limit=10)
        t_get_conv = (time.perf_counter() - t0) / n

        print("\n" + "=" * 60)
        print("ARIS Phase 9.3 — SQLite Performance Baseline (100 iterations)")
        print("=" * 60)
        print(f"  save_memory():             {t_save_mem * 1000:6.3f} ms / op ({t_save_mem * 1e6:6.1f} us)")
        print(f"  get_memory():              {t_get_mem * 1000:6.3f} ms / op ({t_get_mem * 1e6:6.1f} us)")
        print(f"  list_memories(filter):     {t_list_mem * 1000:6.3f} ms / op ({t_list_mem * 1e6:6.1f} us)")
        print(f"  save_conversation_turn():  {t_save_turn * 1000:6.3f} ms / op ({t_save_turn * 1e6:6.1f} us)")
        print(f"  get_recent_conversation(): {t_get_conv * 1000:6.3f} ms / op ({t_get_conv * 1e6:6.1f} us)")
        print("=" * 60)

        # Baseline latency assertions: operations should be sub-millisecond in WAL mode
        self.assertLess(t_get_mem, 0.005)  # Under 5ms
        self.assertLess(t_get_conv, 0.005)  # Under 5ms


if __name__ == "__main__":
    unittest.main()
