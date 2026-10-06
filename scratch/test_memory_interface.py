"""ARIS Phase 9.2: Memory Abstractions and Mock Memory Store Test Suite.

Validates:
1. Data Model Validation: ConversationTurn & MemoryEntry constraints and serialization.
2. MockMemoryStore CRUD: Long-term memory save, get, update, delete, list, clear.
3. Conversation History Behavior: Sequential turns, bounded retrieval, chronological ordering.
4. Category Filtering: Targeted listing and scoped memory clearing.
5. Thread Safety & Concurrency: Multi-threaded operations with zero race conditions or state corruption.
6. Store Isolation: Independent lifecycle of long-term memories vs short-term conversation turns.
7. Interface Compatibility: Formal conformance to BaseMemoryStore contract.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import sys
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


class TestConversationTurn(unittest.TestCase):
    """Test ConversationTurn dataclass validation and serialization."""

    def test_valid_turn_creation(self):
        t0 = time.time()
        turn = ConversationTurn(
            user_message="Hello ARIS!",
            assistant_message="Hello! How can I help you today?",
            timestamp=t0,
            id=1,
            metadata={"intent": "GENERAL_LOCAL_QUERY"},
        )
        self.assertEqual(turn.user_message, "Hello ARIS!")
        self.assertEqual(turn.assistant_message, "Hello! How can I help you today?")
        self.assertEqual(turn.timestamp, t0)
        self.assertEqual(turn.id, 1)
        self.assertEqual(turn.metadata["intent"], "GENERAL_LOCAL_QUERY")

    def test_turn_normalization(self):
        turn = ConversationTurn(
            user_message="  What time is it?   ",
            assistant_message="  It is 10:00 AM. \n",
        )
        self.assertEqual(turn.user_message, "What time is it?")
        self.assertEqual(turn.assistant_message, "It is 10:00 AM.")
        self.assertGreater(turn.timestamp, 0)
        self.assertIsNone(turn.id)

    def test_invalid_empty_user_message(self):
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="", assistant_message="Hi")
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="   ", assistant_message="Hi")
        with self.assertRaises(ValueError):
            ConversationTurn(user_message=None, assistant_message="Hi")

    def test_invalid_empty_assistant_message(self):
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="")
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="   ")
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message=None)

    def test_invalid_timestamp(self):
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="Hello", timestamp=0)
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="Hello", timestamp=-100)
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="Hello", timestamp="yesterday")

    def test_invalid_id(self):
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="Hello", id=0)
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="Hello", id=-5)
        with self.assertRaises(ValueError):
            ConversationTurn(user_message="Hi", assistant_message="Hello", id="invalid_id")

    def test_serialization_roundtrip(self):
        turn = ConversationTurn(
            user_message="Play Queen on YouTube",
            assistant_message="Now playing Queen.",
            timestamp=1700000000.0,
            id=42,
            metadata={"category": "media", "success": True},
        )
        d = turn.to_dict()
        self.assertIsInstance(d, dict)
        self.assertEqual(d["id"], 42)
        self.assertEqual(d["user_message"], "Play Queen on YouTube")

        restored = ConversationTurn.from_dict(d)
        self.assertEqual(restored.id, turn.id)
        self.assertEqual(restored.user_message, turn.user_message)
        self.assertEqual(restored.assistant_message, turn.assistant_message)
        self.assertEqual(restored.timestamp, turn.timestamp)
        self.assertEqual(restored.metadata, turn.metadata)


class TestMemoryEntry(unittest.TestCase):
    """Test MemoryEntry dataclass validation and serialization."""

    def test_valid_entry_creation(self):
        t0 = time.time()
        entry = MemoryEntry(
            category="preference",
            key="favorite_music_genre",
            value="Synthwave",
            confidence=0.95,
            id=10,
            created_at=t0,
            updated_at=t0,
            metadata={"origin": "explicit_user_statement"},
        )
        self.assertEqual(entry.category, "preference")
        self.assertEqual(entry.key, "favorite_music_genre")
        self.assertEqual(entry.value, "Synthwave")
        self.assertEqual(entry.confidence, 0.95)
        self.assertEqual(entry.id, 10)
        self.assertEqual(entry.created_at, t0)

    def test_entry_normalization(self):
        entry = MemoryEntry(
            category="  PROFILE  ",
            key="  user_name  ",
            value="  Aditya  ",
        )
        self.assertEqual(entry.category, "profile")
        self.assertEqual(entry.key, "user_name")
        self.assertEqual(entry.value, "Aditya")
        self.assertEqual(entry.confidence, 1.0)
        self.assertIsNone(entry.id)
        self.assertGreater(entry.created_at, 0)
        self.assertGreater(entry.updated_at, 0)

    def test_invalid_empty_category(self):
        with self.assertRaises(ValueError):
            MemoryEntry(category="", key="k", value="v")
        with self.assertRaises(ValueError):
            MemoryEntry(category="   ", key="k", value="v")

    def test_invalid_empty_key(self):
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="", value="v")
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="   ", value="v")

    def test_invalid_empty_value(self):
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="")
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="   ")

    def test_invalid_confidence_bounds(self):
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="v", confidence=-0.1)
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="v", confidence=1.01)
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="v", confidence="high")

    def test_invalid_timestamps(self):
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="v", created_at=0)
        with self.assertRaises(ValueError):
            MemoryEntry(category="c", key="k", value="v", updated_at=-10)

    def test_serialization_roundtrip(self):
        entry = MemoryEntry(
            category="fact",
            key="user_city",
            value="Bangalore",
            confidence=0.88,
            id=7,
            created_at=1700000000.0,
            updated_at=1700000500.0,
            metadata={"verified": True},
        )
        d = entry.to_dict()
        self.assertEqual(d["category"], "fact")
        self.assertEqual(d["key"], "user_city")
        self.assertEqual(d["value"], "Bangalore")

        restored = MemoryEntry.from_dict(d)
        self.assertEqual(restored.id, entry.id)
        self.assertEqual(restored.category, entry.category)
        self.assertEqual(restored.key, entry.key)
        self.assertEqual(restored.value, entry.value)
        self.assertEqual(restored.confidence, entry.confidence)
        self.assertEqual(restored.created_at, entry.created_at)
        self.assertEqual(restored.updated_at, entry.updated_at)
        self.assertEqual(restored.metadata, entry.metadata)


class TestMockMemoryStoreLongTerm(unittest.TestCase):
    """Test MockMemoryStore long-term memory operations."""

    def setUp(self):
        self.store = MockMemoryStore()

    def test_save_and_get_memory(self):
        entry = MemoryEntry(category="profile", key="name", value="Aditya")
        mem_id = self.store.save_memory(entry)
        self.assertIsInstance(mem_id, int)
        self.assertGreater(mem_id, 0)

        retrieved = self.store.get_memory(mem_id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.id, mem_id)
        self.assertEqual(retrieved.category, "profile")
        self.assertEqual(retrieved.key, "name")
        self.assertEqual(retrieved.value, "Aditya")

    def test_get_nonexistent_memory(self):
        self.assertIsNone(self.store.get_memory(9999))

    def test_save_with_explicit_id(self):
        entry = MemoryEntry(category="preference", key="theme", value="dark", id=50)
        assigned_id = self.store.save_memory(entry)
        self.assertEqual(assigned_id, 50)
        self.assertEqual(self.store.get_memory(50).value, "dark")

        # Next auto ID should exceed 50
        entry2 = MemoryEntry(category="preference", key="lang", value="en")
        next_id = self.store.save_memory(entry2)
        self.assertGreater(next_id, 50)

    def test_update_memory(self):
        entry = MemoryEntry(category="fact", key="location", value="Old Town")
        mem_id = self.store.save_memory(entry)
        saved = self.store.get_memory(mem_id)
        original_created = saved.created_at

        time.sleep(0.01)
        saved.value = "New City"
        saved.confidence = 0.99
        updated_ok = self.store.update_memory(saved)
        self.assertTrue(updated_ok)

        re_read = self.store.get_memory(mem_id)
        self.assertEqual(re_read.value, "New City")
        self.assertEqual(re_read.confidence, 0.99)
        self.assertEqual(re_read.created_at, original_created)
        self.assertGreater(re_read.updated_at, original_created)

    def test_update_memory_without_id(self):
        entry = MemoryEntry(category="fact", key="location", value="Old Town")
        with self.assertRaises(ValueError):
            self.store.update_memory(entry)

    def test_update_nonexistent_memory(self):
        entry = MemoryEntry(category="fact", key="location", value="Old Town", id=888)
        self.assertFalse(self.store.update_memory(entry))

    def test_delete_memory(self):
        entry = MemoryEntry(category="fact", key="temp", value="val")
        mem_id = self.store.save_memory(entry)
        self.assertTrue(self.store.delete_memory(mem_id))
        self.assertIsNone(self.store.get_memory(mem_id))
        self.assertFalse(self.store.delete_memory(mem_id))

    def test_list_and_category_filter(self):
        self.store.save_memory(MemoryEntry(category="profile", key="name", value="A"))
        self.store.save_memory(MemoryEntry(category="profile", key="role", value="Dev"))
        self.store.save_memory(MemoryEntry(category="preference", key="food", value="Pizza"))
        self.store.save_memory(MemoryEntry(category="fact", key="pi", value="3.14"))

        all_entries = self.store.list_memories()
        self.assertEqual(len(all_entries), 4)

        profile_entries = self.store.list_memories(category="profile")
        self.assertEqual(len(profile_entries), 2)
        for e in profile_entries:
            self.assertEqual(e.category, "profile")

        pref_entries = self.store.list_memories(category="preference")
        self.assertEqual(len(pref_entries), 1)
        self.assertEqual(pref_entries[0].key, "food")

        empty_entries = self.store.list_memories(category="nonexistent")
        self.assertEqual(len(empty_entries), 0)

    def test_clear_memories_all(self):
        self.store.save_memory(MemoryEntry(category="c1", key="k1", value="v1"))
        self.store.save_memory(MemoryEntry(category="c2", key="k2", value="v2"))
        cleared_count = self.store.clear_memories()
        self.assertEqual(cleared_count, 2)
        self.assertEqual(len(self.store.list_memories()), 0)

    def test_clear_memories_scoped_by_category(self):
        self.store.save_memory(MemoryEntry(category="keep", key="k1", value="v1"))
        self.store.save_memory(MemoryEntry(category="drop", key="k2", value="v2"))
        self.store.save_memory(MemoryEntry(category="drop", key="k3", value="v3"))

        cleared_count = self.store.clear_memories(category="drop")
        self.assertEqual(cleared_count, 2)

        remaining = self.store.list_memories()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].category, "keep")


class TestMockMemoryStoreConversation(unittest.TestCase):
    """Test MockMemoryStore conversation turn operations."""

    def setUp(self):
        self.store = MockMemoryStore()

    def test_save_and_retrieve_turns(self):
        turn1 = ConversationTurn(user_message="Turn 1 User", assistant_message="Turn 1 Assistant")
        turn2 = ConversationTurn(user_message="Turn 2 User", assistant_message="Turn 2 Assistant")

        id1 = self.store.save_conversation_turn(turn1)
        id2 = self.store.save_conversation_turn(turn2)

        self.assertGreater(id2, id1)

        recent = self.store.get_recent_conversation(limit=10)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0].user_message, "Turn 1 User")
        self.assertEqual(recent[1].user_message, "Turn 2 User")

    def test_chronological_ordering_and_bounded_limit(self):
        for i in range(1, 11):
            turn = ConversationTurn(
                user_message=f"User msg {i}",
                assistant_message=f"Assistant reply {i}",
                timestamp=1000.0 + i,
            )
            self.store.save_conversation_turn(turn)

        # Retrieve newest 3 turns
        recent_3 = self.store.get_recent_conversation(limit=3)
        self.assertEqual(len(recent_3), 3)

        # Verify chronological order (oldest of the slice first: 8 -> 9 -> 10)
        self.assertEqual(recent_3[0].user_message, "User msg 8")
        self.assertEqual(recent_3[1].user_message, "User msg 9")
        self.assertEqual(recent_3[2].user_message, "User msg 10")
        self.assertTrue(recent_3[0].timestamp < recent_3[1].timestamp < recent_3[2].timestamp)

    def test_zero_and_negative_limit(self):
        self.store.save_conversation_turn(ConversationTurn(user_message="A", assistant_message="B"))
        self.assertEqual(self.store.get_recent_conversation(limit=0), [])
        self.assertEqual(self.store.get_recent_conversation(limit=-5), [])

    def test_clear_conversation(self):
        for i in range(5):
            self.store.save_conversation_turn(
                ConversationTurn(user_message=f"U{i}", assistant_message=f"A{i}")
            )
        cleared = self.store.clear_conversation()
        self.assertEqual(cleared, 5)
        self.assertEqual(self.store.get_recent_conversation(limit=10), [])


class TestMockMemoryStoreIsolation(unittest.TestCase):
    """Verify clean isolation between memory domains and safe immutability."""

    def setUp(self):
        self.store = MockMemoryStore()

    def test_clearing_memories_preserves_conversation(self):
        self.store.save_memory(MemoryEntry(category="profile", key="name", value="Aditya"))
        self.store.save_conversation_turn(ConversationTurn(user_message="Hi", assistant_message="Hello"))

        self.store.clear_memories()
        self.assertEqual(len(self.store.list_memories()), 0)
        self.assertEqual(len(self.store.get_recent_conversation(10)), 1)

    def test_clearing_conversation_preserves_memories(self):
        self.store.save_memory(MemoryEntry(category="profile", key="name", value="Aditya"))
        self.store.save_conversation_turn(ConversationTurn(user_message="Hi", assistant_message="Hello"))

        self.store.clear_conversation()
        self.assertEqual(len(self.store.get_recent_conversation(10)), 0)
        self.assertEqual(len(self.store.list_memories()), 1)

    def test_mutation_defense_deepcopy(self):
        entry = MemoryEntry(category="profile", key="name", value="Original", metadata={"nested": "val"})
        mem_id = self.store.save_memory(entry)

        # Mutate local entry object after save
        entry.value = "Mutated Local"
        entry.metadata["nested"] = "corrupted"

        stored = self.store.get_memory(mem_id)
        self.assertEqual(stored.value, "Original")
        self.assertEqual(stored.metadata["nested"], "val")

        # Mutate retrieved object
        stored.value = "Mutated Retrieved"
        stored_again = self.store.get_memory(mem_id)
        self.assertEqual(stored_again.value, "Original")


class TestMockMemoryStoreConcurrency(unittest.TestCase):
    """Test thread-safety of MockMemoryStore under high concurrent load."""

    def test_concurrent_memory_and_conversation_operations(self):
        store = MockMemoryStore()
        num_threads = 8
        ops_per_thread = 50

        def worker(thread_idx: int):
            for i in range(ops_per_thread):
                # Save turn
                turn = ConversationTurn(
                    user_message=f"Thread {thread_idx} turn {i}",
                    assistant_message=f"Reply to {thread_idx} {i}",
                )
                store.save_conversation_turn(turn)

                # Save memory
                entry = MemoryEntry(
                    category=f"cat_{thread_idx % 3}",
                    key=f"key_{thread_idx}_{i}",
                    value=f"val_{i}",
                )
                m_id = store.save_memory(entry)

                # Read recent
                _ = store.get_recent_conversation(limit=5)

                # Update memory
                m = store.get_memory(m_id)
                if m:
                    m.value = f"val_{i}_updated"
                    store.update_memory(m)

        with ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = [executor.submit(worker, t) for t in range(num_threads)]
            for future in as_completed(futures):
                future.result()  # Will raise if worker threw an exception

        # Verify final state
        total_turns = num_threads * ops_per_thread
        all_turns = store.get_recent_conversation(limit=total_turns + 10)
        self.assertEqual(len(all_turns), total_turns)

        all_memories = store.list_memories()
        self.assertEqual(len(all_memories), total_turns)

        # Verify all memory updates completed cleanly
        for m in all_memories:
            self.assertTrue(m.value.endswith("_updated"))


class TestInterfaceConformance(unittest.TestCase):
    """Verify MockMemoryStore adheres to BaseMemoryStore contract."""

    def test_base_class_conformance(self):
        self.assertTrue(issubclass(MockMemoryStore, BaseMemoryStore))
        store = MockMemoryStore()
        self.assertIsInstance(store, BaseMemoryStore)


if __name__ == "__main__":
    unittest.main()
