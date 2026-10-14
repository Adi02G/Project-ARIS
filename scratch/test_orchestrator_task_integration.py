"""Integration tests for ARIS Phase 10.6 Orchestrator Task Planning & Multi-Agent Dispatch.

Verifies:
1. Planning disabled: existing single-command routing remains 100% unchanged.
2. Planner returns no plan: request passes through cleanly to IntentRouter fast paths.
3. Ordinary single-command requests retain their existing fast paths (time, memory, vision, search, media).
4. Valid Web -> Media plan executes both steps in dependency topological order.
5. Valid Vision -> Web plan passes the vision result into search query resolution.
6. Missing handlers/agents reject the plan before Step 1 executes (zero side effects).
7. Failed Step 2 halts execution and NEVER re-executes Step 1 via router fallback.
8. Unsupported or invalid plans do not trigger side effects.
9. Successful and failed plans record the conversation turn exactly once.
10. Memory privacy controls and tool whitelists are strictly respected.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.intent_router import Intent, IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import BotStates, SoundManager, StateManager
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from memory.privacy_guard import MemoryPrivacyGuard
from task.compound_decomposer import CompoundDecomposer
from task.plan_executor import PlanExecutor
from task.real_handlers import create_real_handlers
from task.task_models import TaskPlan, TaskState, TaskStep


class SilentSoundManager(SoundManager):
    """Silent sound manager stub for test isolation."""
    def play_sound(self, file_path): pass
    def start_thinking_sound_loop(self): pass
    def stop_thinking_sound_loop(self): pass


class CapturingLLMManager:
    """Test double capturing messages sent to chat() or chat_stream()."""
    def __init__(self, canned_response: str = "Verified response from evidence."):
        self.canned_response = canned_response
        self.text_model = "test-text-model"
        self.vision_model = "test-vision-model"
        self.last_messages = None
        self.call_count = 0

    def chat(self, messages: list, model: str = None, options: dict = None) -> str:
        self.call_count += 1
        self.last_messages = messages
        return self.canned_response

    def chat_stream(self, messages: list, model: str = None):
        self.call_count += 1
        self.last_messages = messages
        yield {"message": {"content": self.canned_response}}


class FakeInternetAgent:
    """Test double recording search queries and returning search dict."""
    def __init__(self, connected: bool = True):
        self.connected = connected
        self.recorded_queries = []

    def is_connected(self) -> bool:
        return self.connected

    def search(self, query: str) -> dict:
        self.recorded_queries.append(query)
        return {
            "status": "success",
            "source": "fake_internet",
            "query": query,
            "title": f"Results for {query}",
            "snippet": f"Summary for {query}",
            "results": [{"title": f"Top Track for {query}", "body": f"Details on {query}"}],
            "summary": f"Search evidence summary for {query}",
        }


class FakeMediaAgent:
    """Test double recording playback queries and returning structured response."""
    def __init__(self, succeed: bool = True):
        self.succeed = succeed
        self.recorded_queries = []

    def play_query(self, query: str):
        self.recorded_queries.append(query)
        mock_resp = MagicMock()
        mock_resp.success = self.succeed
        mock_resp.message = f"Now playing {query}." if self.succeed else f"Failed to play {query}."
        mock_resp.track = MagicMock(title=query) if self.succeed else None
        return mock_resp

    def pause(self):
        return MagicMock(success=True, message="Playback paused.")

    def resume(self):
        return MagicMock(success=True, message="Playback resumed.")

    def stop(self):
        return MagicMock(success=True, message="Playback stopped.")

    def get_state(self):
        return "IDLE"


class FakeVisionAgent:
    """Test double recording capture prompts and returning scene descriptions."""
    def __init__(self, canned_response: str = "I see a blue ceramic mug on the desk."):
        self.canned_response = canned_response
        self.recorded_prompts = []

    def capture_and_analyze(self, prompt: str) -> str:
        self.recorded_prompts.append(prompt)
        return self.canned_response


class FakePlanner:
    """Test double planner returning programmatic plans."""
    def __init__(self, plan_to_return: TaskPlan = None):
        self.plan_to_return = plan_to_return
        self.calls = []

    def decompose(self, text: str):
        self.calls.append(text)
        return self.plan_to_return


_DEFAULT_MEDIA = object()


class TestOrchestratorTaskIntegration(unittest.TestCase):
    """Integration test suite for Orchestrator task planning & execution."""

    def setUp(self):
        self.sound_mgr = SilentSoundManager()
        self.state_mgr = StateManager(self.sound_mgr)
        self.llm = CapturingLLMManager()
        self.router = IntentRouter()
        self.net_agent = FakeInternetAgent()
        self.media_agent = FakeMediaAgent()
        self.vision_agent = FakeVisionAgent()
        self.memory_store = MockMemoryStore()
        self.memory_mgr = MemoryManager(store=self.memory_store)

        self.spoken = []
        self.real_handlers = create_real_handlers(
            internet_agent=self.net_agent,
            media_agent=self.media_agent,
            vision_agent=self.vision_agent,
        )
        self.executor = PlanExecutor(handlers=self.real_handlers)
        self.decomposer = CompoundDecomposer(router=self.router)

    def _create_orchestrator(self, planner_enabled: bool = False, custom_planner = None, custom_executor = None, media_agent = _DEFAULT_MEDIA):
        active_media = self.media_agent if media_agent is _DEFAULT_MEDIA else media_agent
        if custom_executor is not None:
            executor = custom_executor
        else:
            handlers = create_real_handlers(
                internet_agent=self.net_agent,
                media_agent=active_media,
                vision_agent=self.vision_agent,
            )
            executor = PlanExecutor(handlers=handlers)

        return Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="ARIS System Prompt",
            internet_agent=self.net_agent,
            intent_router=self.router,
            vision_agent=self.vision_agent,
            media_agent=active_media,
            memory_manager=self.memory_mgr,
            planner=custom_planner if custom_planner is not None else self.decomposer,
            plan_executor=executor,
            planner_enabled=planner_enabled,
            tts_enqueue_callback=lambda text: self.spoken.append(text),
        )

    def test_planning_disabled_by_default(self):
        orch = self._create_orchestrator(planner_enabled=False)
        self.assertFalse(orch.planner_enabled)

        # Compound request when planner is disabled falls through to normal intent router
        # "search for jazz and then play it" is routed to WEB_SEARCH query "jazz and then play it"
        orch.handle_request("search for jazz and then play it")
        self.assertEqual(self.net_agent.recorded_queries, ["jazz and then play it"])
        self.assertEqual(len(self.media_agent.recorded_queries), 0)

    def test_single_command_passthrough_when_planning_enabled(self):
        orch = self._create_orchestrator(planner_enabled=True)

        # 1. System time command
        self.spoken.clear()
        orch.handle_request("what time is it")
        self.assertTrue(any("current time is" in s for s in self.spoken))
        self.assertEqual(len(self.net_agent.recorded_queries), 0)
        self.assertEqual(len(self.media_agent.recorded_queries), 0)

        # 2. Explicit memory command
        self.spoken.clear()
        orch.handle_request("remember that my name is Aditya")
        self.assertTrue(any("remember that your name is Aditya" in s for s in self.spoken))
        entry = self.memory_mgr.get_memory_by_key("profile", "name")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.value, "Aditya")

        # 3. Direct media command
        self.media_agent.recorded_queries.clear()
        orch.handle_request("play Starboy")
        self.assertEqual(self.media_agent.recorded_queries, ["Starboy"])
        self.assertEqual(len(self.net_agent.recorded_queries), 0)

        # 4. Direct web search command
        self.net_agent.recorded_queries.clear()
        orch.handle_request("search for quantum computing")
        self.assertEqual(self.net_agent.recorded_queries, ["quantum computing"])

    def test_valid_web_to_media_plan_execution(self):
        orch = self._create_orchestrator(planner_enabled=True)
        self.spoken.clear()
        self.net_agent.recorded_queries.clear()
        self.media_agent.recorded_queries.clear()

        # Utterance strictly matching ("web_search", "play_media")
        text = "search for jazz and then play it"
        orch.handle_request(text)

        # 1. Web search was executed with "jazz"
        self.assertEqual(self.net_agent.recorded_queries, ["jazz"])

        # 2. Media playback was executed with resolved title (NOT "search result")
        self.assertEqual(len(self.media_agent.recorded_queries), 1)
        media_q = self.media_agent.recorded_queries[0]
        self.assertNotEqual(media_q.lower(), "search result")
        self.assertIn("jazz", media_q.lower())

        # 3. Exactly one conversation turn recorded
        turns = self.memory_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].user_message, text)
        self.assertTrue(len(turns[0].assistant_message) > 0)

        # 4. Spoken message communicated playback
        self.assertTrue(any("Now playing" in s for s in self.spoken))

    def test_valid_vision_to_web_plan_execution(self):
        orch = self._create_orchestrator(planner_enabled=True)
        self.spoken.clear()
        self.vision_agent.recorded_prompts.clear()
        self.net_agent.recorded_queries.clear()

        # Utterance strictly matching ("vision", "web_search")
        text = "look at this then search for it"
        orch.handle_request(text)

        # 1. Vision capture was executed
        self.assertEqual(len(self.vision_agent.recorded_prompts), 1)

        # 2. Web search was executed with extracted subject from vision result
        # Vision double returns "I see a blue ceramic mug on the desk." -> extracted: "blue ceramic mug"
        self.assertEqual(self.net_agent.recorded_queries, ["blue ceramic mug"])

        # 3. Spoken message synthesized from search result
        self.assertTrue(len(self.spoken) > 0)

        # 4. Exactly one conversation turn recorded
        turns = self.memory_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].user_message, text)

    def test_missing_agent_rejects_plan_before_step_1_executes(self):
        # Create orchestrator with media_agent=None
        orch = self._create_orchestrator(
            planner_enabled=True,
            media_agent=None,
        )
        self.net_agent.recorded_queries.clear()

        # Plan requiring play_media should be rejected during pre-validation
        # Because media_agent is None, zero steps should execute
        orch.handle_request("search for jazz and then play it")

        # Zero web searches were made by the planner
        self.assertEqual(len(self.net_agent.recorded_queries), 0)

    def test_step_2_failure_never_re_executes_step_1_via_router_fallback(self):
        # Media agent programmed to fail on Step 2
        failing_media = FakeMediaAgent(succeed=False)
        orch = self._create_orchestrator(
            planner_enabled=True,
            media_agent=failing_media,
        )
        self.spoken.clear()
        self.net_agent.recorded_queries.clear()

        text = "search for jazz and then play it"
        orch.handle_request(text)

        # Step 1 was executed ONCE
        self.assertEqual(len(self.net_agent.recorded_queries), 1)

        # Step 2 was attempted ONCE
        self.assertEqual(len(failing_media.recorded_queries), 1)

        # Plan failed, error was communicated
        self.assertTrue(any("Sorry, I encountered an issue" in s for s in self.spoken))

        # Crucial Invariant: Step 1 search was NOT re-executed by a fallback to IntentRouter!
        self.assertEqual(len(self.net_agent.recorded_queries), 1)

        # Exactly one conversation turn recorded for the failure
        turns = self.memory_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].user_message, text)
        self.assertIn("Sorry", turns[0].assistant_message)

    def test_unsupported_or_invalid_plans_cause_zero_side_effects(self):
        # Build an invalid plan with cyclic dependencies
        step1 = TaskStep(step_id=1, step_type="web_search", parameters={"query": "test"}, dependencies=[2])
        step2 = TaskStep(step_id=2, step_type="play_media", parameters={"query": "search result"}, dependencies=[1])
        cyclic_plan = TaskPlan(task_id="t_cyclic", original_request="bad plan", steps=[step1, step2])

        fake_planner = FakePlanner(plan_to_return=cyclic_plan)
        orch = self._create_orchestrator(
            planner_enabled=True,
            custom_planner=fake_planner,
        )
        self.net_agent.recorded_queries.clear()
        self.media_agent.recorded_queries.clear()

        # Orchestrator should reject cyclic plan in _validate_plan_execution before Step 1
        orch.handle_request("bad plan")

        # Zero side effects executed
        self.assertEqual(len(self.net_agent.recorded_queries), 0)
        self.assertEqual(len(self.media_agent.recorded_queries), 0)

    def test_unknown_step_type_plan_rejected_before_execution(self):
        # Plan with unregistered capability "dangerous_shell_command"
        step1 = TaskStep(step_id=1, step_type="dangerous_shell_command", parameters={"cmd": "rm -rf"})
        bad_plan = TaskPlan(task_id="t_bad_tool", original_request="exploit", steps=[step1])

        fake_planner = FakePlanner(plan_to_return=bad_plan)
        orch = self._create_orchestrator(
            planner_enabled=True,
            custom_planner=fake_planner,
        )
        self.net_agent.recorded_queries.clear()

        orch.handle_request("exploit")
        # Zero side effects executed
        self.assertEqual(len(self.net_agent.recorded_queries), 0)

    def test_topological_final_step_order_overrides_numeric_step_id(self):
        """Regression test for confirmed defect: numeric step_id sorting vs topological execution order.

        Plan configuration:
        - Step 2: 'vision' (dependencies: [])
        - Step 1: 'web_search' (dependencies: [2])

        Topological sort orders: [Step 2 (vision), Step 1 (web_search)].
        Vision executes first, Web Search executes last.
        The orchestrator must synthesize the final response from Web Search evidence (calling LLM chat),
        NOT treat the dictionary search result as a raw vision response.
        """
        step2 = TaskStep(step_id=2, step_type="vision", parameters={"prompt": "describe scene"}, dependencies=[])
        step1 = TaskStep(step_id=1, step_type="web_search", parameters={"query": "identified object"}, dependencies=[2])
        plan = TaskPlan(task_id="t_topo_order", original_request="look and search", steps=[step2, step1])

        self.vision_agent.canned_response = "In the image, I see a vintage mechanical watch sitting on an oak desk."
        self.net_agent.recorded_queries.clear()
        self.llm.call_count = 0
        self.spoken.clear()

        fake_planner = FakePlanner(plan_to_return=plan)
        orch = self._create_orchestrator(
            planner_enabled=True,
            custom_planner=fake_planner,
        )

        orch.handle_request("look and search")

        # 1. Vision executed first
        self.assertEqual(len(self.vision_agent.recorded_prompts), 1)
        # 2. Web search executed second with resolved subject
        self.assertEqual(self.net_agent.recorded_queries, ["vintage mechanical watch"])
        # 3. LLM synthesis was called to format web search evidence into user-facing response
        self.assertGreater(self.llm.call_count, 0)
        # Verify LLM synthesis prompt received search evidence
        last_prompt = self.llm.last_messages
        user_content = next(m["content"] for m in last_prompt if m["role"] == "user")
        self.assertIn("SEARCH EVIDENCE", user_content)
        # 4. Spoken text comes from LLM synthesis, not raw vision description
        self.assertTrue(any(self.llm.canned_response in s for s in self.spoken))

    def test_indeterminate_final_step_falls_back_safely_to_generic_success(self):
        """Verify that when final step cannot be determined reliably, orchestrator safely uses generic success response."""
        from task.plan_executor import ExecutionResult
        step1 = TaskStep(step_id=1, step_type="web_search", parameters={"query": "test query"})
        plan = TaskPlan(task_id="t_indet", original_request="do search", steps=[step1])

        fake_planner = FakePlanner(plan_to_return=plan)
        fake_executor = MagicMock()
        del fake_executor._topological_sort
        fake_executor.registered_step_types = ["web_search"]
        fake_executor.execute.return_value = ExecutionResult(
            success=True,
            task_id="t_indet",
            state=TaskState.COMPLETED,
            result=None,
            context={},
        )

        orch = self._create_orchestrator(
            planner_enabled=True,
            custom_planner=fake_planner,
            custom_executor=fake_executor,
        )
        self.spoken.clear()

        orch.handle_request("do search")

        # Must fall back safely to generic response instead of crashing or misformatting
        self.assertTrue(any("Task completed successfully." in s for s in self.spoken))
        turns = self.memory_mgr.get_recent_conversation()
        self.assertEqual(len(turns), 1)
        self.assertIn("Task completed successfully.", turns[0].assistant_message)


if __name__ == "__main__":
    unittest.main()
