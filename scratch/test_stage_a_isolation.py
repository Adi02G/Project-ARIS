"""Stage A Step 5: Production SQLite DB Isolation Regression Tests."""

import ast
import glob
import hashlib
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import SoundManager, StateManager
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import DEFAULT_DB_PATH, SQLiteMemoryStore


class _SilentSound(SoundManager):
    def play_sound(self, file_path): pass
    def start_thinking_sound_loop(self): pass
    def stop_thinking_sound_loop(self): pass


class _DummyLLM:
    text_model = "gemma3:1b"
    vision_model = "moondream"

    def chat(self, messages, model=None, options=None):
        return "Hello from isolated test."

    def chat_stream(self, messages, model=None, options=None):
        yield {"message": {"content": "Hello from isolated test."}}


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _func_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


class TestStageAProductionDBIsolation(unittest.TestCase):
    """Verify no scratch test touches production data/aris_memory.db."""

    def test_all_scratch_tests_isolate_orchestrator_and_sqlite_stores(self):
        scratch_dir = os.path.join(PROJECT_ROOT, "scratch")
        test_files = sorted(glob.glob(os.path.join(scratch_dir, "test_*.py")))
        self.assertTrue(len(test_files) > 0)

        violations = []
        for path in test_files:
            rel = os.path.relpath(path, PROJECT_ROOT)
            with open(path, "r", encoding="utf-8-sig") as f:
                src = f.read()
            tree = ast.parse(src, filename=rel)
            uses_aris_db_env = "ARIS_DB_PATH" in src

            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fname = _func_name(node.func)
                if fname == "Orchestrator":
                    kw_names = {kw.arg for kw in node.keywords if kw.arg}
                    if "memory_manager" not in kw_names:
                        violations.append(
                            f"{rel}:{node.lineno} calls Orchestrator(...) without memory_manager="
                        )
                    else:
                        for kw in node.keywords:
                            if (
                                kw.arg == "memory_manager"
                                and isinstance(kw.value, ast.Constant)
                                and kw.value.value is None
                                and not uses_aris_db_env
                            ):
                                violations.append(
                                    f"{rel}:{node.lineno} passes memory_manager=None without ARIS_DB_PATH"
                                )
                elif fname == "SQLiteMemoryStore":
                    has_path_arg = bool(node.args) or any(
                        kw.arg == "db_path" for kw in node.keywords
                    )
                    if not has_path_arg and not uses_aris_db_env:
                        violations.append(
                            f"{rel}:{node.lineno} calls SQLiteMemoryStore() without db_path or ARIS_DB_PATH"
                        )

        self.assertEqual(violations, [], "Production DB isolation violations:\n" + "\n".join(violations))

    def test_sqlite_store_honors_aris_db_path_env_var(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_db = os.path.join(tmp_dir, "env_isolated_aris.db")
            with patch.dict(os.environ, {"ARIS_DB_PATH": temp_db}):
                store = SQLiteMemoryStore()
                self.assertEqual(os.path.abspath(store.db_path), os.path.abspath(temp_db))
                self.assertNotEqual(
                    os.path.abspath(store.db_path), os.path.abspath(DEFAULT_DB_PATH)
                )
                mgr = MemoryManager(store)
                try:
                    mgr.upsert_memory("profile", "city", "Bengaluru")
                    mgr.record_conversation_turn("Where am I?", "Bengaluru.")
                    self.assertTrue(os.path.exists(temp_db))
                    self.assertEqual(len(mgr.list_memories()), 1)
                    self.assertEqual(len(mgr.get_recent_conversation(limit=5)), 1)
                finally:
                    mgr.close()

    def test_orchestrator_test_execution_does_not_modify_production_db(self):
        prod_db = os.path.abspath(DEFAULT_DB_PATH)
        pre_exists = os.path.exists(prod_db)
        pre_hash = _file_sha256(prod_db) if pre_exists else None
        pre_stat = os.stat(prod_db) if pre_exists else None

        spoken = []
        orch = Orchestrator(
            state_manager=StateManager(_SilentSound()),
            llm_manager=_DummyLLM(),
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(),
            memory_manager=MemoryManager(MockMemoryStore()),
            tts_enqueue_callback=lambda msg: spoken.append(msg),
        )
        try:
            orch.handle_request("Remember my favorite color is teal")
            orch.handle_request("What is a binary search tree?")
            orch.handle_request("My password is TempSecretValue123!")
            self.assertTrue(len(spoken) >= 3)
        finally:
            orch.close()

        self.assertEqual(os.path.exists(prod_db), pre_exists)
        if pre_exists:
            post_stat = os.stat(prod_db)
            post_hash = _file_sha256(prod_db)
            self.assertEqual(post_stat.st_size, pre_stat.st_size)
            self.assertEqual(post_stat.st_mtime_ns, pre_stat.st_mtime_ns)
            self.assertEqual(post_hash, pre_hash)


if __name__ == "__main__":
    unittest.main()

