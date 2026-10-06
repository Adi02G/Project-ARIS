"""ARIS Phase 10.3 — Comprehensive Deterministic Compound Request Decomposer Test Suite.

Validates all Phase 10.3 requirements:
- Section A: Positive Golden Corpus (Search->Play, Vision->Search, Vision->Play, Search->Search)
- Section B: Negative Corpus (False-positive protection, ambiguous requests, non-sequencing 'and')
- Section C: Memory Safety (Phase 9 operations with 'then'/'and' strictly reject to None)
- Section D: Media Safety (Phase 8 controls pause/resume/stop strictly reject to None)
- Section E: Phase 4–9 Historical Compatibility Corpus (72 historical utterances -> 0 unintended plans)
- Section F: STT Normalization Variants (casing, punctuation, extra spacing, cue variants)
- Section G: Determinism (100 repetitions per representative fixture -> identical outputs)
- Section H: Router Consistency (clause-level classification agrees with IntentRouter)
- Section I: Planner Enable Gate (OFF -> None, ON -> TaskPlan)
- Section J: Plan Execution Integration (PlanExecutor executes generated TaskPlans successfully)
- Section K: Microbenchmark & Performance
"""

import os
import sys
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import Intent, IntentRouter
from task.compound_decomposer import (
    CompoundDecomposer,
    decompose_compound_request,
    is_planner_enabled,
    set_planner_enabled,
    SUPPORTED_COMPOUND_PATTERNS,
)
from task.plan_executor import PlanExecutor
from task.task_models import TaskPlan, TaskState


class TestCompoundDecomposer(unittest.TestCase):
    """Main test harness for Phase 10.3 Deterministic Compound Decomposer."""

    def setUp(self):
        self.decomposer = CompoundDecomposer()
        set_planner_enabled(False)

    def tearDown(self):
        set_planner_enabled(False)

    # =========================================================================
    # A. POSITIVE GOLDEN CORPUS
    # =========================================================================

    def test_positive_search_then_play(self):
        """Pattern 1: Search -> Play (Referential)."""
        cases = [
            ("Search for lofi hip hop then play it", "lofi hip hop", "search result"),
            ("Search for jazz radio and then play the result", "jazz radio", "search result"),
            ("Search the web for queen tracks after that play the song", "queen tracks", "search result"),
            ("Search online for beethoven once that's done play it", "beethoven", "search result"),
            ("search for jazz then play it", "jazz", "search result"),
            ("search for jazz then play the result", "jazz", "search result"),
        ]

        for query, exp_q1, exp_q2 in cases:
            plan = self.decomposer.decompose(query)
            self.assertIsNotNone(plan, f"Failed to decompose positive query: '{query}'")
            self.assertEqual(len(plan.steps), 2, f"Expected exactly 2 steps for: '{query}'")
            self.assertEqual(plan.state, TaskState.PENDING)

            # Step 1: web_search
            s1 = plan.steps[0]
            self.assertEqual(s1.step_id, 1)
            self.assertEqual(s1.step_type, "web_search")
            self.assertEqual(s1.dependencies, [])
            self.assertIn(exp_q1.lower(), s1.parameters.get("query", "").lower())

            # Step 2: play_media
            s2 = plan.steps[1]
            self.assertEqual(s2.step_id, 2)
            self.assertEqual(s2.step_type, "play_media")
            self.assertEqual(s2.dependencies, [1])
            self.assertEqual(s2.parameters.get("selection"), "first")
            self.assertIn(exp_q2.lower(), s2.parameters.get("query", "").lower())

            # TaskPlan validation check
            plan.validate()

    def test_positive_vision_then_search(self):
        """Pattern 2: Vision -> Search (Referential)."""
        cases = [
            ("Look at this then search for it", "look at this", "identified object"),
            ("look at this then search for it", "look at this", "identified object"),
            ("Look at this and then search the web for it", "look at this", "identified object"),
            ("Take a picture after that search online for it", "take a picture", "identified object"),
            ("Describe what you see once that's done search for it", "describe what you see", "identified object"),
            ("What do you see then search for the object", "what do you see", "identified object"),
        ]

        for query, exp_prompt, exp_search_q in cases:
            plan = self.decomposer.decompose(query)
            self.assertIsNotNone(plan, f"Failed to decompose positive query: '{query}'")
            self.assertEqual(len(plan.steps), 2)

            # Step 1: vision
            s1 = plan.steps[0]
            self.assertEqual(s1.step_id, 1)
            self.assertEqual(s1.step_type, "vision")
            self.assertEqual(s1.dependencies, [])
            self.assertIn(exp_prompt.lower(), s1.parameters.get("prompt", "").lower())

            # Step 2: web_search
            s2 = plan.steps[1]
            self.assertEqual(s2.step_id, 2)
            self.assertEqual(s2.step_type, "web_search")
            self.assertEqual(s2.dependencies, [1])
            self.assertEqual(s2.parameters.get("selection"), "first")
            self.assertEqual(s2.parameters.get("query"), exp_search_q)

            plan.validate()

    def test_referential_boundary_permanent_fixtures(self):
        """Permanent positive and negative regression tests for referential boundaries."""
        # 1. Negative boundary fixtures: MUST return None
        negatives = [
            "search for jazz then play that song by Miles Davis",
            "look at this then search for this recipe",
            "search for rock then play the song Thunderstruck",
        ]
        for query in negatives:
            self.assertIsNone(
                self.decomposer.decompose(query),
                f"Negative regression failed: '{query}' should return None",
            )

        # 2. Positive boundary fixtures: MUST produce valid TaskPlans
        # Fixture 1: "search for jazz then play it"
        p1 = self.decomposer.decompose("search for jazz then play it")
        self.assertIsNotNone(p1, "Decomposition failed for 'search for jazz then play it'")
        self.assertEqual(len(p1.steps), 2)
        self.assertEqual(p1.steps[0].step_type, "web_search")
        self.assertEqual(p1.steps[0].parameters.get("query"), "jazz")
        self.assertEqual(p1.steps[0].dependencies, [])
        self.assertEqual(p1.steps[1].step_type, "play_media")
        self.assertEqual(p1.steps[1].parameters.get("query"), "search result")
        self.assertEqual(p1.steps[1].parameters.get("selection"), "first")
        self.assertEqual(p1.steps[1].dependencies, [1])
        p1.validate()

        # Fixture 2: "search for jazz then play the result"
        p2 = self.decomposer.decompose("search for jazz then play the result")
        self.assertIsNotNone(p2, "Decomposition failed for 'search for jazz then play the result'")
        self.assertEqual(len(p2.steps), 2)
        self.assertEqual(p2.steps[0].step_type, "web_search")
        self.assertEqual(p2.steps[0].parameters.get("query"), "jazz")
        self.assertEqual(p2.steps[0].dependencies, [])
        self.assertEqual(p2.steps[1].step_type, "play_media")
        self.assertEqual(p2.steps[1].parameters.get("query"), "search result")
        self.assertEqual(p2.steps[1].parameters.get("selection"), "first")
        self.assertEqual(p2.steps[1].dependencies, [1])
        p2.validate()

        # Fixture 3: "look at this then search for it"
        p3 = self.decomposer.decompose("look at this then search for it")
        self.assertIsNotNone(p3, "Decomposition failed for 'look at this then search for it'")
        self.assertEqual(len(p3.steps), 2)
        self.assertEqual(p3.steps[0].step_type, "vision")
        self.assertEqual(p3.steps[0].parameters.get("prompt"), "look at this")
        self.assertEqual(p3.steps[0].dependencies, [])
        self.assertEqual(p3.steps[1].step_type, "web_search")
        self.assertEqual(p3.steps[1].parameters.get("query"), "identified object")
        self.assertEqual(p3.steps[1].parameters.get("selection"), "first")
        self.assertEqual(p3.steps[1].dependencies, [1])
        p3.validate()

    # =========================================================================
    # B. NEGATIVE CORPUS (FALSE-POSITIVE GUARDS)
    # =========================================================================

    def test_negative_corpus_false_positive_prevention(self):
        """Verify strict false-positive prevention returns None for ambiguous requests."""
        negatives = [
            # Conjunction without sequencing
            "Play salt and pepper",
            "What's black and white?",
            "Search for rock and roll history",
            "Play music and pause",
            "Pause and resume the music",
            "Stop the music and pause",
            "Stop the music and remember that I like jazz",
            "Stop the music and play another song",
            # Normal language containing sequencing words
            "I was young back then",
            "Now and then I read books",
            "Back then everything was different",
            "Until then we should wait",
            "Since then nothing changed",
            # One side is descriptive / not an action
            "Search for cats then they are cute",
            "Cats are cute then search for dogs",
            "Look at this then it is blue",
            "It is raining then search for weather",
            # More than two actions (> 2 steps)
            "Search for lofi then play it then sleep",
            "Look at this then search for it and then play music",
            "Search for X then search for Y then search for Z",
            # Single requests (no sequencing cue)
            "Play Starboy",
            "Search for weather in Tokyo",
            "What do you see?",
            "Describe the image",
            "What time is it?",
            "Who is the president of France?",
            # Empty / Malformed
            "",
            "   ",
            "then",
            "and then",
            "search for cats then",
            "then play music",
            # Independent commands without result dependencies (NOT a valid plan)
            "Search for rock music then play bohemian rhapsody",
            "Look at this then search for pizza",
            "Take a picture and then search for dogs",
            "Look at this then play music",
            "Take a picture and then play a song about it",
            "Look at this after that play the track",
            "What is in front of me then play lofi beats",
            "Search for quantum computing then search for neural networks",
            "Search the web for python and then search for rust",
            "Search online for mars after that search for jupiter",
            "Search for cats then search for dogs",
            # Non-referential / specific named targets (MUST return None)
            "search for jazz then play that song by Miles Davis",
            "look at this then search for this recipe",
            "search for rock then play the song Thunderstruck",
        ]

        for query in negatives:
            plan = self.decomposer.decompose(query)
            self.assertIsNone(
                plan,
                f"Negative test failed: query '{query}' was incorrectly decomposed into a plan!",
            )

    # =========================================================================
    # C. MEMORY SAFETY (PHASE 9 PERSISTENCE SAFETY)
    # =========================================================================

    def test_memory_safety_directives_rejected(self):
        """Verify Phase 9 memory commands with 'then'/'and' are never turned into planner workflows."""
        memory_queries = [
            "Remember that I like jazz then play music",
            "Play music then remember that I like jazz",
            "Remember that my name is Aditya then search the web",
            "Search the web then remember my name is Aditya",
            "Forget my favorite color and then play music",
            "Play music and then forget my favorite color",
            "Clear all saved memories after that search for jazz",
            "What do you remember about me then play music",
            "Tell me what you remember then look at this",
            "Who am I then search for my profile",
            "Reset memory once that's done play music",
            "Save to memory that I like tea then search for tea",
        ]

        for query in memory_queries:
            plan = self.decomposer.decompose(query)
            self.assertIsNone(
                plan,
                f"Memory safety violation: query '{query}' was decomposed into a TaskPlan!",
            )

    # =========================================================================
    # D. MEDIA SAFETY (PHASE 8 CONTROLS PRESERVATION)
    # =========================================================================

    def test_media_safety_controls_rejected(self):
        """Verify Phase 8 playback controls (pause, resume, stop) are never decomposed."""
        media_control_queries = [
            "Play music then pause",
            "Pause the music then resume",
            "Pause music then search for rock",
            "Search for rock then resume the music",
            "Stop the music then look at this",
            "Look at this then stop the music",
            "Play music then stop",
            "Pause then play music",
            "Resume music then search for lofi",
            "Stop playback then play jazz",
        ]

        for query in media_control_queries:
            plan = self.decomposer.decompose(query)
            self.assertIsNone(
                plan,
                f"Media safety violation: query '{query}' was decomposed into a TaskPlan!",
            )

    # =========================================================================
    # E. PHASE 4–9 HISTORICAL COMPATIBILITY CORPUS
    # =========================================================================

    def test_historical_compatibility_corpus(self):
        """Verify that genuine historical test utterances from Phases 4–9 are not converted into plans."""
        historical_corpus = [
            # From scratch/test_orchestrator_pipeline.py (7 queries)
            "What is 25 times 5?",
            "What is a binary tree?",
            "What is the current weather in Bangalore?",
            "Who is the chief minister of Karnataka?",
            "What is the current bit coin price?",
            "What is the dollar price at present? What is the dollar equal to Indian rupees nowadays?",
            "What is 2 plus 2 and who is the chief minister of Karnataka with tell me the what is the weather of today with time.",
            # From scratch/test_voice_media_commands.py (4 queries)
            "play Starboy",
            "pause music",
            "resume music",
            "stop music",
            # From scratch/test_phase7_8_validation.py (4 queries)
            "What do you see?",
            "What is in front of me?",
            "Describe what you can see.",
            "Read the text in front of me.",
            # From scratch/test_memory_commands.py (33 queries)
            "Remember that my name is Aditya.",
            "Remember my name is Aditya.",
            "Please remember that my favorite color is blue.",
            "Please remember my favorite genre is rock.",
            "Remember that I prefer rock music.",
            "Remember that I live in Berlin.",
            "Save to memory that my birthday is May 5th.",
            "Don't forget that my favorite food is pizza.",
            "Remember that the wifi password is secret123.",
            "Remember that apple banana cherry.",
            "My name is Aditya.",
            "I like rock music.",
            "My favorite color is blue.",
            "Today I went to college.",
            "I live in Berlin.",
            "I bought a new book yesterday.",
            "What do you remember about me?",
            "What do you remember?",
            "What do you remember about my preferences?",
            "Tell me what you remember about my profile.",
            "What is my name?",
            "What is my favorite color?",
            "Forget my favorite color.",
            "Forget that my favorite color is blue.",
            "Forget that I live in Berlin.",
            "Forget that I prefer rock music.",
            "Forget about my vacation plans.",
            "Delete the memory about secret123.",
            "Clear all my saved memories.",
            "Forget everything you remember about me.",
            "Delete all saved memories.",
            "Clear my memories.",
            "Clear the conversation memory.",
            # From scratch/test_fact_extraction.py (20 queries)
            "I am called Aditya.",
            "I live in Bangalore.",
            "My home city is Bangalore.",
            "I live in India.",
            "My country is India.",
            "I study at RV College of Engineering.",
            "I work as a software engineer.",
            "My occupation is software engineer.",
            "My favorite color is dark blue.",
            "My favorite food is masala dosa.",
            "I love rock music.",
            "My favorite music genre is rock.",
            "Maybe I might move to Germany next year.",
            "I might like jazz music.",
            "Tomorrow I will go to the market.",
            "My friend Rahul lives in Mumbai.",
            "Where do you live?",
            "What is the capital of France?",
            "The weather is very nice today.",
            # From scratch/test_memory_privacy.py (4 queries)
            "Remember my password is pass123",
            "Remember my credit card is 1234-5678",
            "Remember my token is abcd",
            "My api key is 12345",
        ]

        unintended_plans = []
        for utterance in historical_corpus:
            plan = self.decomposer.decompose(utterance)
            if plan is not None:
                unintended_plans.append((utterance, plan))

        self.assertEqual(
            len(unintended_plans),
            0,
            f"Precedence failure! {len(unintended_plans)} historical queries converted to TaskPlans: {unintended_plans}",
        )
        print(
            f"\n[HISTORICAL COMPATIBILITY] Tested {len(historical_corpus)} historical utterances across Phases 4–9. "
            f"Unintended TaskPlans: {len(unintended_plans)} (PASS)"
        )

    # =========================================================================
    # F. STT NORMALIZATION VARIANTS
    # =========================================================================

    def test_stt_normalization_variants(self):
        """Verify harmless casing, punctuation, extra spacing, and cue variations decompose identically."""
        variants = [
            "Search for lofi then play it",
            "SEARCH FOR LOFI THEN PLAY IT",
            "search for lofi, and then play it.",
            "   Search   for   lofi    after that    play it   ",
            "Search for lofi once that's done play it!",
        ]

        plans = []
        for v in variants:
            plan = self.decomposer.decompose(v)
            self.assertIsNotNone(plan, f"Failed variant: '{v}'")
            self.assertEqual(len(plan.steps), 2)
            self.assertEqual(plan.steps[0].step_type, "web_search")
            self.assertEqual(plan.steps[1].step_type, "play_media")
            plans.append(plan)

        # Confirm step types and dependency structures are identical
        for p in plans:
            self.assertEqual(p.steps[0].step_type, "web_search")
            self.assertEqual(p.steps[1].step_type, "play_media")
            self.assertEqual(p.steps[1].dependencies, [1])

    # =========================================================================
    # G. DETERMINISM (100 REPETITIONS)
    # =========================================================================

    def test_determinism_100_repetitions(self):
        """Verify 100 consecutive executions produce strictly identical plans without randomness."""
        test_positive = "Search for lofi hip hop then play it"
        baseline_plan = self.decomposer.decompose(test_positive)
        self.assertIsNotNone(baseline_plan)
        baseline_dict = baseline_plan.to_dict()

        for i in range(100):
            rep_plan = self.decomposer.decompose(test_positive)
            self.assertIsNotNone(rep_plan)
            self.assertEqual(rep_plan.to_dict(), baseline_dict, f"Divergence on iteration {i}")

        # Also test 100 repetitions of representative negative
        test_negative = "Play salt and pepper"
        for i in range(100):
            rep_neg = self.decomposer.decompose(test_negative)
            self.assertIsNone(rep_neg, f"Divergence on negative iteration {i}")

    # =========================================================================
    # H. ROUTER CONSISTENCY
    # =========================================================================

    def test_router_consistency_across_clauses(self):
        """Verify that decomposer's step types agree with IntentRouter's independent classification."""
        router = IntentRouter()

        cases = [
            ("Search for lofi hip hop then play it", "search for lofi hip hop", Intent.WEB_SEARCH, "play it", Intent.MEDIA_REQUEST),
            ("Look at this and then search for it", "look at this", Intent.VISION_REQUEST, "search for it", Intent.WEB_SEARCH),
        ]

        for compound_query, c1, exp_int1, c2, exp_int2 in cases:
            # 1. Independent router check on clauses
            r1 = router.classify(c1)
            r2 = router.classify(c2)
            self.assertEqual(r1.intent, exp_int1, f"Clause 1 mismatch for: '{c1}'")
            self.assertEqual(r2.intent, exp_int2, f"Clause 2 mismatch for: '{c2}'")

            # 2. Decomposer check on full compound query
            plan = self.decomposer.decompose(compound_query)
            self.assertIsNotNone(plan)

            # 3. Agreement check
            step_to_intent = {
                "web_search": Intent.WEB_SEARCH,
                "play_media": Intent.MEDIA_REQUEST,
                "vision": Intent.VISION_REQUEST,
            }
            self.assertEqual(step_to_intent[plan.steps[0].step_type], exp_int1)
            self.assertEqual(step_to_intent[plan.steps[1].step_type], exp_int2)

    # =========================================================================
    # I. PLANNER ENABLE GATE
    # =========================================================================

    def test_planner_enable_gate(self):
        """Verify planner.enabled flag controls decomposer activation."""
        query = "Search for lofi then play it"

        # By default: OFF
        set_planner_enabled(False)
        self.assertFalse(is_planner_enabled())
        gated_plan_off = decompose_compound_request(query, check_enabled=True)
        self.assertIsNone(gated_plan_off, "Expected None when planner.enabled is OFF")

        # Explicitly enabled: ON
        set_planner_enabled(True)
        self.assertTrue(is_planner_enabled())
        gated_plan_on = decompose_compound_request(query, check_enabled=True)
        self.assertIsNotNone(gated_plan_on, "Expected TaskPlan when planner.enabled is ON")
        self.assertEqual(len(gated_plan_on.steps), 2)

    # =========================================================================
    # J. PLAN EXECUTOR INTEGRATION
    # =========================================================================

    def test_plan_executor_runs_decomposed_plans(self):
        """Verify that PlanExecutor seamlessly executes TaskPlans generated by the decomposer."""
        executor = PlanExecutor()

        cases = [
            "Search for lofi then play it",
            "Look at this and then search for it",
        ]

        for query in cases:
            plan = self.decomposer.decompose(query)
            self.assertIsNotNone(plan)
            res = executor.execute(plan)
            self.assertTrue(res.success, f"Plan execution failed for: '{query}', error: {res.error}")
            self.assertEqual(res.state, TaskState.COMPLETED)
            self.assertEqual(len(res.context), 2)
            self.assertIsNotNone(res.result)

    # =========================================================================
    # K. MICROBENCHMARK & PERFORMANCE
    # =========================================================================

    def test_microbenchmark_performance(self):
        """Benchmark decomposition latency over 1,000 iterations."""
        query = "Search for lofi hip hop then play it"

        # Warm up
        for _ in range(50):
            self.decomposer.decompose(query)

        iterations = 1000
        t0 = time.perf_counter()
        for _ in range(iterations):
            self.decomposer.decompose(query)
        elapsed = time.perf_counter() - t0

        avg_ms = (elapsed / iterations) * 1000.0
        print(f"\n[PERFORMANCE] Decomposer latency: {avg_ms:.3f} ms / query ({iterations} iterations)")
        self.assertLess(avg_ms, 2.0, f"Decomposer latency too high: {avg_ms:.3f} ms (expected <2 ms)")


if __name__ == "__main__":
    unittest.main()
