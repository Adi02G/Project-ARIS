"""ARIS Phase 9.8 — Privacy, Sensitive Data Guards & Memory Wipe Test Suite.

Comprehensive validation of:
- Section A: Allowed innocent memories
- Section B: Password credential rejection
- Section C: API / Authentication token rejection
- Section D: Financial credential rejection
- Section E: Synthetic government identifier rejection
- Section F: Secret embedded in innocent value rejection
- Section G: Direct MemoryManager bypass prevention (remember, upsert, update)
- Section H: FactExtractor bypass prevention
- Section I: Update protection (existing safe memory not corrupted by sensitive update)
- Section J: Category-specific memory clearing
- Section K: Full long-term memory wipe (wipe_all_memories)
- Section L: Conversation isolation (wipe long-term leaves conversation intact)
- Section M: Reverse isolation (clear conversation leaves long-term memories intact)
- Section N: Restart persistence after wipe
- Section O: User-facing responses & non-echoing of secrets
- Section P: TTS purity (zero secrets or internal errors)
- Performance metrics benchmark
"""

import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from core.orchestrator import Orchestrator
from core.state_manager import StateManager
from memory.fact_extractor import FactCandidate, FactExtractor
from memory.memory_interface import MemoryEntry
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.privacy_guard import MemoryPrivacyGuard, PrivacyViolationError
from memory.sqlite_memory import SQLiteMemoryStore


class TestAllowedMemories(unittest.TestCase):
    """Section A: Validate that innocent, normal declarative memories pass without restriction."""

    def setUp(self):
        self.guard = MemoryPrivacyGuard()

    def test_innocent_profile_and_preferences_allowed(self):
        innocent_cases = [
            ("profile", "name", "Aditya"),
            ("profile", "city", "Bangalore"),
            ("profile", "country", "India"),
            ("profile", "occupation", "software engineer"),
            ("profile", "college", "Stanford University"),
            ("preference", "favorite_color", "blue"),
            ("preference", "favorite_food", "pizza"),
            ("preference", "favorite_genre", "rock"),
            ("fact", "birthday", "August 15"),
            ("fact", "pet", "golden retriever"),
            ("fact", "car", "Honda Civic"),
            ("fact", "statement", "I have a bank account"),
            ("fact", "statement", "I have a credit card"),
            ("fact", "statement", "My password manager is open source"),
        ]
        for cat, key, val in innocent_cases:
            is_safe, reason = self.guard.validate(cat, key, val)
            self.assertTrue(is_safe, f"Expected safe for '{key}'='{val}', got rejected: {reason}")
            self.assertEqual(reason, "safe")


class TestSensitiveRejection(unittest.TestCase):
    """Sections B, C, D, E, F: Validate rejection of sensitive credentials, secrets, and identifiers."""

    def setUp(self):
        self.guard = MemoryPrivacyGuard()

    def test_password_rejection(self):
        cases = [
            ("profile", "password", "supersecret123"),
            ("profile", "passwd", "hunter2"),
            ("profile", "passcode", "123456"),
            ("profile", "login_password", "MyP@ssw0rd!"),
            ("fact", "secret", "My password is supersecret123"),
            ("fact", "note", "password: secretPass123"),
        ]
        for cat, key, val in cases:
            is_safe, reason = self.guard.validate(cat, key, val)
            self.assertFalse(is_safe, f"Expected password rejection for {key}")
            self.assertIn("password", reason)

    def test_api_token_rejection(self):
        cases = [
            ("profile", "api_key", "sk-live-12345678901234567890"),
            ("profile", "access_token", "token_value_abc"),
            ("profile", "bearer_token", "bearer_val"),
            ("profile", "client_secret", "secret_val"),
            ("profile", "private_key", "key_val"),
            ("preference", "favorite_color", "sk-live-abcdef1234567890abcdef"),  # innocent key, API secret value
            ("preference", "note", "ghp_123456789012345678901234567890123456"),  # GitHub token
            ("fact", "note", "AKIAIOSFODNN7EXAMPLE"),  # AWS Access Key ID
            ("fact", "note", "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdef1234567890"),
            ("fact", "note", "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA..."),
        ]
        for cat, key, val in cases:
            is_safe, reason = self.guard.validate(cat, key, val)
            self.assertFalse(is_safe, f"Expected auth/api token rejection for '{key}'")

    def test_financial_rejection(self):
        cases = [
            ("profile", "credit_card", "4111 1111 1111 1111"),
            ("profile", "debit_card", "5500 0000 0000 0004"),
            ("profile", "cvv", "123"),
            ("profile", "cvc", "456"),
            ("fact", "note", "4111-1111-1111-1111"),
            ("fact", "note", "3782 822463 10005"),  # Amex
            ("fact", "note", "My CVV is 987"),
            ("fact", "note", "4111111111111111"),  # unformatted 16-digit card
        ]
        for cat, key, val in cases:
            is_safe, reason = self.guard.validate(cat, key, val)
            self.assertFalse(is_safe, f"Expected financial rejection for '{key}'")
            self.assertIn("financial", reason)

    def test_government_id_rejection(self):
        cases = [
            ("profile", "ssn", "123-45-6789"),
            ("fact", "note", "My SSN is 123-45-6789"),
            ("profile", "aadhaar", "1234 5678 9012"),
            ("profile", "pan_number", "ABCDE1234F"),
            ("profile", "passport_number", "A12345678"),
        ]
        for cat, key, val in cases:
            is_safe, reason = self.guard.validate(cat, key, val)
            self.assertFalse(is_safe, f"Expected government ID rejection for '{key}'")
            self.assertIn("government", reason)

    def test_secret_embedded_in_innocent_value_rejected(self):
        # Key says 'favorite_color', but value is an API key
        is_safe, reason = self.guard.validate("preference", "favorite_color", "sk-live-1234567890abcdef123456")
        self.assertFalse(is_safe)
        self.assertIn("api_token", reason)

        # Key says 'note', but value is inline password
        is_safe, reason = self.guard.validate("fact", "note", "My password is hunter2")
        self.assertFalse(is_safe)
        self.assertIn("password", reason)


class TestMemoryManagerPersistenceBoundary(unittest.TestCase):
    """Section G & I: Direct MemoryManager bypass prevention and update protection."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)

    def test_remember_sensitive_data_raises_privacy_error(self):
        with self.assertRaises(PrivacyViolationError) as ctx:
            self.manager.remember("profile", "password", "secret123")
        self.assertEqual(ctx.exception.category, "profile")
        self.assertEqual(ctx.exception.key, "password")
        self.assertNotIn("secret123", str(ctx.exception), "Raw secret must never be present in error message")
        self.assertEqual(len(self.manager.list_memories()), 0, "No memory entry should be created in store")

    def test_upsert_sensitive_data_raises_privacy_error(self):
        with self.assertRaises(PrivacyViolationError) as ctx:
            self.manager.upsert_memory("preference", "api_key", "sk-live-12345678901234567890")
        self.assertEqual(ctx.exception.key, "api_key")
        self.assertEqual(len(self.manager.list_memories()), 0)

    def test_update_sensitive_data_raises_privacy_error(self):
        # 1. Create a safe memory
        entry_id = self.manager.remember("preference", "favorite_color", "blue")
        entry = self.manager.get_memory(entry_id)
        self.assertIsNotNone(entry)

        # 2. Modify entry to contain a secret and attempt update
        entry.value = "sk-live-1234567890abcdef123456"
        with self.assertRaises(PrivacyViolationError):
            self.manager.update_memory(entry)

        # 3. Verify original safe value in store remains completely unchanged
        reloaded = self.manager.get_memory(entry_id)
        self.assertEqual(reloaded.value, "blue", "Safe memory value must remain unchanged after rejected update")

    def test_upsert_update_protection_preserves_original_value(self):
        # 1. Create safe initial memory
        self.manager.upsert_memory("preference", "favorite_color", "blue")
        self.assertEqual(self.manager.list_memories()[0].value, "blue")

        # 2. Attempt upsert with sensitive value on existing key
        with self.assertRaises(PrivacyViolationError):
            self.manager.upsert_memory("preference", "favorite_color", "sk-live-1234567890abcdef123456")

        # 3. Verify original value is preserved
        self.assertEqual(self.manager.list_memories()[0].value, "blue")


class TestFactExtractorPrivacyIntegration(unittest.TestCase):
    """Section H: FactExtractor sensitive candidate protection."""

    def setUp(self):
        self.mock_store = MockMemoryStore()
        self.manager = MemoryManager(self.mock_store)
        self.extractor = FactExtractor(memory_manager=self.manager)

    def tearDown(self):
        self.extractor.close()

    def test_fact_extractor_rejects_sensitive_statements(self):
        sensitive_inputs = [
            ("My password is secret123.", "password"),
            ("My api_key is sk-live-12345678901234567890.", "api_key"),
            ("My credit card is 4111 1111 1111 1111.", "credit_card"),
            ("My SSN is 123-45-6789.", "ssn"),
        ]
        for text, _ in sensitive_inputs:
            candidates = self.extractor.extract_and_validate(text)
            self.assertEqual(candidates, [], f"Expected FactExtractor to reject sensitive input: '{text}'")

            # process_turn must not persist anything
            self.extractor.process_turn(text, "Understood.")
            self.assertEqual(self.manager.list_memories(), [], "No memories should be persisted")


class TestMemoryWipeAndDomainIsolation(unittest.TestCase):
    """Sections J, K, L, M, N: Wipe semantics, category clearing, and domain isolation."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="aris_wipe_test_")
        self.db_path = os.path.join(self.temp_dir, "wipe_test.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(store=self.store)

    def tearDown(self):
        self.manager.close()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_category_clearing(self):
        # Save across multiple categories
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.manager.upsert_memory("preference", "favorite_color", "blue")
        self.manager.upsert_memory("preference", "favorite_food", "pizza")
        self.manager.upsert_memory("fact", "city", "Bangalore")

        self.assertEqual(len(self.manager.list_memories()), 4)

        # Clear only 'preference' category
        cleared_count = self.manager.clear_memories(category="preference")
        self.assertEqual(cleared_count, 2)

        # Verify other categories remain intact
        remaining = self.manager.list_memories()
        self.assertEqual(len(remaining), 2)
        rem_keys = {m.key for m in remaining}
        self.assertEqual(rem_keys, {"name", "city"})

    def test_full_wipe_all_memories(self):
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.manager.upsert_memory("preference", "favorite_color", "blue")
        self.manager.upsert_memory("fact", "pet", "dog")

        self.assertEqual(len(self.manager.list_memories()), 3)

        wiped = self.manager.wipe_all_memories()
        self.assertEqual(wiped, 3)
        self.assertEqual(len(self.manager.list_memories()), 0)

    def test_conversation_isolation_when_wiping_memories(self):
        # 1. Save long-term memories
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.manager.upsert_memory("preference", "favorite_color", "blue")

        # 2. Record conversation turns
        self.manager.record_conversation_turn("Hello ARIS", "Hello Aditya!")
        self.manager.record_conversation_turn("How are you?", "I am doing well.")

        # 3. Wipe all memories
        self.manager.wipe_all_memories()

        # 4. Long-term memories must be empty, but conversation history MUST REMAIN
        self.assertEqual(len(self.manager.list_memories()), 0)
        recent_turns = self.manager.get_recent_conversation()
        self.assertEqual(len(recent_turns), 2)
        self.assertEqual(recent_turns[0].user_message, "Hello ARIS")

    def test_reverse_isolation_when_clearing_conversation(self):
        # 1. Save long-term memories
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.manager.upsert_memory("preference", "favorite_color", "blue")

        # 2. Record conversation turns
        self.manager.record_conversation_turn("Hello ARIS", "Hello Aditya!")

        # 3. Clear conversation
        cleared_turns = self.manager.clear_conversation()
        self.assertEqual(cleared_turns, 1)

        # 4. Conversation must be empty, but long-term memories MUST REMAIN INTACT
        self.assertEqual(len(self.manager.get_recent_conversation()), 0)
        self.assertEqual(len(self.manager.list_memories()), 2)

    def test_restart_persistence_after_wipe(self):
        # 1. Save and then wipe in session 1
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.manager.upsert_memory("preference", "favorite_color", "blue")
        self.manager.wipe_all_memories()
        self.manager.close()

        # 2. Re-open SQLite store from same DB file in session 2
        store2 = SQLiteMemoryStore(db_path=self.db_path)
        mgr2 = MemoryManager(store=store2)

        # 3. Verify wiped data remains completely empty across restart
        self.assertEqual(len(mgr2.list_memories()), 0)
        mgr2.close()


class TestUserFacingPrivacyAndTTSPurity(unittest.TestCase):
    """Sections O & P: Orchestrator user-facing privacy responses and TTS purity."""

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

    def test_sensitive_rejection_gives_polite_response_without_echoing_secret(self):
        secret_utterance = "Remember my password is superSecretPassword99!"
        self.spoken_lines.clear()
        self.orch.handle_request(secret_utterance)

        # Response must inform user about credential rejection
        self.assertTrue(len(self.spoken_lines) > 0)
        response = self.spoken_lines[-1]
        self.assertIn("can't save passwords or other sensitive credentials", response.lower())

        # Secret must NEVER be echoed
        self.assertNotIn("superSecretPassword99", response)
        self.assertNotIn("supersecretpassword99", response.lower())

        # Zero memories saved
        self.assertEqual(len(self.manager.list_memories()), 0)

    def test_clear_all_memories_command(self):
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.spoken_lines.clear()

        self.orch.handle_request("Clear all my memories.")
        self.assertTrue(len(self.spoken_lines) > 0)
        response = self.spoken_lines[-1]
        self.assertIn("cleared all your saved long-term memories", response.lower())
        self.assertEqual(len(self.manager.list_memories()), 0)

    def test_forget_everything_command(self):
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.spoken_lines.clear()

        self.orch.handle_request("Forget everything you remember about me.")
        self.assertTrue(len(self.spoken_lines) > 0)
        response = self.spoken_lines[-1]
        self.assertIn("cleared all your saved long-term memories", response.lower())
        self.assertEqual(len(self.manager.list_memories()), 0)

    def test_clear_conversation_preserves_long_term_memories(self):
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.spoken_lines.clear()

        self.orch.handle_request("Clear conversation.")
        self.assertTrue(len(self.spoken_lines) > 0)
        response = self.spoken_lines[-1]
        self.assertIn("cleared our conversation history", response.lower())

        # Long term memory must remain intact!
        self.assertEqual(len(self.manager.list_memories()), 1)
        self.assertEqual(self.manager.list_memories()[0].value, "Aditya")

    def test_reset_memory_follows_conversation_history_semantics(self):
        self.manager.upsert_memory("profile", "name", "Aditya")
        self.spoken_lines.clear()

        self.orch.handle_request("Reset memory.")
        self.assertTrue(len(self.spoken_lines) > 0)
        response = self.spoken_lines[-1]
        self.assertIn("cleared our conversation history", response.lower())

        # Long term memory remains intact!
        self.assertEqual(len(self.manager.list_memories()), 1)


class TestPrivacyPerformanceMetrics(unittest.TestCase):
    """Section 16: Benchmark privacy validation and rejection latencies."""

    def test_privacy_benchmark(self):
        guard = MemoryPrivacyGuard()
        mock_store = MockMemoryStore()
        manager = MemoryManager(mock_store, privacy_guard=guard)

        # 1. Privacy validation latency
        iterations = 1000
        start = time.perf_counter()
        for _ in range(iterations):
            guard.validate("preference", "favorite_color", "blue")
        elapsed = time.perf_counter() - start
        avg_val_us = (elapsed / iterations) * 1_000_000
        print(f"\n[PRIVACY PERF] Validation latency: {avg_val_us:.2f} µs / check")
        self.assertLess(avg_val_us, 200, "Privacy validation must execute in < 200 µs")

        # 2. Normal memory save latency
        start = time.perf_counter()
        manager.upsert_memory("profile", "name", "Aditya")
        save_ms = (time.perf_counter() - start) * 1000
        print(f"[PRIVACY PERF] Normal memory upsert latency: {save_ms:.2f} ms")
        self.assertLess(save_ms, 5.0)

        # 3. Rejected sensitive memory latency
        start = time.perf_counter()
        try:
            manager.upsert_memory("profile", "password", "supersecret123")
        except PrivacyViolationError:
            pass
        reject_ms = (time.perf_counter() - start) * 1000
        print(f"[PRIVACY PERF] Rejected sensitive memory latency: {reject_ms:.2f} ms")
        self.assertLess(reject_ms, 5.0)


from core.state_manager import SoundManager as _BaseSoundManager


class _SilentSoundManager(_BaseSoundManager):
    def play_sound(self, file_path): pass
    def start_thinking_sound_loop(self): pass
    def stop_thinking_sound_loop(self): pass


class _CapturingLLM:
    def __init__(self, reply_text: str = "Understood."):
        self.text_model = "gemma3:1b"
        self.vision_model = "moondream"
        self.reply_text = reply_text
        self.captured_prompts = []

    def chat(self, messages, model=None, options=None):
        self.captured_prompts.append(messages)
        return self.reply_text

    def chat_stream(self, messages, model=None, options=None):
        self.captured_prompts.append(messages)
        yield {"message": {"content": self.reply_text}}


class TestStageAPrivacyConversationIsolation(unittest.TestCase):
    """Stage A Step 1 tests: sensitive content must never enter SQLite conversations or LLM context."""

    def setUp(self):
        import tempfile
        from core.intent_router import IntentRouter
        from core.orchestrator import Orchestrator
        from core.state_manager import StateManager
        from memory.memory_manager import MemoryManager
        from memory.sqlite_memory import SQLiteMemoryStore

        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "stage_a_privacy.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(self.store)
        self.llm = _CapturingLLM()
        self.spoken = []
        self.orch = Orchestrator(
            state_manager=StateManager(_SilentSoundManager()),
            llm_manager=self.llm,
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(),
            tts_enqueue_callback=lambda t: self.spoken.append(t),
            memory_manager=self.manager,
        )

    def tearDown(self):
        self.orch.close()
        self.tmp_dir.cleanup()

    def _raw_db_rows(self):
        import sqlite3
        conn = sqlite3.connect(self.db_path)
        try:
            conv_rows = conn.execute(
                "SELECT user_message, assistant_message FROM conversations"
            ).fetchall()
            mem_rows = conn.execute(
                "SELECT category, key, value FROM memories"
            ).fetchall()
            return conv_rows, mem_rows
        finally:
            conn.close()

    def test_rejected_memory_save_never_enters_conversations_or_prompt(self):
        secret = "superSecretPassword99!"
        utterance = f"Remember my password is {secret}"
        self.orch.handle_request(utterance)

        self.assertTrue(len(self.spoken) >= 1)
        self.assertIn("can't save passwords", self.spoken[-1].lower())
        self.assertNotIn(secret, self.spoken[-1])

        self.assertEqual(len(self.manager.list_memories()), 0)
        self.assertEqual(len(self.manager.get_recent_conversation(limit=20)), 0)
        conv_rows, mem_rows = self._raw_db_rows()
        self.assertEqual(len(conv_rows), 0)
        self.assertEqual(len(mem_rows), 0)

        # Subsequent innocent request must receive zero trace of rejected utterance
        self.llm.captured_prompts.clear()
        self.orch.handle_request("What is a binary tree?")
        self.assertTrue(len(self.llm.captured_prompts) >= 1)
        serialized = str(self.llm.captured_prompts[-1])
        self.assertNotIn(secret, serialized)
        self.assertNotIn("Remember my password", serialized)

    def test_passive_sensitive_user_statements_blocked_across_categories(self):
        cases = [
            ("My password for GitHub is gitPass_9981!", "gitPass_9981!"),
            ("Here is my passphrase: correct-horse-battery-staple", "correct-horse-battery-staple"),
            ("Use API key sk-live-9876543210abcdef1234", "sk-live-9876543210abcdef1234"),
            ("My GitHub token is ghp_1234567890abcdefghijklmnop", "ghp_1234567890abcdefghijklmnop"),
            ("AWS access key AKIAIOSFODNN7EXAMPLE12", "AKIAIOSFODNN7EXAMPLE12"),
            ("My API key is my_key_123456", "my_key_123456"),
            ("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0In0", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"),
            ("My PIN is 4829", "4829"),
            ("ATM PIN number is 9012", "9012"),
            ("My card 4111 1111 1111 1111 expires 12/28", "4111 1111 1111 1111"),
            ("The CVV is 742", "742"),
            ("My Aadhaar is 1234 5678 9012", "1234 5678 9012"),
            ("Aadhaar 1234-5678-9012", "1234-5678-9012"),
            ("My Aadhaar number is 123456789012", "123456789012"),
            ("My PAN is ABCDE1234F", "ABCDE1234F"),
            ("my pan card is abcde1234f", "abcde1234f"),
        ]
        for msg, leaked_token in cases:
            # 1. Privacy guard validates raw text directly
            ok, reason = MemoryPrivacyGuard().validate_text(msg)
            self.assertFalse(ok, f"Expected privacy block for input: {msg}")
            self.assertTrue(len(reason) > 0)

            # 2. MemoryManager rejects turn and exception does not echo secret
            with self.assertRaises(PrivacyViolationError) as ctx:
                self.manager.record_conversation_turn(msg, "Noted.")
            self.assertNotIn(leaked_token, str(ctx.exception))

            # 3. Orchestrator passive flow never persists sensitive user message
            self.llm.captured_prompts.clear()
            self.orch.handle_request(msg)
            conv_rows, _ = self._raw_db_rows()
            joined_db = " ".join(f"{u} {a}" for u, a in conv_rows)
            self.assertNotIn(leaked_token, joined_db, f"Secret leaked to DB for: {msg}")

            # 4. Subsequent build_context never carries secret
            context_str = self.manager.build_context(include_conversation=True, include_memories=True)
            self.assertNotIn(leaked_token, context_str)

    def test_sensitive_assistant_response_also_blocked_from_sqlite(self):
        secret_reply = "Your temporary API key is sk-live-9999888877776666."
        with self.assertRaises(PrivacyViolationError) as ctx:
            self.manager.record_conversation_turn("Check config status", secret_reply)
        self.assertNotIn("sk-live-9999888877776666", str(ctx.exception))

        self.llm.reply_text = secret_reply
        self.orch.handle_request("Tell me the status")
        conv_rows, _ = self._raw_db_rows()
        self.assertEqual(len(conv_rows), 0)

    def test_defense_in_depth_filters_legacy_sensitive_rows_and_preserves_benign_prose(self):
        benign_turns = [
            ("Hello ARIS", "Hi, how can I help?"),
            ("I have a bank account", "Okay."),
            ("My password manager is open source", "Good choice."),
            ("An API key is used for auth", "Yes, that's standard."),
        ]
        for u, a in benign_turns:
            ok_u, reason_u = MemoryPrivacyGuard().validate_text(u)
            self.assertTrue(ok_u, f"False positive on benign utterance '{u}': {reason_u}")
            self.manager.record_conversation_turn(u, a)

        # Simulate pre-existing / bypassed sensitive rows directly in SQLite
        from memory.memory_interface import ConversationTurn
        self.store.save_conversation_turn(
            ConversationTurn(user_message="My GitHub password is leak_user_pass_123", assistant_message="Okay.")
        )
        self.store.save_conversation_turn(
            ConversationTurn(user_message="Show my id", assistant_message="Your PAN is ABCDE1234F.")
        )

        ctx = self.manager.build_context(
            include_conversation=True,
            include_memories=True,
            conversation_limit=20,
        )
        self.assertNotIn("leak_user_pass_123", ctx)
        self.assertNotIn("ABCDE1234F", ctx)
        self.assertIn("I have a bank account", ctx)
        self.assertIn("My password manager is open source", ctx)
        self.assertIn("An API key is used for auth", ctx)


if __name__ == "__main__":
    unittest.main()
