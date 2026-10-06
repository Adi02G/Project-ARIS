"""ARIS Phase 10.2 — Scripted Planner Implementation.

Provides deterministic, predefined TaskPlans for testing and validation without LLM reasoning.
"""

from typing import Callable, Dict, Optional
import uuid

from task.planner_interface import PlannerInterface
from task.task_models import TaskPlan, TaskStep, TaskState


class ScriptedPlanner(PlannerInterface):
    """Deterministic planner that maps predetermined fixture keys to TaskPlan instances.

    Used for testing the execution engine, dependency resolution, validation,
    and state transitions without LLM overhead or uncertainty.
    """

    def __init__(self, custom_fixtures: Optional[Dict[str, Callable[[], TaskPlan]]] = None):
        """Initialize ScriptedPlanner with standard fixtures and optional custom fixtures."""
        self._fixtures: Dict[str, Callable[[str], TaskPlan]] = {}
        self._register_default_fixtures()

        if custom_fixtures:
            for key, factory in custom_fixtures.items():
                self.register_fixture(key, lambda req, f=factory: f())

    def register_fixture(self, key_or_request: str, factory: Callable[[str], TaskPlan]) -> None:
        """Register a fixture factory for a specific key or request string."""
        self._fixtures[key_or_request.strip().lower()] = factory

    def plan(self, user_request: str) -> TaskPlan:
        """Formulate a deterministic TaskPlan matching the user request fixture.

        Args:
            user_request: Exact fixture key or request string.

        Returns:
            TaskPlan: Constructed plan fixture.

        Raises:
            ValueError: If user_request does not match any registered fixture.
        """
        if not user_request or not isinstance(user_request, str):
            raise ValueError("user_request must be a non-empty string")

        norm = user_request.strip().lower()
        factory = self._fixtures.get(norm)
        if not factory:
            raise ValueError(f"ScriptedPlanner has no registered fixture matching: '{user_request}'")

        return factory(user_request)

    def _register_default_fixtures(self) -> None:
        """Register default testing fixtures."""

        # 1. Single Step Success
        def _single_step(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"query": "python asyncio"},
                    )
                ],
            )

        self._fixtures["single_step"] = _single_step
        self._fixtures["test single step"] = _single_step

        # 2. Two-Step Dependent Success
        def _two_step_dependent(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"query": "lofi hip hop radio"},
                    ),
                    TaskStep(
                        step_id=2,
                        step_type="play_media",
                        parameters={"query": "lofi stream"},
                        dependencies=[1],
                    ),
                ],
            )

        self._fixtures["two_step_dependent"] = _two_step_dependent
        self._fixtures["test web media flow"] = _two_step_dependent

        # 3. Three-Step Chain Success
        def _three_step_chain(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="vision",
                        parameters={"prompt": "Identify book on desk"},
                    ),
                    TaskStep(
                        step_id=2,
                        step_type="web_search",
                        parameters={"query": "search author of book"},
                        dependencies=[1],
                    ),
                    TaskStep(
                        step_id=3,
                        step_type="play_media",
                        parameters={"query": "author interview audio"},
                        dependencies=[2],
                    ),
                ],
            )

        self._fixtures["three_step_chain"] = _three_step_chain
        self._fixtures["test vision search media"] = _three_step_chain

        # 4. Independent Steps (Parallel conceptually, sequential execution)
        def _independent_steps(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"query": "weather in London"},
                    ),
                    TaskStep(
                        step_id=2,
                        step_type="vision",
                        parameters={"prompt": "Describe room"},
                        dependencies=[],
                    ),
                ],
            )

        self._fixtures["independent_steps"] = _independent_steps
        self._fixtures["test independent steps"] = _independent_steps

        # 5. Immediate Failure Step
        def _failing_step(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="fail_action",
                        parameters={},
                    )
                ],
            )

        self._fixtures["failing_step"] = _failing_step
        self._fixtures["test failing plan"] = _failing_step

        # 6. Mid-Plan Failure (Step 1 succeeds, Step 2 fails, Step 3 aborted)
        def _mid_plan_failure(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"query": "initial search"},
                    ),
                    TaskStep(
                        step_id=2,
                        step_type="fail_action",
                        parameters={},
                        dependencies=[1],
                    ),
                    TaskStep(
                        step_id=3,
                        step_type="play_media",
                        parameters={"query": "background audio"},
                        dependencies=[2],
                    ),
                ],
            )

        self._fixtures["mid_plan_failure"] = _mid_plan_failure
        self._fixtures["test mid plan failure"] = _mid_plan_failure

        # 7. Unknown Step Type
        def _unknown_step_type(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="nonexistent_capability",
                        parameters={"foo": "bar"},
                    )
                ],
            )

        self._fixtures["unknown_step_type"] = _unknown_step_type
        self._fixtures["test unknown step"] = _unknown_step_type

        # 8. Empty Plan (Invalid)
        def _empty_plan(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[],
            )

        self._fixtures["empty_plan"] = _empty_plan
        self._fixtures["test empty plan"] = _empty_plan

        # 9. Too Many Steps (Exceeds MAX_STEPS = 4, Invalid)
        def _too_many_steps(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(step_id=1, step_type="web_search", parameters={"q": "1"}),
                    TaskStep(step_id=2, step_type="web_search", parameters={"q": "2"}),
                    TaskStep(step_id=3, step_type="web_search", parameters={"q": "3"}),
                    TaskStep(step_id=4, step_type="web_search", parameters={"q": "4"}),
                    TaskStep(step_id=5, step_type="web_search", parameters={"q": "5"}),
                ],
            )

        self._fixtures["too_many_steps"] = _too_many_steps
        self._fixtures["test too many steps"] = _too_many_steps

        # 10. Missing Dependency (Invalid)
        def _missing_dependency(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"q": "test"},
                        dependencies=[99],
                    )
                ],
            )

        self._fixtures["missing_dependency"] = _missing_dependency
        self._fixtures["test missing dependency"] = _missing_dependency

        # 11. Self Dependency (Invalid)
        def _self_dependency(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"q": "test"},
                        dependencies=[1],
                    )
                ],
            )

        self._fixtures["self_dependency"] = _self_dependency
        self._fixtures["test self dependency"] = _self_dependency

        # 12. Cyclic Dependency (Invalid)
        def _cyclic_dependency(req: str) -> TaskPlan:
            return TaskPlan(
                task_id=f"task_{uuid.uuid4().hex[:8]}",
                original_request=req,
                steps=[
                    TaskStep(
                        step_id=1,
                        step_type="web_search",
                        parameters={"q": "step 1"},
                        dependencies=[2],
                    ),
                    TaskStep(
                        step_id=2,
                        step_type="play_media",
                        parameters={"q": "step 2"},
                        dependencies=[1],
                    ),
                ],
            )

        self._fixtures["cyclic_dependency"] = _cyclic_dependency
        self._fixtures["test cyclic dependency"] = _cyclic_dependency
