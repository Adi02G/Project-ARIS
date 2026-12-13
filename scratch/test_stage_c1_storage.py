"""Stage C1: Storage & Memory Interface Upgrade Regression Tests."""

import os
import sqlite3
import sys
import tempfile
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from memory.memory_interface import (
    ConversationTurn,
    DEFAULT_CLIENT_ID,
    DEFAULT_SESSION_ID,
    SensorEvent,
)
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.privacy_guard import PrivacyViolationError
from memory.sqlite_memory import SQLiteMemoryStore


class TestStageC1Storage(unittest.TestCase):
    """Verify SQLite schema v2 migration, session isolation, sensor events, and MockMemoryStore parity."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_stage_c1_")
        self.db_path = os.path.join(self.tmp_dir.name, "stage_c1_test.db")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _create_populated_v1_db(self, db_path: str):
        conn = sqlite3.connect(db_path)
        try:
            with conn:
                conn.execute(
                    "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);"
                )
                conn.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (1, ?);",
                    (time.time(),),
                )
                conn.execute(
                    """
                    CREATE TABLE memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL COLLATE NOCASE,
                        key TEXT NOT NULL,
                        value TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}'
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE conversations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_message TEXT NOT NULL,
                        assistant_message TEXT NOT NULL,
                        timestamp REAL NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}'
                    );
                    """
                )
                now = time.time()
                conn.execute(
                    "INSERT INTO memories (category, key, value, confidence, created_at, updated_at, metadata) VALUES (?, ?, ?, ?, ?, ?, ?);",
                    ("profile", "name", "Aditya", 1.0, now, now, "{}"),
                )
                conn.execute(
                    "INSERT INTO conversations (user_message, assistant_message, timestamp, metadata) VALUES (?, ?, ?, ?);",
                    ("Legacy turn 1", "Legacy reply 1", now, "{}"),
                )
                conn.execute(
                    "INSERT INTO conversations (user_message, assistant_message, timestamp, metadata) VALUES (?, ?, ?, ?);",
                    ("Legacy turn 2", "Legacy reply 2", now + 1, "{}"),
                )
        finally:
            conn.close()

    def test_a_v1_to_v2_migration_preserves_rows_and_is_idempotent(self):
        self._create_populated_v1_db(self.db_path)

        store = SQLiteMemoryStore(db_path=self.db_path)
        try:
            mems = store.list_memories()
            self.assertEqual(len(mems), 1)
            self.assertEqual(mems[0].key, "name")
            self.assertEqual(mems[0].value, "Aditya")

            turns = store.get_recent_conversation(limit=10)
            self.assertEqual(len(turns), 2)
            self.assertEqual([t.user_message for t in turns], ["Legacy turn 1", "Legacy turn 2"])
            for t in turns:
                self.assertEqual(t.session_id, DEFAULT_SESSION_ID)
                self.assertEqual(t.client_id, DEFAULT_CLIENT_ID)

            legacy_session = store.get_session(DEFAULT_SESSION_ID)
            self.assertIsNotNone(legacy_session)
            self.assertEqual(legacy_session.client_id, DEFAULT_CLIENT_ID)
        finally:
            store.close()

        # Re-open to verify idempotency and verify schema_version + indexes directly
        store2 = SQLiteMemoryStore(db_path=self.db_path)
        try:
            self.assertEqual(len(store2.get_recent_conversation(limit=10)), 2)
            self.assertEqual(len(store2.list_memories()), 1)
        finally:
            store2.close()

        conn = sqlite3.connect(self.db_path)
        try:
            ver = conn.execute("SELECT MAX(version) FROM schema_version;").fetchone()[0]
            self.assertEqual(ver, 2)
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            self.assertTrue({"schema_version", "memories", "conversations", "sessions", "sensor_events"}.issubset(tables))
            indexes = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index';").fetchall()
            }
            self.assertTrue(
                {"idx_conversations_session_id", "idx_sessions_client_id", "idx_sensor_events_client_ts"}.issubset(indexes)
            )
        finally:
            conn.close()

    def test_b_multi_session_isolation_and_shared_long_term_memories(self):
        for store_factory in (
            lambda: SQLiteMemoryStore(db_path=self.db_path),
            lambda: MockMemoryStore(),
        ):
            mgr = MemoryManager(store_factory())
            try:
                s_desk = mgr.register_session("desktop_main", "desktop_local", "desktop")
                s_esp_a = mgr.register_session("esp32_s3_a", "esp32_s3_1", "esp32_s3")
                s_esp_b = mgr.register_session("esp32_s3_b", "esp32_s3_2", "esp32_s3")
                self.assertEqual(s_desk.client_type, "desktop")
                self.assertEqual(s_esp_a.client_id, "esp32_s3_1")
                self.assertEqual(s_esp_b.session_id, "esp32_s3_b")

                mgr.remember("profile", "name", "Aditya")

                # Interleave turns across 3 sessions
                mgr.record_conversation_turn("Desktop msg 1", "Desktop ans 1", session_id="desktop_main", client_id="desktop_local")
                mgr.record_conversation_turn("ESP-A msg 1", "ESP-A ans 1", session_id="esp32_s3_a", client_id="esp32_s3_1")
                mgr.record_conversation_turn("ESP-B msg 1", "ESP-B ans 1", session_id="esp32_s3_b", client_id="esp32_s3_2")
                mgr.record_conversation_turn("Desktop msg 2", "Desktop ans 2", session_id="desktop_main", client_id="desktop_local")
                mgr.record_conversation_turn("ESP-A msg 2", "ESP-A ans 2", session_id="esp32_s3_a", client_id="esp32_s3_1")

                desk_turns = mgr.get_recent_conversation(limit=10, session_id="desktop_main")
                a_turns = mgr.get_recent_conversation(limit=10, session_id="esp32_s3_a")
                b_turns = mgr.get_recent_conversation(limit=10, session_id="esp32_s3_b")

                self.assertEqual([t.user_message for t in desk_turns], ["Desktop msg 1", "Desktop msg 2"])
                self.assertEqual([t.user_message for t in a_turns], ["ESP-A msg 1", "ESP-A msg 2"])
                self.assertEqual([t.user_message for t in b_turns], ["ESP-B msg 1"])

                ctx_a = mgr.build_context(include_conversation=True, include_memories=True, session_id="esp32_s3_a")
                self.assertIn("ESP-A msg 1", ctx_a)
                self.assertNotIn("Desktop msg 1", ctx_a)
                self.assertNotIn("ESP-B msg 1", ctx_a)
                self.assertIn("[LONG-TERM MEMORY]", ctx_a)
                self.assertIn("Aditya", ctx_a)
            finally:
                mgr.close()
                if os.path.exists(self.db_path):
                    os.remove(self.db_path)

    def test_c_scoped_clear_leaves_other_sessions_and_memories_intact(self):
        mgr = MemoryManager(SQLiteMemoryStore(db_path=self.db_path))
        try:
            mgr.remember("preference", "favorite_color", "emerald")
            mgr.record_conversation_turn("Desktop turn", "Desktop reply", session_id="desktop_main", client_id="desktop_local")
            mgr.record_conversation_turn("ESP-A turn", "ESP-A reply", session_id="esp32_s3_a", client_id="esp32_s3_1")
            mgr.record_conversation_turn("ESP-B turn", "ESP-B reply", session_id="esp32_s3_b", client_id="esp32_s3_2")

            removed = mgr.clear_conversation(session_id="esp32_s3_a")
            self.assertEqual(removed, 1)

            self.assertEqual(len(mgr.get_recent_conversation(session_id="esp32_s3_a")), 0)
            self.assertEqual(len(mgr.get_recent_conversation(session_id="desktop_main")), 1)
            self.assertEqual(len(mgr.get_recent_conversation(session_id="esp32_s3_b")), 1)
            self.assertEqual(len(mgr.list_memories()), 1)
        finally:
            mgr.close()

    def test_d_sensor_events_persisted_and_excluded_from_conversations(self):
        for store_factory in (
            lambda: SQLiteMemoryStore(db_path=self.db_path),
            lambda: MockMemoryStore(),
        ):
            mgr = MemoryManager(store_factory())
            try:
                ev1 = mgr.record_sensor_event(
                    client_id="esp32_wroom_hallway",
                    sensor_type="motion",
                    payload={"detected": True, "zone": "hallway"},
                    timestamp=1000.0,
                )
                ev2 = mgr.record_sensor_event(
                    client_id="esp32_wroom_kitchen",
                    sensor_type="temperature",
                    payload={"celsius": 24.5},
                    timestamp=2000.0,
                )
                self.assertGreater(ev1, 0)
                self.assertGreater(ev2, 0)

                all_events = mgr.get_sensor_events(limit=10)
                self.assertEqual(len(all_events), 2)
                self.assertEqual(all_events[0].sensor_type, "temperature")

                hall_events = mgr.get_sensor_events(client_id="esp32_wroom_hallway", limit=10)
                self.assertEqual(len(hall_events), 1)
                self.assertEqual(hall_events[0].payload["zone"], "hallway")
                self.assertFalse(hall_events[0].acknowledged)

                self.assertTrue(mgr.acknowledge_sensor_event(ev1))
                unack = mgr.get_sensor_events(unacknowledged_only=True)
                self.assertEqual(len(unack), 1)
                self.assertEqual(unack[0].id, ev2)

                # Sensor events must never leak into conversation history or context
                self.assertEqual(mgr.get_recent_conversation(limit=10), [])
                self.assertEqual(mgr.build_context(include_conversation=True, include_memories=True), "")
            finally:
                mgr.close()
                if os.path.exists(self.db_path):
                    os.remove(self.db_path)

    def test_e_privacy_validation_remains_active_across_sessions(self):
        store = SQLiteMemoryStore(db_path=self.db_path)
        mgr = MemoryManager(store)
        try:
            with self.assertRaises(PrivacyViolationError) as ctx:
                mgr.record_conversation_turn(
                    "My password is secretPassword99!",
                    "Okay.",
                    session_id="esp32_s3_a",
                    client_id="esp32_s3_1",
                )
            self.assertNotIn("secretPassword99!", str(ctx.exception))
            self.assertEqual(mgr.get_recent_conversation(session_id="esp32_s3_a"), [])

            # Defense-in-depth filtering on bypassed rows
            store.save_conversation_turn(
                ConversationTurn(
                    user_message="My GitHub token is ghp_1234567890abcdefghijklmnop",
                    assistant_message="Okay.",
                    session_id="esp32_s3_a",
                    client_id="esp32_s3_1",
                )
            )
            ctx_str = mgr.build_context(include_conversation=True, include_memories=False, session_id="esp32_s3_a")
            self.assertEqual(ctx_str, "")
        finally:
            mgr.close()

    def test_f_backward_compatibility_when_session_id_omitted(self):
        mgr = MemoryManager(SQLiteMemoryStore(db_path=self.db_path))
        try:
            mgr.record_conversation_turn("Default turn", "Default reply")
            mgr.record_conversation_turn("Named turn", "Named reply", session_id="desktop_main", client_id="desktop_local")

            default_turns = mgr.get_recent_conversation(limit=10)
            self.assertEqual(len(default_turns), 1)
            self.assertEqual(default_turns[0].user_message, "Default turn")
            self.assertEqual(default_turns[0].session_id, DEFAULT_SESSION_ID)

            self.assertEqual(mgr.clear_conversation(), 1)
            self.assertEqual(len(mgr.get_recent_conversation()), 0)
            self.assertEqual(len(mgr.get_recent_conversation(session_id="desktop_main")), 1)
        finally:
            mgr.close()


if __name__ == "__main__":
    unittest.main()

