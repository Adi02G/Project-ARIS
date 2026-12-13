"""Stage B: Desktop Memory Unification Regression Tests."""

import ast
import hashlib
import os
import sqlite3
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import SilentSoundManager, StateManager
from memory.memory_interface import ConversationTurn
from memory.memory_manager import MemoryManager
from memory.sqlite_memory import SQLiteMemoryStore


class _CapturingLLM:
    text_model = "gemma3:1b"
    vision_model = "moondream"

    def __init__(self, reply: str = "Understood."):
        self.reply = reply
        self.captured_messages = []

    def chat(self, messages, model=None, options=None):
        self.captured_messages.append(messages)
        return self.reply

    def chat_stream(self, messages, model=None, options=None):
        self.captured_messages.append(messages)
        yield {"message": {"content": self.reply}}


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class TestStageBDesktopMemoryUnification(unittest.TestCase):
    """Verify Stage B desktop memory unification and chat_memory config behavior."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_stage_b_")
        self.db_path = os.path.join(self.tmp_dir.name, "stage_b_test.db")
        self.spoken = []

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _build_orch(self, chat_memory: bool = True, llm: _CapturingLLM = None):
        store = SQLiteMemoryStore(db_path=self.db_path)
        mgr = MemoryManager(store)
        llm_obj = llm or _CapturingLLM()
        orch = Orchestrator(
            state_manager=StateManager(SilentSoundManager()),
            llm_manager=llm_obj,
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(),
            memory_manager=mgr,
            tts_enqueue_callback=lambda t: self.spoken.append(t),
            chat_memory=chat_memory,
        )
        return orch, mgr, store, llm_obj

    def test_a_chat_memory_true_records_turns_injects_context_and_supports_long_term_memory(self):
        orch, mgr, _, llm = self._build_orch(chat_memory=True)
        try:
            self.assertTrue(orch.chat_memory)
            orch.handle_request("Remember my favorite color is teal")
            orch.handle_request("What is a binary tree?")
            orch.handle_request("Explain its height.")

            turns = mgr.get_recent_conversation(limit=10)
            self.assertTrue(len(turns) >= 2)
            self.assertTrue(any("What is a binary tree?" in t.user_message for t in turns))

            last_sys = llm.captured_messages[-1][0]["content"]
            self.assertIn("[CONVERSATION HISTORY]", last_sys)
            self.assertIn("What is a binary tree?", last_sys)
            self.assertIn("[LONG-TERM MEMORY]", last_sys)
            self.assertIn("teal", last_sys)
        finally:
            orch.close()

    def test_b_chat_memory_false_skips_conversation_storage_and_injection_but_keeps_explicit_memory(self):
        # Pre-seed one conversation turn to verify build_context omits it when chat_memory=False
        seed_store = SQLiteMemoryStore(db_path=self.db_path)
        seed_store.save_conversation_turn(
            ConversationTurn(user_message="Old seeded user turn", assistant_message="Old seeded reply")
        )
        seed_store.close()

        orch, mgr, _, llm = self._build_orch(chat_memory=False)
        try:
            self.assertFalse(orch.chat_memory)

            # Ordinary chat must not store new turns or inject [CONVERSATION HISTORY]
            orch.handle_request("What is a hash table?")
            turns_after_chat = mgr.get_recent_conversation(limit=10)
            self.assertEqual(len(turns_after_chat), 1)
            self.assertEqual(turns_after_chat[0].user_message, "Old seeded user turn")

            sys_prompt_sent = llm.captured_messages[-1][0]["content"]
            self.assertNotIn("[CONVERSATION HISTORY]", sys_prompt_sent)
            self.assertNotIn("Old seeded user turn", sys_prompt_sent)

            # Explicit remember / recall / forget / clear must still work
            self.spoken.clear()
            orch.handle_request("Remember my city is Bengaluru")
            self.assertIn("Bengaluru", self.spoken[-1])

            self.spoken.clear()
            orch.handle_request("What is my city?")
            self.assertIn("Bengaluru", self.spoken[-1])

            # Privacy protection remains active for both explicit memory and passive chat
            self.spoken.clear()
            orch.handle_request("Remember my password is secretPassword99!")
            self.assertIn("can't save passwords", self.spoken[-1].lower())

            # Forget specific memory
            self.spoken.clear()
            orch.handle_request("Forget my city")
            self.assertEqual(len(mgr.list_memories()), 0)

            # Clear conversation command still clears seeded turn
            self.spoken.clear()
            orch.handle_request("Clear conversation")
            self.assertEqual(len(mgr.get_recent_conversation(limit=10)), 0)
        finally:
            orch.close()

    def test_c_desktop_agent_and_orchestrator_legacy_json_removed(self):
        agent_path = os.path.join(PROJECT_ROOT, "agent.py")
        with open(agent_path, "r", encoding="utf-8-sig") as f:
            agent_src = f.read()

        for forbidden in (
            "MEMORY_FILE",
            "memory.json",
            "load_chat_history",
            "save_chat_history",
            "permanent_memory",
            "session_memory",
        ):
            self.assertNotIn(forbidden, agent_src, f"Legacy symbol '{forbidden}' still present in agent.py")

        self.assertIn('chat_memory=CURRENT_CONFIG.get("chat_memory", True)', agent_src)
        ast.parse(agent_src, filename="agent.py")

        orch_path = os.path.join(PROJECT_ROOT, "core", "orchestrator.py")
        with open(orch_path, "r", encoding="utf-8-sig") as f:
            orch_src = f.read()
        self.assertNotIn("permanent_memory", orch_src)

        orch, mgr, _, _ = self._build_orch(chat_memory=True)
        try:
            self.assertFalse(hasattr(orch, "permanent_memory"))
            orch.handle_request("Hi ARIS")
            self.assertEqual(len(orch.session_memory), 2)
            orch.session_memory = []
            self.assertEqual(orch.session_memory, [])
            self.assertEqual(len(mgr.get_recent_conversation(limit=10)), 0)
        finally:
            orch.close()

    def test_d_sqlite_persistence_across_close_reopen_and_memory_json_untouched(self):
        legacy_json = os.path.join(PROJECT_ROOT, "memory.json")
        pre_exists = os.path.exists(legacy_json)
        pre_hash = _file_sha256(legacy_json) if pre_exists else None
        pre_stat = os.stat(legacy_json) if pre_exists else None

        orch1, _, _, _ = self._build_orch(chat_memory=True)
        try:
            orch1.handle_request("Remember my name is Aditya")
            orch1.handle_request("Remember my favorite color is emerald")
            orch1.handle_request("Tell me a joke")
        finally:
            orch1.close()

        # Reopen fresh Orchestrator + SQLiteMemoryStore on same temp DB
        orch2, mgr2, _, _ = self._build_orch(chat_memory=True)
        try:
            self.spoken.clear()
            orch2.handle_request("What is my name?")
            self.assertIn("Aditya", self.spoken[-1])

            self.spoken.clear()
            orch2.handle_request("Forget my favorite color")
            self.assertEqual(len(mgr2.list_memories()), 1)

            self.spoken.clear()
            orch2.handle_request("Clear all my memories")
            self.assertEqual(len(mgr2.list_memories()), 0)
            self.assertTrue(len(mgr2.get_recent_conversation(limit=10)) >= 1)
        finally:
            orch2.close()

        self.assertEqual(os.path.exists(legacy_json), pre_exists)
        if pre_exists:
            self.assertEqual(_file_sha256(legacy_json), pre_hash)
            self.assertEqual(os.stat(legacy_json).st_mtime_ns, pre_stat.st_mtime_ns)


if __name__ == "__main__":
    unittest.main()

