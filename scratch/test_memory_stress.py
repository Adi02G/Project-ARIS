"""ARIS Phase 9.9 — Memory Performance, Concurrency & Restart Validation Test Suite.

Comprehensive stress and validation suite:
- Section 3: Concurrent SQLite memory operations (multi-threaded reads, writes, deletes)
- Section 4: Concurrent conversation recording (high-volume turn pairing & order)
- Section 5: Concurrent memory upsert (race resolution on identical logical key)
- Section 6: Privacy under concurrency (mixed valid and sensitive writes)
- Section 7: FactExtractor concurrency & metrics (bounded background worker)
- Section 8: Duplicate protection stress (sequential and concurrent identical turns)
- Section 9: Multi-cycle restart & persistence stress (5 full lifecycle cycles)
- Section 10: Crash & abrupt failure recovery (fault injection resilience)
- Section 11: Shutdown & resource leak test (10 create-run-close cycles, thread tracking)
- Section 12: Comprehensive performance benchmarks (MemoryManager, PrivacyGuard, SQLite)
- Section 13: Long context validation (100+ turns bounded window scaling)
- Section 14: Memory growth validation (500+ operations controlled vocabulary scaling)
- Section 15: SQLite database integrity check (PRAGMA integrity_check, schema & index verification)
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import random
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock

from memory.fact_extractor import FactCandidate, FactExtractor
from memory.memory_interface import ConversationTurn, MemoryEntry
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.privacy_guard import MemoryPrivacyGuard, PrivacyViolationError
from memory.sqlite_memory import SQLiteMemoryStore


class TestConcurrentSQLiteOperations(unittest.TestCase):
    """Section 3: Stress test SQLite concurrent reads, writes, updates, and deletes."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_stress_sqlite_")
        self.db_path = os.path.join(self.temp_dir, "stress.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store)

    def tearDown(self):
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_concurrent_mixed_operations(self):
        """Execute 1,000+ mixed operations across 8 concurrent worker threads."""
        num_workers = 8
        ops_per_worker = 150  # 8 * 150 = 1,200 operations
        errors = []
        created_ids = []
        ids_lock = threading.Lock()

        def worker_task(worker_id: int):
            for i in range(ops_per_worker):
                op_type = i % 5
                try:
                    if op_type == 0:  # Create memory
                        mid = self.manager.remember(
                            category="profile",
                            key=f"worker_key_{worker_id}_{i}",
                            value=f"val_{worker_id}_{i}",
                        )
                        with ids_lock:
                            created_ids.append(mid)

                    elif op_type == 1:  # Read memory
                        with ids_lock:
                            target_id = random.choice(created_ids) if created_ids else None
                        if target_id:
                            self.manager.get_memory(target_id)
                        else:
                            self.manager.list_memories()

                    elif op_type == 2:  # Upsert memory
                        self.manager.upsert_memory(
                            category="preference",
                            key=f"pref_{worker_id}",
                            value=f"color_{i}",
                        )

                    elif op_type == 3:  # Conversation write
                        self.manager.record_conversation_turn(
                            user_message=f"Worker {worker_id} msg {i}",
                            assistant_message=f"Worker {worker_id} resp {i}",
                        )

                    elif op_type == 4:  # Conversation read
                        self.manager.get_recent_conversation(limit=5)

                except Exception as e:
                    errors.append(f"Worker {worker_id} op {i} ({op_type}) failed: {e}")

        threads = [threading.Thread(target=worker_task, args=(w,)) for w in range(num_workers)]
        start_time = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        duration = time.perf_counter() - start_time

        self.assertEqual(len(errors), 0, f"Concurrent workers encountered errors: {errors[:5]}")
        print(f"\n[STRESS 3] 1,200 concurrent SQLite operations across 8 threads: {duration:.2f}s ({1200/duration:.0f} ops/sec)")

        # Verify database invariants
        memories = self.manager.list_memories()
        turns = self.manager.get_recent_conversation(limit=1000)
        self.assertGreater(len(memories), 0)
        self.assertGreater(len(turns), 0)

        # Verify no duplicate IDs
        mem_ids = [m.id for m in memories]
        self.assertEqual(len(mem_ids), len(set(mem_ids)), "Memory IDs must be strictly unique")


class TestConcurrentConversationRecording(unittest.TestCase):
    """Section 4: Stress concurrent conversation recording and verify turn pairing."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_conv_stress_")
        self.db_path = os.path.join(self.temp_dir, "conv_stress.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store)

    def tearDown(self):
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_concurrent_turn_recording(self):
        num_workers = 8
        turns_per_worker = 25  # 200 total turns
        errors = []

        def worker_task(worker_id: int):
            for i in range(turns_per_worker):
                try:
                    self.manager.record_conversation_turn(
                        user_message=f"USR_W{worker_id}_T{i}",
                        assistant_message=f"AST_W{worker_id}_T{i}",
                    )
                except Exception as e:
                    errors.append(f"Worker {worker_id} turn {i} error: {e}")

        threads = [threading.Thread(target=worker_task, args=(w,)) for w in range(num_workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        all_turns = self.manager.get_recent_conversation(limit=500)
        self.assertEqual(len(all_turns), 200, f"Expected exactly 200 recorded turns, found {len(all_turns)}")

        # Verify turn pairing and validity
        for turn in all_turns:
            self.assertTrue(turn.user_message.startswith("USR_W"))
            self.assertTrue(turn.assistant_message.startswith("AST_W"))
            self.assertGreater(turn.timestamp, 0.0)


class TestConcurrentMemoryUpsert(unittest.TestCase):
    """Section 5: Stress concurrent upsert on the exact same category/key."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_upsert_stress_")
        self.db_path = os.path.join(self.temp_dir, "upsert_stress.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store)

    def tearDown(self):
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_concurrent_upsert_same_key_no_duplicates(self):
        num_workers = 8
        iterations = 25  # 200 total upserts on the exact same key
        errors = []

        def worker_task(worker_id: int):
            for i in range(iterations):
                try:
                    self.manager.upsert_memory(
                        category="preference",
                        key="favorite_color",
                        value=f"color_w{worker_id}_i{i}",
                    )
                except Exception as e:
                    errors.append(f"Worker {worker_id} upsert error: {e}")

        threads = [threading.Thread(target=worker_task, args=(w,)) for w in range(num_workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)

        # Verify exactly ONE logical memory exists for preference / favorite_color
        memories = self.manager.list_memories(category="preference")
        self.assertEqual(len(memories), 1, "Concurrent upsert must never create duplicate rows for the same key")
        entry = memories[0]
        self.assertEqual(entry.key, "favorite_color")
        self.assertTrue(entry.value.startswith("color_w"))
        self.assertGreaterEqual(entry.updated_at, entry.created_at)


class TestPrivacyUnderConcurrency(unittest.TestCase):
    """Section 6: Concurrent mix of safe and sensitive memory write requests."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_priv_stress_")
        self.db_path = os.path.join(self.temp_dir, "priv_stress.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store)

    def tearDown(self):
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_concurrent_privacy_enforcement(self):
        num_workers = 8
        ops_per_worker = 20  # 160 total operations
        sensitive_rejections = 0
        safe_acceptances = 0
        counter_lock = threading.Lock()
        unexpected_errors = []

        def worker_task(worker_id: int):
            nonlocal sensitive_rejections, safe_acceptances
            for i in range(ops_per_worker):
                is_sensitive = (i % 2 == 1)
                try:
                    if is_sensitive:
                        # Attempt sensitive secret
                        secret_types = [
                            ("profile", "password", f"pass_{worker_id}_{i}"),
                            ("profile", "api_key", f"sk-live-1234567890abcdef{i}"),
                            ("profile", "credit_card", "4111 1111 1111 1111"),
                            ("profile", "ssn", "123-45-6789"),
                        ]
                        cat, k, v = secret_types[i % len(secret_types)]
                        self.manager.upsert_memory(category=cat, key=k, value=v)
                        with counter_lock:
                            unexpected_errors.append(f"Sensitive candidate was unexpectedly allowed: {k}")
                    else:
                        # Attempt safe memory
                        self.manager.upsert_memory(
                            category="profile",
                            key=f"safe_worker_{worker_id}_{i}",
                            value=f"safe_value_{i}",
                        )
                        with counter_lock:
                            safe_acceptances += 1
                except PrivacyViolationError:
                    with counter_lock:
                        sensitive_rejections += 1
                except Exception as e:
                    with counter_lock:
                        unexpected_errors.append(f"Worker {worker_id} unexpected error: {e}")

        threads = [threading.Thread(target=worker_task, args=(w,)) for w in range(num_workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(unexpected_errors), 0, f"Unexpected errors: {unexpected_errors}")
        self.assertEqual(sensitive_rejections, 80, f"Expected 80 rejected secrets, got {sensitive_rejections}")
        self.assertEqual(safe_acceptances, 80, f"Expected 80 accepted safe memories, got {safe_acceptances}")

        # Invariant check: verify zero sensitive records in SQLite
        all_mems = self.manager.list_memories()
        for m in all_mems:
            self.assertFalse(any(bad in m.key.lower() for bad in ("password", "api_key", "credit_card", "ssn")))


class TestFactExtractorConcurrencyAndMetrics(unittest.TestCase):
    """Section 7: FactExtractor background worker concurrency and execution metrics."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_fe_stress_")
        self.db_path = os.path.join(self.temp_dir, "fe_stress.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_fact_extractor_concurrent_submissions(self):
        num_turns = 40
        futures = []

        # Synthetic utterance set containing declaratives, questions, and speculations
        utterances = [
            ("My name is Aditya.", True),
            ("I live in Bangalore.", True),
            ("What is the weather?", False),  # question
            ("Maybe I will move to Tokyo.", False),  # speculation
            ("My favorite food is pizza.", True),
            ("I'm studying tonight.", False),  # ephemeral
            ("My favorite music is jazz.", True),
            ("My friend Rahul likes rock.", False),  # third party
        ]

        start_time = time.perf_counter()
        for i in range(num_turns):
            user_text, expected_fact = utterances[i % len(utterances)]
            # Append unique counter to avoid duplicate suppression
            unique_text = f"{user_text[:-1]} turn {i}." if expected_fact and "turn" in user_text else user_text
            f = self.extractor.process_turn_async(user_message=unique_text, assistant_message="Understood.")
            if f:
                futures.append(f)

        # Wait for all background tasks to complete
        completed_results = [fut.result(timeout=5.0) for fut in futures]
        total_time = time.perf_counter() - start_time

        self.assertEqual(len(completed_results), num_turns)
        print(f"\n[STRESS 7] FactExtractor processed {num_turns} async turns in {total_time:.2f}s")

        # Verify only valid facts were saved
        memories = self.manager.list_memories()
        self.assertGreater(len(memories), 0)
        for m in memories:
            self.assertIn(m.key, ("name", "city", "favorite_food", "favorite_music", "favorite_genre"))


class TestDuplicateProtectionStress(unittest.TestCase):
    """Section 8: Duplicate protection under repeated sequential and concurrent turns."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_identical_turn_duplicate_suppression(self):
        # 1. Sequential duplicate stress
        identical_turn = "My name is Aditya."
        first_res = self.extractor.process_turn(identical_turn, "Hello.")
        self.assertEqual(len(first_res), 1)

        for _ in range(30):
            dup_res = self.extractor.process_turn(identical_turn, "Hello again.")
            self.assertEqual(dup_res, [], "Duplicate turn must be suppressed by signature cache")

        self.assertEqual(len(self.manager.list_memories()), 1)

        # 2. Concurrent duplicate stress (reset cache first)
        self.extractor._processed_turns.clear()
        results = []

        def submit_identical():
            res = self.extractor.process_turn(identical_turn, "Hello thread.")
            results.append(res)

        threads = [threading.Thread(target=submit_identical) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Database must still have exactly 1 record
        self.assertEqual(len(self.manager.list_memories()), 1)


class TestRestartAndPersistenceStress(unittest.TestCase):
    """Section 9: Multi-cycle application restart and persistence validation."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_restart_stress_")
        self.db_path = os.path.join(self.temp_dir, "restart.db")

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_five_cycle_persistence_and_mutations(self):
        # Cycle 1: Initialize, store baseline memories and turns
        store1 = SQLiteMemoryStore(db_path=self.db_path)
        mgr1 = MemoryManager(store=store1)
        mgr1.upsert_memory("profile", "name", "Aditya")
        mgr1.upsert_memory("preference", "favorite_color", "blue")
        mgr1.record_conversation_turn("Turn 1 user", "Turn 1 assist")
        mgr1.close()

        # Cycle 2: Reopen, verify baseline, update color, add city
        store2 = SQLiteMemoryStore(db_path=self.db_path)
        mgr2 = MemoryManager(store=store2)
        self.assertEqual(len(mgr2.list_memories()), 2)
        self.assertEqual(len(mgr2.get_recent_conversation()), 1)
        mgr2.upsert_memory("preference", "favorite_color", "green")
        mgr2.upsert_memory("profile", "city", "Bangalore")
        mgr2.record_conversation_turn("Turn 2 user", "Turn 2 assist")
        mgr2.close()

        # Cycle 3: Reopen, verify updated color and city, delete city
        store3 = SQLiteMemoryStore(db_path=self.db_path)
        mgr3 = MemoryManager(store=store3)
        self.assertEqual(mgr3.get_memory_by_key("preference", "favorite_color").value, "green")
        city_entry = mgr3.get_memory_by_key("profile", "city")
        self.assertIsNotNone(city_entry)
        mgr3.forget(city_entry.id)
        mgr3.close()

        # Cycle 4: Reopen, verify deleted city stays deleted, clear conversation
        store4 = SQLiteMemoryStore(db_path=self.db_path)
        mgr4 = MemoryManager(store=store4)
        self.assertIsNone(mgr4.get_memory_by_key("profile", "city"), "Deleted memory must remain deleted")
        self.assertEqual(len(mgr4.get_recent_conversation()), 2)
        mgr4.clear_conversation()
        mgr4.close()

        # Cycle 5: Reopen, verify memories persist, conversation empty, add new fact
        store5 = SQLiteMemoryStore(db_path=self.db_path)
        mgr5 = MemoryManager(store=store5)
        self.assertEqual(len(mgr5.list_memories()), 2)
        self.assertEqual(len(mgr5.get_recent_conversation()), 0)
        mgr5.upsert_memory("fact", "pet", "dog")
        self.assertEqual(len(mgr5.list_memories()), 3)
        mgr5.close()


class TestCrashAndFailureRecovery(unittest.TestCase):
    """Section 10: Fault injection and recovery resilience."""

    def test_fault_injection_and_recovery(self):
        mock_store = MockMemoryStore()
        manager = MemoryManager(mock_store)
        extractor = FactExtractor(memory_manager=manager)

        # 1. Extractor internal failure injection
        with unittest.mock.patch.object(extractor, "extract_and_validate", side_effect=RuntimeError("Simulated LLM crash")):
            res = extractor.process_turn("My name is Aditya.", "Hi.")
            self.assertEqual(res, [], "Extractor must handle internal failure safely")

        # 2. Next normal operation succeeds without restart
        res2 = extractor.process_turn("My name is Aditya.", "Hi.")
        self.assertEqual(len(res2), 1)
        self.assertEqual(len(manager.list_memories()), 1)

        # 3. Store exception simulation
        with unittest.mock.patch.object(mock_store, "save_memory", side_effect=sqlite3.OperationalError("disk I/O error")):
            with self.assertRaises(sqlite3.OperationalError):
                manager.remember("profile", "city", "Bangalore")

        # 4. Next normal memory write succeeds
        manager.upsert_memory("profile", "city", "Bangalore")
        self.assertEqual(len(manager.list_memories()), 2)

        extractor.close()


class TestShutdownAndResourceStability(unittest.TestCase):
    """Section 11: Multi-cycle shutdown and thread leak check."""

    def test_ten_cycle_shutdown_no_thread_leak(self):
        initial_thread_count = threading.active_count()

        for cycle in range(10):
            temp_dir = tempfile.mkdtemp(prefix="aris_leak_test_")
            db_path = os.path.join(temp_dir, "leak.db")
            store = SQLiteMemoryStore(db_path=db_path)
            mgr = MemoryManager(store=store)
            extractor = FactExtractor(memory_manager=mgr)

            # Perform actions
            extractor.process_turn("My name is Aditya.", "Hello Aditya.")
            mgr.record_conversation_turn("User", "Assistant")

            # Clean shutdown
            extractor.close(wait=True)
            mgr.close()
            shutil.rmtree(temp_dir, ignore_errors=True)

        final_thread_count = threading.active_count()
        # Verify thread count did not accumulate across 10 cycles
        self.assertLessEqual(
            final_thread_count,
            initial_thread_count + 1,
            f"Thread leak detected! Initial: {initial_thread_count}, Final: {final_thread_count}",
        )


class TestLongContextAndMemoryGrowth(unittest.TestCase):
    """Sections 13 & 14: Long conversation context scaling and 500+ memory growth."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_growth_")
        self.db_path = os.path.join(self.temp_dir, "growth.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store, default_context_turns=10)

    def tearDown(self):
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_long_conversation_bounded_context(self):
        """Record 100 conversation turns and verify context builder remains bounded."""
        latencies = {}

        for turn_idx in range(1, 101):
            self.manager.record_conversation_turn(
                user_message=f"Turn {turn_idx} question",
                assistant_message=f"Turn {turn_idx} response",
            )
            if turn_idx in (10, 50, 100):
                start = time.perf_counter()
                ctx = self.manager.build_context(include_conversation=True, include_memories=False)
                latencies[turn_idx] = (time.perf_counter() - start) * 1000

        # Context text must only contain configured default_context_turns (10 turns)
        lines = ctx.splitlines()
        user_lines = [l for l in lines if l.startswith("User:")]
        self.assertEqual(len(user_lines), 10, "Context builder must remain strictly bounded to configured turns")

        # Verify latencies remain sub-millisecond regardless of history size
        for turns, lat in latencies.items():
            print(f"[CONTEXT SCALING] Context building latency at {turns} stored turns: {lat:.3f} ms")
            self.assertLess(lat, 5.0)

    def test_memory_growth_scaling(self):
        """Execute 500+ long-term memory operations and verify retrieval remains bounded."""
        start = time.perf_counter()
        for i in range(250):
            self.manager.remember("profile", f"field_{i}", f"val_{i}")
            self.manager.remember("preference", f"pref_{i}", f"pref_val_{i}")

        total_mems = self.manager.list_memories()
        self.assertEqual(len(total_mems), 500)

        # Measure category filtering
        start_cat = time.perf_counter()
        profiles = self.manager.list_memories(category="profile")
        cat_ms = (time.perf_counter() - start_cat) * 1000

        self.assertEqual(len(profiles), 250)
        print(f"[GROWTH 14] Filtered 250 profile memories from 500 records: {cat_ms:.3f} ms")
        self.assertLess(cat_ms, 15.0)


class TestDatabaseIntegrity(unittest.TestCase):
    """Section 15: Standard SQLite database integrity and schema validation."""

    def test_sqlite_pragmas_and_schema_integrity(self):
        temp_dir = tempfile.mkdtemp(prefix="aris_integrity_")
        db_path = os.path.join(temp_dir, "integrity.db")
        store = SQLiteMemoryStore(db_path=db_path)
        mgr = MemoryManager(store=store)

        # Write data
        mgr.upsert_memory("profile", "name", "Aditya")
        mgr.record_conversation_turn("Hello", "Hi")

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # 1. PRAGMA integrity_check
        cursor.execute("PRAGMA integrity_check;")
        res = cursor.fetchall()
        self.assertEqual(res, [("ok",)], f"Integrity check failed: {res}")

        # 2. PRAGMA foreign_key_check
        cursor.execute("PRAGMA foreign_key_check;")
        fk_res = cursor.fetchall()
        self.assertEqual(len(fk_res), 0, f"Foreign key errors: {fk_res}")

        # 3. Verify tables
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {row[0] for row in cursor.fetchall()}
        self.assertIn("memories", tables)
        self.assertIn("conversations", tables)
        self.assertIn("schema_version", tables)

        # 4. Verify indexes
        cursor.execute("SELECT name FROM sqlite_master WHERE type='index';")
        indexes = {row[0] for row in cursor.fetchall()}
        self.assertIn("idx_memories_category", indexes)
        self.assertIn("idx_memories_key", indexes)
        self.assertIn("idx_conversations_timestamp", indexes)

        conn.close()
        mgr.close()
        shutil.rmtree(temp_dir, ignore_errors=True)


class TestPerformanceBenchmarks(unittest.TestCase):
    """Section 12: Comprehensive performance benchmarking across Memory subsystems."""

    def test_complete_subsystem_benchmarks(self):
        temp_dir = tempfile.mkdtemp(prefix="aris_bench_")
        db_path = os.path.join(temp_dir, "bench.db")
        store = SQLiteMemoryStore(db_path=db_path)
        mgr = MemoryManager(store=store)
        guard = MemoryPrivacyGuard()
        extractor = FactExtractor(memory_manager=mgr)

        print("\n" + "=" * 70)
        print("ARIS Phase 9.9 — Subsystem Performance Benchmark")
        print("=" * 70)

        # A. MemoryManager Benchmarks
        N = 200
        # 1. remember
        t0 = time.perf_counter()
        ids = [mgr.remember("profile", f"field_{i}", f"val_{i}") for i in range(N)]
        dur_remember = (time.perf_counter() - t0) * 1000 / N

        # 2. get_memory
        t0 = time.perf_counter()
        for mid in ids:
            mgr.get_memory(mid)
        dur_get = (time.perf_counter() - t0) * 1000 / N

        # 3. update_memory
        entries = [mgr.get_memory(mid) for mid in ids]
        for e in entries:
            e.value = "updated_val"
        t0 = time.perf_counter()
        for e in entries:
            mgr.update_memory(e)
        dur_update = (time.perf_counter() - t0) * 1000 / N

        # 4. list_memories
        t0 = time.perf_counter()
        for _ in range(N):
            mgr.list_memories()
        dur_list = (time.perf_counter() - t0) * 1000 / N

        # 5. record & recent conversation
        for i in range(50):
            mgr.record_conversation_turn(f"User {i}", f"Assistant {i}")
        t0 = time.perf_counter()
        for _ in range(N):
            mgr.get_recent_conversation()
        dur_recent = (time.perf_counter() - t0) * 1000 / N

        # 6. build_context
        t0 = time.perf_counter()
        for _ in range(N):
            mgr.build_context(include_conversation=True, include_memories=True)
        dur_context = (time.perf_counter() - t0) * 1000 / N

        print(f"  [MemoryManager] remember:            {dur_remember:.3f} ms / op")
        print(f"  [MemoryManager] get_memory:          {dur_get:.3f} ms / op")
        print(f"  [MemoryManager] update_memory:       {dur_update:.3f} ms / op")
        print(f"  [MemoryManager] list_memories:       {dur_list:.3f} ms / op")
        print(f"  [MemoryManager] recent_conversation: {dur_recent:.3f} ms / op")
        print(f"  [MemoryManager] build_context:       {dur_context:.3f} ms / op")

        # B. PrivacyGuard Benchmarks
        M = 500
        # Allowed candidate
        t0 = time.perf_counter()
        for _ in range(M):
            guard.validate("preference", "favorite_color", "blue")
        dur_guard_allow = (time.perf_counter() - t0) * 1_000_000 / M

        # Rejected candidate
        t0 = time.perf_counter()
        for _ in range(M):
            guard.validate("profile", "password", "supersecret123")
        dur_guard_reject = (time.perf_counter() - t0) * 1_000_000 / M

        print(f"  [PrivacyGuard]  validate (allowed):  {dur_guard_allow:.2f} µs / op")
        print(f"  [PrivacyGuard]  validate (rejected): {dur_guard_reject:.2f} µs / op")

        # C. FactExtractor Benchmarks
        # Deterministic extraction
        t0 = time.perf_counter()
        for _ in range(M):
            extractor.extract_candidates_deterministic("My name is Aditya.")
        dur_ext_det = (time.perf_counter() - t0) * 1_000_000 / M

        # Background processing
        K = 20
        t0 = time.perf_counter()
        futures = [
            extractor.process_turn_async(f"My name is User_{i}.", "Hello.")
            for i in range(K)
        ]
        for f in futures:
            if f:
                f.result(timeout=5.0)
        dur_ext_async = (time.perf_counter() - t0) * 1000 / K

        print(f"  [FactExtractor] extract (det):       {dur_ext_det:.2f} µs / op")
        print(f"  [FactExtractor] process_turn_async:  {dur_ext_async:.3f} ms / op")

        # D. SQLite Concurrency Benchmarks
        C_OPS = 100
        NUM_WORKERS = 4
        # Concurrent writes
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=NUM_WORKERS) as pool:
            futs = [
                pool.submit(store.save_memory, MemoryEntry("profile", f"cw_{w}_{i}", f"val_{i}"))
                for w in range(NUM_WORKERS) for i in range(C_OPS)
            ]
            for f in futs:
                f.result()
        dur_cw = (time.perf_counter() - t0)
        tput_cw = (NUM_WORKERS * C_OPS) / dur_cw

        # Concurrent reads
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=NUM_WORKERS) as pool:
            futs = [
                pool.submit(store.list_memories)
                for _ in range(NUM_WORKERS * C_OPS)
            ]
            for f in futs:
                f.result()
        dur_cr = (time.perf_counter() - t0)
        tput_cr = (NUM_WORKERS * C_OPS) / dur_cr

        print(f"  [SQLite Store]  concurrent writes:   {tput_cw:.0f} ops/sec ({dur_cw:.2f}s for {NUM_WORKERS*C_OPS} writes)")
        print(f"  [SQLite Store]  concurrent reads:    {tput_cr:.0f} ops/sec ({dur_cr:.2f}s for {NUM_WORKERS*C_OPS} reads)")
        print("=" * 70)

        extractor.close()
        mgr.close()
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
