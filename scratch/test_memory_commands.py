"""ARIS Phase 9.6 — Explicit Memory Commands Test Suite.

Validates deterministic routing and execution for explicit user memory directives:
1. Explicit Save (Profile, Preference, Fact)
2. Non-Explicit Declarative Statements (No Long-Term Memory Created)
3. Recall (All, Category-specific, Key-specific, Empty)
4. Forget (By key, By explicit phrase, Nonexistent, Ambiguous)
5. Clear (All long-term memories vs Conversation history isolation)
6. Upsert / Update (No duplicate, Created_at preserved)
7. Intent Precedence (Media, Vision, Local Query, Memory)
8. Security / False Positive Prevention ("remember when...", "do you remember this movie?")
9. Orchestrator Integration & TTS Purity
10. SQLite Restart Persistence
11. Performance Overhead Benchmark
"""

import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from core.intent_router import Intent, IntentRouter, IntentResult, MemoryAction
from core.orchestrator import Orchestrator
from memory.memory_interface import ConversationTurn, MemoryEntry
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore


class FakeLLMManager:
    """Mock LLMManager to avoid Ollama dependency during unit testing."""

    def __init__(self, canned_response="This is an LLM response."):
        self.canned_response = canned_response
        self.last_prompt = None
        self.last_messages = None
        self.text_model = "fake_model"

    def chat_stream(self, messages, model=None):
        self.last_messages = messages
        words = self.canned_response.split(" ")
        for i, w in enumerate(words):
            chunk = w + (" " if i < len(words) - 1 else "")
            yield {"message": {"content": chunk}}

    def chat(self, prompt, model=None):
        self.last_prompt = prompt
        return self.canned_response


class FakeStateManager:
    """Mock StateManager to avoid Tkinter UI dependency."""

    def __init__(self):
        self.current_state = None
        self.sound_manager = MagicMock()

    def set_state(self, state, text=None, cam_path=None):
        self.current_state = state


class TestPhase96MemoryCommands(unittest.TestCase):
    """Phase 9.6 explicit memory commands unit and integration tests."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aris_phase_9_6_test_")
        self.config = {
            "assistant_name": "ARIS",
            "system_prompt": "You are ARIS.",
            "chat_memory": True,
        }

    def _create_orchestrator(self, memory_manager=None, tts_callback=None):
        return Orchestrator(
            system_prompt="You are ARIS.",
            llm_manager=FakeLLMManager(),
            tts_enqueue_callback=tts_callback,
            state_manager=FakeStateManager(),
            memory_manager=memory_manager,
        )

    def tearDown(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    # =========================================================================
    # A. EXPLICIT SAVE ROUTING & PARSING
    # =========================================================================

    def test_explicit_save_routing(self):
        """Verify explicit save phrases route to MEMORY_REQUEST with valid parsed actions."""
        router = IntentRouter()

        cases = [
            ("Remember that my name is Aditya.", "profile", "name", "Aditya"),
            ("Remember my name is Aditya.", "profile", "name", "Aditya"),
            ("Please remember that my favorite color is blue.", "preference", "favorite_color", "blue"),
            ("Please remember my favorite genre is rock.", "preference", "favorite_genre", "rock"),
            ("Remember that I prefer rock music.", "preference", "music_preference", "rock music"),
            ("Remember that I live in Berlin.", "profile", "city", "Berlin"),
            ("Save to memory that my birthday is May 5th.", "profile", "birthday", "May 5th"),
            ("Don't forget that my favorite food is pizza.", "preference", "favorite_food", "pizza"),
            ("Remember that the wifi password is secret123.", "fact", "wifi_password", "secret123"),
        ]

        for query, exp_cat, exp_key, exp_val in cases:
            res = router.classify(query)
            self.assertEqual(res.intent, Intent.MEMORY_REQUEST, f"Failed intent for: {query}")
            self.assertEqual(len(res.actions_needed), 1)
            act = res.actions_needed[0]
            self.assertEqual(act["action"], MemoryAction.SAVE.value)
            self.assertEqual(act["category"], exp_cat, f"Mismatch cat for: {query}")
            self.assertEqual(act["key"], exp_key, f"Mismatch key for: {query}")
            self.assertEqual(act["value"], exp_val, f"Mismatch val for: {query}")
            self.assertEqual(act["status"], "valid")

    def test_unparseable_explicit_save(self):
        """Verify explicit directive with unparseable payload is caught safely."""
        router = IntentRouter()
        res = router.classify("Remember that apple banana cherry.")
        self.assertEqual(res.intent, Intent.MEMORY_REQUEST)
        act = res.actions_needed[0]
        self.assertEqual(act["action"], MemoryAction.SAVE.value)
        self.assertEqual(act["status"], "unparseable")

    # =========================================================================
    # B. NON-EXPLICIT STATEMENTS (MUST NOT CREATE MEMORY)
    # =========================================================================

    def test_non_explicit_statements_route_to_local_query(self):
        """Verify conversational facts without explicit directives do not become MEMORY_REQUEST."""
        router = IntentRouter()

        non_explicit_cases = [
            "My name is Aditya.",
            "I like rock music.",
            "My favorite color is blue.",
            "Today I went to college.",
            "I live in Berlin.",
            "I bought a new book yesterday.",
        ]

        for text in non_explicit_cases:
            res = router.classify(text)
            self.assertEqual(
                res.intent,
                Intent.GENERAL_LOCAL_QUERY,
                f"Non-explicit statement '{text}' incorrectly routed to {res.intent.value}!",
            )

    # =========================================================================
    # C. RECALL ROUTING & PARSING
    # =========================================================================

    def test_recall_routing(self):
        """Verify recall queries route to MEMORY_REQUEST with appropriate targets."""
        router = IntentRouter()

        # General recall
        res = router.classify("What do you remember about me?")
        self.assertEqual(res.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res.actions_needed[0]["action"], MemoryAction.RECALL.value)
        self.assertIsNone(res.actions_needed[0]["category"])
        self.assertIsNone(res.actions_needed[0]["key"])

        res2 = router.classify("What do you remember?")
        self.assertEqual(res2.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res2.actions_needed[0]["action"], MemoryAction.RECALL.value)

        # Category recall
        res_pref = router.classify("What do you remember about my preferences?")
        self.assertEqual(res_pref.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res_pref.actions_needed[0]["category"], "preference")
        self.assertIsNone(res_pref.actions_needed[0]["key"])

        res_prof = router.classify("Tell me what you remember about my profile.")
        self.assertEqual(res_prof.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res_prof.actions_needed[0]["category"], "profile")

        # Key recall
        res_name = router.classify("What is my name?")
        self.assertEqual(res_name.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res_name.actions_needed[0]["key"], "name")

        res_col = router.classify("What is my favorite color?")
        self.assertEqual(res_col.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res_col.actions_needed[0]["key"], "favorite_color")

    def test_recall_do_you_know_and_plural_normalization(self):
        """Phase B Priority 2: Verify 'do you know' and plural 'colors' route to MEMORY_REQUEST and normalize to favorite_color."""
        router = IntentRouter()

        cases = [
            "Do you know my favorite color?",
            "Do you know my favorite color",
            "Do you know my favorite colors?",
            "Do you know my favorite colors",
            "Do you know my favourite color?",
            "Do you remember my favorite color?",
            "Do you remember my favorite colors?",
            "What is my favorite color?",
            "What is my favorite colors?",
            "What are my favorite colors?",
            "Do you know my favorite color? Do you know my favorite color?",
        ]
        for query in cases:
            res = router.classify(query)
            self.assertEqual(res.intent, Intent.MEMORY_REQUEST, f"Failed intent for: {query}")
            self.assertEqual(res.actions_needed[0]["action"], MemoryAction.RECALL.value, f"Failed action for: {query}")
            self.assertEqual(res.actions_needed[0]["category"], "preference", f"Failed category for: {query}")
            self.assertEqual(res.actions_needed[0]["key"], "favorite_color", f"Failed key for: {query}")
            self.assertEqual(res.entity, "favorite_color", f"Failed entity for: {query}")

    # =========================================================================
    # D. FORGET ROUTING & PARSING
    # =========================================================================

    def test_forget_routing(self):
        """Verify forget commands route to MEMORY_REQUEST with target keys/values."""
        router = IntentRouter()

        res1 = router.classify("Forget my favorite color.")
        self.assertEqual(res1.intent, Intent.MEMORY_REQUEST)
        act1 = res1.actions_needed[0]
        self.assertEqual(act1["action"], MemoryAction.FORGET.value)
        self.assertEqual(act1["key"], "favorite_color")

        res2 = router.classify("Forget that my favorite color is blue.")
        self.assertEqual(res2.intent, Intent.MEMORY_REQUEST)
        act2 = res2.actions_needed[0]
        self.assertEqual(act2["action"], MemoryAction.FORGET.value)
        self.assertEqual(act2["key"], "favorite_color")
        self.assertEqual(act2["value"], "blue")

        res3 = router.classify("Forget my name.")
        self.assertEqual(res3.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res3.actions_needed[0]["key"], "name")

        res4 = router.classify("Forget that I live in Berlin.")
        self.assertEqual(res4.intent, Intent.MEMORY_REQUEST)
        self.assertEqual(res4.actions_needed[0]["key"], "city")
        self.assertEqual(res4.actions_needed[0]["value"].lower(), "berlin")

    # =========================================================================
    # E. CLEAR COMMANDS ROUTING & PARSING
    # =========================================================================

    def test_clear_routing(self):
        """Verify destructive clear-all vs conversation reset commands."""
        router = IntentRouter()

        # Long-term memory clear
        for cmd in ["Clear all my memories.", "Forget everything you remember about me.", "Delete all saved memories."]:
            res = router.classify(cmd)
            self.assertEqual(res.intent, Intent.MEMORY_REQUEST, f"Failed for {cmd}")
            self.assertEqual(res.actions_needed[0]["action"], MemoryAction.CLEAR.value)
            self.assertEqual(res.actions_needed[0]["scope"], "all_memories")

        # Conversation reset
        for cmd in ["Clear conversation.", "Reset memory.", "Wipe our conversation history."]:
            res = router.classify(cmd)
            self.assertEqual(res.intent, Intent.MEMORY_REQUEST, f"Failed for {cmd}")
            self.assertEqual(res.actions_needed[0]["action"], MemoryAction.CLEAR.value)
            self.assertEqual(res.actions_needed[0]["scope"], "conversation")

    # =========================================================================
    # F. FALSE POSITIVE / SECURITY TESTING
    # =========================================================================

    def test_false_positive_prevention(self):
        """Verify non-memory sentences containing 'remember' are not routed to MEMORY_REQUEST."""
        router = IntentRouter()

        false_positives = [
            "Do you remember this movie?",
            "Remember when we went to college?",
            "Can you remember how this works?",
            "Remember the song I asked you to play",
            "Remember to buy groceries tomorrow",
        ]

        for phrase in false_positives:
            res = router.classify(phrase)
            self.assertNotEqual(
                res.intent,
                Intent.MEMORY_REQUEST,
                f"False positive! '{phrase}' was classified as MEMORY_REQUEST!",
            )

    # =========================================================================
    # G. INTENT PRECEDENCE (MEDIA / VISION / WEB / MEMORY)
    # =========================================================================

    def test_intent_precedence(self):
        """Verify media, vision, and system commands take precedence and are not hijacked."""
        router = IntentRouter()

        # Media containing 'favorite' or 'remember'
        self.assertEqual(router.classify("Play my favorite song").intent, Intent.MEDIA_REQUEST)
        self.assertEqual(router.classify("Play the song remember the time").intent, Intent.MEDIA_REQUEST)
        self.assertEqual(router.classify("Play remember me").intent, Intent.MEDIA_REQUEST)

        # Vision
        self.assertEqual(router.classify("Describe what you see").intent, Intent.VISION_REQUEST)
        self.assertEqual(router.classify("Look at this").intent, Intent.VISION_REQUEST)

        # System
        self.assertEqual(router.classify("What time is it?").intent, Intent.SYSTEM_COMMAND)

        # General
        self.assertEqual(router.classify("What is quantum computing?").intent, Intent.GENERAL_LOCAL_QUERY)

    # =========================================================================
    # H. ORCHESTRATOR INTEGRATION & EXECUTION (MOCK MEMORY)
    # =========================================================================

    def test_orchestrator_save_recall_forget_execution(self):
        """Test full save, recall, forget, and clear execution through Orchestrator."""
        spoken_outputs = []

        def tts_callback(text):
            spoken_outputs.append(text)

        mem_manager = MemoryManager(MockMemoryStore())
        orchestrator = self._create_orchestrator(
            memory_manager=mem_manager,
            tts_callback=tts_callback,
        )

        # 1. Save Name
        orchestrator.handle_request("Remember that my name is Aditya.")
        self.assertEqual(len(spoken_outputs), 1)
        self.assertIn("Aditya", spoken_outputs[-1])
        self.assertIn("name", spoken_outputs[-1])
        # Verify stored in long-term memory
        name_entry = mem_manager.get_memory_by_key("profile", "name")
        self.assertIsNotNone(name_entry)
        self.assertEqual(name_entry.value, "Aditya")

        # 2. Save Preference
        orchestrator.handle_request("Remember that my favorite color is blue.")
        self.assertEqual(len(spoken_outputs), 2)
        self.assertIn("blue", spoken_outputs[-1])
        color_entry = mem_manager.get_memory_by_key("preference", "favorite_color")
        self.assertIsNotNone(color_entry)
        self.assertEqual(color_entry.value, "blue")

        # 3. Recall Specific Key
        orchestrator.handle_request("What is my name?")
        self.assertEqual(len(spoken_outputs), 3)
        self.assertEqual(spoken_outputs[-1], "Your name is Aditya.")

        # 4. Recall Category
        orchestrator.handle_request("What do you remember about my preferences?")
        self.assertEqual(len(spoken_outputs), 4)
        self.assertIn("blue", spoken_outputs[-1])
        self.assertIn("favorite color", spoken_outputs[-1])

        # 5. Recall All
        orchestrator.handle_request("What do you remember about me?")
        self.assertEqual(len(spoken_outputs), 5)
        self.assertIn("Aditya", spoken_outputs[-1])
        self.assertIn("blue", spoken_outputs[-1])

        # 6. Forget Specific Item
        orchestrator.handle_request("Forget my favorite color.")
        self.assertEqual(len(spoken_outputs), 6)
        self.assertIn("forgotten", spoken_outputs[-1].lower())
        self.assertIsNone(mem_manager.get_memory_by_key("preference", "favorite_color"))
        # Name should still exist
        self.assertIsNotNone(mem_manager.get_memory_by_key("profile", "name"))

        # 7. Recall Forgotten Item
        orchestrator.handle_request("What is my favorite color?")
        self.assertEqual(len(spoken_outputs), 7)
        self.assertEqual(spoken_outputs[-1], "I don't have any saved memories about that yet.")

        # 8. Clear All Memories
        orchestrator.handle_request("Clear all my memories.")
        self.assertEqual(len(spoken_outputs), 8)
        self.assertIn("cleared all your saved long-term memories", spoken_outputs[-1].lower())
        self.assertEqual(len(mem_manager.list_memories()), 0)

        # 9. Conversation Turns should NOT be deleted by clear_memories!
        self.assertGreater(len(mem_manager.get_recent_conversation()), 0)

        orchestrator.close()

    def test_recall_do_you_know_and_plural_colors_e2e(self):
        """Phase B Priority 2: Verify 'Do you know my favorite color?' and 'colors' recall value via Orchestrator."""
        spoken_outputs = []
        mem_manager = MemoryManager(MockMemoryStore())
        orchestrator = self._create_orchestrator(
            memory_manager=mem_manager,
            tts_callback=lambda text: spoken_outputs.append(text),
        )

        # Store favorite_color
        mem_manager.upsert_memory("preference", "favorite_color", "blue")

        # 1. Singular with 'Do you know'
        orchestrator.handle_request("Do you know my favorite color?")
        self.assertEqual(len(spoken_outputs), 1)
        self.assertEqual(spoken_outputs[-1], "Your favorite color is blue.")

        # 2. Plural with 'Do you know'
        orchestrator.handle_request("Do you know my favorite colors?")
        self.assertEqual(len(spoken_outputs), 2)
        self.assertEqual(spoken_outputs[-1], "Your favorite color is blue.")

        # 3. Repeated utterance
        orchestrator.handle_request("Do you know my favorite color? Do you know my favorite color?")
        self.assertEqual(len(spoken_outputs), 3)
        self.assertEqual(spoken_outputs[-1], "Your favorite color is blue.")

        orchestrator.close()

    def test_orchestrator_unparseable_save_safety(self):
        """Verify unparseable save command returns clarification and stores nothing."""
        spoken_outputs = []
        mem_manager = MemoryManager(MockMemoryStore())
        orchestrator = self._create_orchestrator(
            memory_manager=mem_manager,
            tts_callback=lambda t: spoken_outputs.append(t),
        )

        orchestrator.handle_request("Remember that random words here.")
        self.assertEqual(len(spoken_outputs), 1)
        self.assertIn("couldn't understand", spoken_outputs[0].lower())
        self.assertEqual(len(mem_manager.list_memories()), 0)
        orchestrator.close()

    def test_orchestrator_ambiguous_forget(self):
        """Verify ambiguous forget command requests clarification instead of deleting arbitrarily."""
        spoken_outputs = []
        mem_manager = MemoryManager(MockMemoryStore())
        # Store two distinct memories that share a keyword
        mem_manager.remember("preference", "favorite_rock_band", "Queen")
        mem_manager.remember("preference", "favorite_pop_band", "ABBA")

        orchestrator = self._create_orchestrator(
            memory_manager=mem_manager,
            tts_callback=lambda t: spoken_outputs.append(t),
        )

        orchestrator.handle_request("Forget about band.")
        self.assertEqual(len(spoken_outputs), 1)
        self.assertIn("multiple memories matching", spoken_outputs[0].lower())
        # Verify neither was deleted
        self.assertEqual(len(mem_manager.list_memories()), 2)
        orchestrator.close()

    # =========================================================================
    # I. UPDATE / UPSERT BEHAVIOR
    # =========================================================================

    def test_upsert_preserves_created_at_and_prevents_duplicates(self):
        """Verify saving the same category/key updates value, preserves created_at, and creates no duplicates."""
        mem_manager = MemoryManager(MockMemoryStore())
        orchestrator = self._create_orchestrator(memory_manager=mem_manager)

        # First Save
        orchestrator.handle_request("Remember that my favorite color is blue.")
        entry1 = mem_manager.get_memory_by_key("preference", "favorite_color")
        self.assertIsNotNone(entry1)
        self.assertEqual(entry1.value, "blue")
        created_at_initial = entry1.created_at

        time.sleep(0.01)

        # Update Save
        orchestrator.handle_request("Remember that my favorite color is red.")
        all_memories = mem_manager.list_memories()
        self.assertEqual(len(all_memories), 1, "Duplicate entry created instead of upsert!")

        entry2 = mem_manager.get_memory_by_key("preference", "favorite_color")
        self.assertEqual(entry2.value, "red")
        self.assertEqual(entry2.created_at, created_at_initial, "created_at timestamp was not preserved!")
        self.assertGreaterEqual(entry2.updated_at, created_at_initial)

        orchestrator.close()

    # =========================================================================
    # J. SQLITE RESTART PERSISTENCE
    # =========================================================================

    def test_sqlite_restart_persistence(self):
        """Verify explicit memories persist across full SQLite database teardown and reload."""
        db_path = os.path.join(self.test_dir, "test_persistence.db")

        # Session 1: Save memories and close
        store1 = SQLiteMemoryStore(db_path=db_path)
        mgr1 = MemoryManager(store1)
        orch1 = self._create_orchestrator(memory_manager=mgr1)
        orch1.handle_request("Remember that my name is Aditya.")
        orch1.handle_request("Remember that I live in Berlin.")
        orch1.close()

        # Session 2: Fresh instance, verify recall
        store2 = SQLiteMemoryStore(db_path=db_path)
        mgr2 = MemoryManager(store2)
        spoken_outputs = []
        orch2 = self._create_orchestrator(
            memory_manager=mgr2,
            tts_callback=lambda t: spoken_outputs.append(t),
        )

        orch2.handle_request("What is my name?")
        self.assertEqual(spoken_outputs[-1], "Your name is Aditya.")

        orch2.handle_request("Forget my name.")
        self.assertIn("forgotten", spoken_outputs[-1].lower())
        orch2.close()

        # Session 3: Verify deletion persisted
        store3 = SQLiteMemoryStore(db_path=db_path)
        mgr3 = MemoryManager(store3)
        orch3 = self._create_orchestrator(
            memory_manager=mgr3,
            tts_callback=lambda t: spoken_outputs.append(t),
        )
        orch3.handle_request("What is my name?")
        self.assertEqual(spoken_outputs[-1], "I don't have any saved memories about that yet.")

        # Berlin should still be remembered
        city_entry = mgr3.get_memory_by_key("profile", "city")
        self.assertIsNotNone(city_entry)
        self.assertEqual(city_entry.value, "Berlin")
        orch3.close()

    # =========================================================================
    # K. TTS SPEECH PURITY
    # =========================================================================

    def test_tts_speech_purity(self):
        """Ensure no SQL statements, JSON objects, internal IDs, or raw dicts reach TTS."""
        spoken_outputs = []
        mem_manager = MemoryManager(MockMemoryStore())
        orchestrator = self._create_orchestrator(
            memory_manager=mem_manager,
            tts_callback=lambda t: spoken_outputs.append(t),
        )

        queries = [
            "Remember that my name is Aditya.",
            "What do you remember about me?",
            "Forget my name.",
            "Clear all my memories.",
            "What do you remember?",
        ]

        for q in queries:
            orchestrator.handle_request(q)

        for text in spoken_outputs:
            self.assertNotIn("SELECT", text.upper())
            self.assertNotIn("INSERT", text.upper())
            self.assertNotIn("id=", text)
            self.assertNotIn("{", text)
            self.assertNotIn("}", text)
            self.assertNotIn("MemoryEntry", text)
            self.assertNotIn("None", text)

        orchestrator.close()

    # =========================================================================
    # L. PERFORMANCE OVERHEAD BENCHMARK
    # =========================================================================

    def test_classification_and_execution_performance(self):
        """Benchmark latency of deterministic memory classification and storage."""
        router = IntentRouter()
        mem_manager = MemoryManager(MockMemoryStore())
        orchestrator = self._create_orchestrator(memory_manager=mem_manager)

        # 1. Intent classification benchmark
        queries = [
            "Remember that my favorite color is blue.",
            "What do you remember about my preferences?",
            "Forget my favorite color.",
            "Clear all my memories.",
            "My name is Aditya.",
            "Play my favorite song.",
        ]
        start = time.perf_counter()
        n_iters = 500
        for _ in range(n_iters):
            for q in queries:
                router.classify(q)
        total_time = time.perf_counter() - start
        avg_class_lat_us = (total_time / (n_iters * len(queries))) * 1_000_000

        # 2. Dispatch + Execution latency
        start_exec = time.perf_counter()
        exec_iters = 100
        for i in range(exec_iters):
            orchestrator.handle_request(f"Remember that my favorite color is color_{i}.")
        exec_time = time.perf_counter() - start_exec
        avg_exec_lat_ms = (exec_time / exec_iters) * 1000

        print(f"\n" + "=" * 60)
        print("ARIS Phase 9.6 — Memory Command Performance Benchmark")
        print("=" * 60)
        print(f"  Intent classification latency: {avg_class_lat_us:8.3f} us / query")
        print(f"  End-to-end memory dispatch:    {avg_exec_lat_ms:8.3f} ms / command")
        print("=" * 60)

        # Strict performance assertions
        self.assertLess(avg_class_lat_us, 200.0, "Classification took > 200us!")
        self.assertLess(avg_exec_lat_ms, 10.0, "Execution latency took > 10ms!")

        orchestrator.close()


from core.state_manager import SoundManager as _BaseSoundManager


class _StageASilentSound(_BaseSoundManager):
    def play_sound(self, file_path): pass
    def start_thinking_sound_loop(self): pass
    def stop_thinking_sound_loop(self): pass


class _StageAFakeLLM:
    text_model = "gemma3:1b"
    vision_model = "moondream"

    def chat(self, messages, model=None, options=None):
        return "Okay."

    def chat_stream(self, messages, model=None, options=None):
        yield {"message": {"content": "Okay."}}


class TestStageAMemoryCommands(unittest.TestCase):
    """Stage A Step 2 tests: save confirmation coverage, recall/update, and failure handling."""

    def setUp(self):
        import tempfile
        from core.intent_router import IntentRouter
        from core.orchestrator import Orchestrator
        from core.state_manager import StateManager
        from memory.memory_manager import MemoryManager
        from memory.sqlite_memory import SQLiteMemoryStore

        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "stage_a_commands.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.manager = MemoryManager(self.store)
        self.router = IntentRouter()
        self.spoken = []
        self.orch = Orchestrator(
            state_manager=StateManager(_StageASilentSound()),
            llm_manager=_StageAFakeLLM(),
            system_prompt="You are ARIS.",
            intent_router=self.router,
            tts_enqueue_callback=lambda t: self.spoken.append(t),
            memory_manager=self.manager,
        )

    def tearDown(self):
        self.orch.close()
        self.tmp_dir.cleanup()

    def _say(self, text: str) -> str:
        self.spoken.clear()
        self.orch.handle_request(text)
        self.assertTrue(len(self.spoken) >= 1, f"No response spoken for: {text}")
        return self.spoken[-1]

    def test_valid_key_confirmations_updates_and_recall(self):
        cases = [
            ("Remember my name is Aditya", "Aditya"),
            ("Remember my favorite color is emerald green", "emerald green"),
            ("Remember my birthday is June 15", "June 15"),
            ("Remember my occupation is software engineer", "software engineer"),
            ("Remember my nickname is Adi", "Adi"),
            ("Remember I like jazz music", "jazz"),
            ("Remember my favorite food is masala dosa", "masala dosa"),
            ("Remember I prefer dark mode", "dark mode"),
            ("Remember my pet is Max", "Max"),
        ]
        for utterance, expected_val in cases:
            reply = self._say(utterance)
            low = reply.lower()
            self.assertNotIn("error", low, f"Unexpected error reply '{reply}' for '{utterance}'")
            self.assertIn("remember", low, f"Missing confirmation in '{reply}' for '{utterance}'")
            self.assertIn(expected_val.lower(), low, f"Missing value '{expected_val}' in '{reply}'")

        # Update existing key should produce update wording
        update_reply = self._say("Remember my occupation is systems architect")
        self.assertIn("updated", update_reply.lower())
        self.assertIn("systems architect", update_reply.lower())

        # Recall updated value
        recall_reply = self._say("What is my occupation?")
        self.assertIn("systems architect", recall_reply.lower())

    def test_custom_fallback_key_confirmation_via_memory_handler(self):
        from core.intent_router import Intent, IntentResult

        for key, cat, val in [
            ("music_preference", "preference", "ambient synth"),
            ("food_preference", "preference", "ramen"),
            ("preference", "preference", "metric units"),
            ("custom_note", "fact", "desk lamp is smart"),
        ]:
            intent_res = IntentResult(
                intent=Intent.MEMORY_REQUEST,
                confidence=1.0,
                entity=key,
                classification_method="test",
                actions_needed=[{
                    "action": "memory_save",
                    "category": cat,
                    "key": key,
                    "value": val,
                    "status": "valid",
                }],
            )
            self.spoken.clear()
            self.orch._handle_memory_request(
                text=f"remember {key} is {val}",
                intent_result=intent_res,
            )
            self.assertTrue(len(self.spoken) >= 1)
            reply = self.spoken[-1]
            self.assertIn("remember", reply.lower())
            self.assertIn(val.lower(), reply.lower())

    def test_rejected_sensitive_save_never_claims_remembered(self):
        for utterance, secret in [
            ("Remember my password is secretPassword99!", "secretPassword99!"),
            ("Remember my API key is sk-live-abcdef1234567890", "sk-live-abcdef1234567890"),
        ]:
            reply = self._say(utterance)
            low = reply.lower()
            self.assertIn("can't save passwords", low)
            self.assertNotIn("i will remember", low)
            self.assertNotIn("updated your", low)
            self.assertNotIn(secret.lower(), low)
        self.assertEqual(len(self.manager.list_memories()), 0)

    def test_write_failure_does_not_claim_saved(self):
        orig_upsert = self.manager.upsert_memory

        try:
            self.manager.upsert_memory = lambda *args, **kwargs: 0
            reply_zero = self._say("Remember my favorite color is cobalt blue")
            low_zero = reply_zero.lower()
            self.assertNotIn("i will remember", low_zero)
            self.assertNotIn("updated your", low_zero)

            def raise_io(*args, **kwargs):
                raise RuntimeError("disk full")

            self.manager.upsert_memory = raise_io
            reply_err = self._say("Remember my name is TestUser")
            low_err = reply_err.lower()
            self.assertIn("error", low_err)
            self.assertNotIn("i will remember", low_err)
        finally:
            self.manager.upsert_memory = orig_upsert


if __name__ == "__main__":
    unittest.main()
