"""Stage C2: Orchestrator & Desktop Session Integration Regression Tests."""

import ast
import os
import sys
import tempfile
import threading
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import SilentSoundManager, StateManager
from memory.memory_interface import DEFAULT_CLIENT_ID, DEFAULT_SESSION_ID
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore


class _SessionCapturingLLM:
    text_model = "gemma3:1b"
    vision_model = "moondream"

    def __init__(self, delay_sec: float = 0.0):
        self.delay_sec = delay_sec
        self._lock = threading.Lock()
        self.prompts = []

    def chat(self, messages, model=None, options=None):
        with self._lock:
            self.prompts.append(messages)
        return "Okay."

    def chat_stream(self, messages, model=None, options=None):
        with self._lock:
            self.prompts.append(messages)
        user_msg = messages[-1]["content"] if messages else ""
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        yield {"message": {"content": f"Reply to: {user_msg}"}}


class TestStageC2SessionIntegration(unittest.TestCase):
    """Verify Orchestrator per-call session isolation, concurrency safety, and desktop wiring."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_stage_c2_")
        self.db_path = os.path.join(self.tmp_dir.name, "stage_c2_test.db")
        self.spoken = []

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _build_orch(self, use_sqlite: bool = True, chat_memory: bool = True, delay_sec: float = 0.0):
        store = SQLiteMemoryStore(db_path=self.db_path) if use_sqlite else MockMemoryStore()
        mgr = MemoryManager(store)
        llm = _SessionCapturingLLM(delay_sec=delay_sec)
        orch = Orchestrator(
            state_manager=StateManager(SilentSoundManager()),
            llm_manager=llm,
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(),
            memory_manager=mgr,
            tts_enqueue_callback=lambda t: self.spoken.append(t),
            chat_memory=chat_memory,
        )
        return orch, mgr, store, llm

    def test_sessions_cannot_retrieve_each_others_history_or_prompt_context(self):
        orch, mgr, _, llm = self._build_orch(use_sqlite=True)
        try:
            orch.handle_request(
                "Desktop secret project alpha",
                session_id="desktop_main",
                client_id="desktop_local",
                client_type="desktop",
            )
            orch.handle_request(
                "ESP-A living room lights",
                session_id="esp32_s3_a",
                client_id="esp32_s3_1",
                client_type="esp32_s3",
            )
            orch.handle_request(
                "ESP-B bedroom alarm",
                session_id="esp32_s3_b",
                client_id="esp32_s3_2",
                client_type="esp32_s3",
            )

            # Next turn on esp32_s3_a must only see esp32_s3_a history in its LLM prompt
            llm.prompts.clear()
            orch.handle_request(
                "What did I just ask?",
                session_id="esp32_s3_a",
                client_id="esp32_s3_1",
                client_type="esp32_s3",
            )
            prompt_a = llm.prompts[-1][0]["content"]
            self.assertIn("ESP-A living room lights", prompt_a)
            self.assertNotIn("Desktop secret project alpha", prompt_a)
            self.assertNotIn("ESP-B bedroom alarm", prompt_a)

            # Storage-level verification
            self.assertEqual(
                [t.user_message for t in mgr.get_recent_conversation(limit=10, session_id="desktop_main")],
                ["Desktop secret project alpha"],
            )
            self.assertEqual(
                [t.user_message for t in mgr.get_recent_conversation(limit=10, session_id="esp32_s3_b")],
                ["ESP-B bedroom alarm"],
            )
        finally:
            orch.close()

    def test_long_term_memories_remain_globally_shared_across_sessions(self):
        orch, mgr, _, llm = self._build_orch(use_sqlite=True)
        try:
            orch.handle_request(
                "Remember my name is Aditya",
                session_id="desktop_main",
                client_id="desktop_local",
                client_type="desktop",
            )

            self.spoken.clear()
            orch.handle_request(
                "What is my name?",
                session_id="esp32_s3_a",
                client_id="esp32_s3_1",
                client_type="esp32_s3",
            )
            self.assertIn("Aditya", self.spoken[-1])

            llm.prompts.clear()
            orch.handle_request(
                "Say hello",
                session_id="esp32_s3_b",
                client_id="esp32_s3_2",
                client_type="esp32_s3",
            )
            prompt_b = llm.prompts[-1][0]["content"]
            self.assertIn("[LONG-TERM MEMORY]", prompt_b)
            self.assertIn("Aditya", prompt_b)
            self.assertEqual(len(mgr.list_memories()), 1)
        finally:
            orch.close()

    def test_clearing_one_session_does_not_clear_another(self):
        orch, mgr, _, _ = self._build_orch(use_sqlite=True)
        try:
            orch.handle_request("Remember my favorite color is teal", session_id="desktop_main", client_id="desktop_local", client_type="desktop")
            orch.handle_request("Desktop turn 1", session_id="desktop_main", client_id="desktop_local", client_type="desktop")
            orch.handle_request("ESP-A turn 1", session_id="esp32_s3_a", client_id="esp32_s3_1", client_type="esp32_s3")
            orch.handle_request("ESP-B turn 1", session_id="esp32_s3_b", client_id="esp32_s3_2", client_type="esp32_s3")

            orch.handle_request("Clear conversation", session_id="esp32_s3_a", client_id="esp32_s3_1", client_type="esp32_s3")

            a_after_cmd = [t.user_message for t in mgr.get_recent_conversation(limit=10, session_id="esp32_s3_a")]
            self.assertNotIn("ESP-A turn 1", a_after_cmd)
            self.assertTrue(len(mgr.get_recent_conversation(limit=10, session_id="desktop_main")) >= 1)
            self.assertEqual(len(mgr.get_recent_conversation(limit=10, session_id="esp32_s3_b")), 1)
            self.assertEqual(len(mgr.list_memories()), 1)

            # Direct scoped reset clears esp32_s3_a completely without touching other sessions
            orch.reset_memory(session_id="esp32_s3_a")
            self.assertEqual(len(mgr.get_recent_conversation(limit=10, session_id="esp32_s3_a")), 0)
            self.assertTrue(len(mgr.get_recent_conversation(limit=10, session_id="desktop_main")) >= 1)
            self.assertEqual(len(mgr.get_recent_conversation(limit=10, session_id="esp32_s3_b")), 1)
        finally:
            orch.close()

    def test_concurrent_requests_do_not_leak_session_identity(self):
        orch, mgr, _, _ = self._build_orch(use_sqlite=True, delay_sec=0.02)
        try:
            self.assertFalse(hasattr(orch, "current_session_id"))
            self.assertFalse(hasattr(orch, "active_session_id"))

            errors = []

            def worker(sid: str, cid: str, ctype: str, count: int):
                try:
                    for idx in range(count):
                        orch.handle_request(
                            f"{sid} unique_msg_{idx}",
                            session_id=sid,
                            client_id=cid,
                            client_type=ctype,
                        )
                except Exception as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=worker, args=("desktop_main", "desktop_local", "desktop", 5)),
                threading.Thread(target=worker, args=("esp32_s3_a", "esp32_s3_1", "esp32_s3", 5)),
                threading.Thread(target=worker, args=("esp32_s3_b", "esp32_s3_2", "esp32_s3", 5)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15.0)

            self.assertEqual(errors, [])
            for sid in ("desktop_main", "esp32_s3_a", "esp32_s3_b"):
                turns = mgr.get_recent_conversation(limit=20, session_id=sid)
                self.assertEqual(len(turns), 5)
                for turn in turns:
                    self.assertEqual(turn.session_id, sid)
                    self.assertTrue(turn.user_message.startswith(f"{sid} unique_msg_"))
        finally:
            orch.close()

    def test_chat_memory_false_preserves_session_isolation_and_explicit_memory(self):
        orch, mgr, _, llm = self._build_orch(use_sqlite=True, chat_memory=False)
        try:
            orch.handle_request(
                "Ordinary chat in esp32_s3_a",
                session_id="esp32_s3_a",
                client_id="esp32_s3_1",
                client_type="esp32_s3",
            )
            self.assertEqual(len(mgr.get_recent_conversation(limit=10, session_id="esp32_s3_a")), 0)
            self.assertNotIn("[CONVERSATION HISTORY]", llm.prompts[-1][0]["content"])

            self.spoken.clear()
            orch.handle_request(
                "Remember my city is Bengaluru",
                session_id="esp32_s3_a",
                client_id="esp32_s3_1",
                client_type="esp32_s3",
            )
            self.assertIn("Bengaluru", self.spoken[-1])

            self.spoken.clear()
            orch.handle_request(
                "What is my city?",
                session_id="desktop_main",
                client_id="desktop_local",
                client_type="desktop",
            )
            self.assertIn("Bengaluru", self.spoken[-1])
        finally:
            orch.close()

    def test_backward_compatibility_legacy_default_and_desktop_wiring(self):
        orch, mgr, _, _ = self._build_orch(use_sqlite=False)
        try:
            # Caller omitting session identity uses legacy_default/legacy and stays isolated from desktop_main
            orch.handle_request("Legacy caller turn")
            orch.handle_request(
                "Desktop caller turn",
                session_id="desktop_main",
                client_id="desktop_local",
                client_type="desktop",
            )

            legacy_turns = mgr.get_recent_conversation(limit=10)
            self.assertEqual(len(legacy_turns), 1)
            self.assertEqual(legacy_turns[0].session_id, DEFAULT_SESSION_ID)
            self.assertEqual(legacy_turns[0].client_id, DEFAULT_CLIENT_ID)

            desk_turns = mgr.get_recent_conversation(limit=10, session_id="desktop_main")
            self.assertEqual(len(desk_turns), 1)
            self.assertEqual(desk_turns[0].user_message, "Desktop caller turn")
        finally:
            orch.close()

        agent_path = os.path.join(PROJECT_ROOT, "agent.py")
        with open(agent_path, "r", encoding="utf-8-sig") as f:
            agent_src = f.read()
        ast.parse(agent_src, filename="agent.py")
        self.assertIn('DESKTOP_CLIENT_ID = "desktop_local"', agent_src)
        self.assertIn('DESKTOP_CLIENT_TYPE = "desktop"', agent_src)
        self.assertIn('DESKTOP_SESSION_ID = "desktop_main"', agent_src)
        self.assertIn("session_id=DESKTOP_SESSION_ID", agent_src)
        self.assertIn("client_id=DESKTOP_CLIENT_ID", agent_src)
        self.assertIn("client_type=DESKTOP_CLIENT_TYPE", agent_src)


if __name__ == "__main__":
    unittest.main()
