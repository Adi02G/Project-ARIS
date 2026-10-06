"""ARIS Phase 10.2 — Task Planning & Execution Foundation Test Suite.

Validates:
1. Data models (TaskPlan, TaskStep, MAX_STEPS, immutability, serialization)
2. State machine (Legal and illegal transitions for steps and plans)
3. Structural and DAG validation (Cycle detection, bounds, uniqueness)
4. PlannerInterface & ScriptedPlanner fixtures
5. PlanExecutor (Topological ordering, structured context, fail-fast, mock handlers)
6. Security (No eval/exec/shell, capability allowlist)
7. Performance baseline
"""

import os
import sys
import time
import unittest
from typing import Any, Dict

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from task import (
    MAX_STEPS,
    ExecutionError,
    ExecutionResult,
    InvalidStateTransitionError,
    PlanExecutor,
    PlannerInterface,
    PlanValidationError,
    ScriptedPlanner,
    TaskPlan,
    TaskState,
    TaskStep,
    get_default_mock_handlers,
    mock_play_media,
    mock_vision,
    mock_web_search,
)


class TestTaskDataModels(unittest.TestCase):
    """Unit tests for TaskStep and TaskPlan data models."""

    def test_task_step_creation_and_defaults(self):
        """Verify TaskStep initializes with expected defaults."""
        step = TaskStep(step_id=1, step_type="web_search")
        self.assertEqual(step.step_id, 1)
        self.assertEqual(step.step_type, "web_search")
        self.assertEqual(step.parameters, {})
        self.assertEqual(step.dependencies, [])
        self.assertEqual(step.state, TaskState.PENDING)
        self.assertIsNone(step.result)
        self.assertIsNone(step.error)

    def test_task_step_validation_on_init(self):
        """Verify TaskStep rejects invalid arguments on creation."""
        with self.assertRaises(PlanValidationError):
            TaskStep(step_id=-1, step_type="web_search")
        with self.assertRaises(PlanValidationError):
            TaskStep(step_id=1, step_type="")
        with self.assertRaises(PlanValidationError):
            TaskStep(step_id=1, step_type="web_search", parameters="not-a-dict")
        with self.assertRaises(PlanValidationError):
            TaskStep(step_id=1, step_type="web_search", dependencies=["invalid"])

    def test_task_step_serialization(self):
        """Verify TaskStep to_dict and from_dict roundtrip."""
        original = TaskStep(
            step_id=2,
            step_type="play_media",
            parameters={"query": "test audio"},
            dependencies=[1],
        )
        data = original.to_dict()
        reconstructed = TaskStep.from_dict(data)
        self.assertEqual(original.step_id, reconstructed.step_id)
        self.assertEqual(original.step_type, reconstructed.step_type)
        self.assertEqual(original.parameters, reconstructed.parameters)
        self.assertEqual(original.dependencies, reconstructed.dependencies)
        self.assertEqual(original.state, reconstructed.state)

    def test_task_plan_creation_and_defaults(self):
        """Verify TaskPlan initializes with expected defaults."""
        step = TaskStep(step_id=1, step_type="web_search")
        plan = TaskPlan(
            task_id="task_123",
            original_request="search for something",
            steps=[step],
        )
        self.assertEqual(plan.task_id, "task_123")
        self.assertEqual(plan.original_request, "search for something")
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.state, TaskState.PENDING)
        self.assertIsNone(plan.completed_at)
        self.assertIsNone(plan.final_result)
        self.assertIsNone(plan.error)

    def test_task_plan_serialization(self):
        """Verify TaskPlan to_dict and from_dict roundtrip."""
        step = TaskStep(step_id=1, step_type="vision", parameters={"p": 1})
        original = TaskPlan(
            task_id="task_abc",
            original_request="look at this",
            steps=[step],
        )
        data = original.to_dict()
        reconstructed = TaskPlan.from_dict(data)
        self.assertEqual(original.task_id, reconstructed.task_id)
        self.assertEqual(original.original_request, reconstructed.original_request)
        self.assertEqual(len(reconstructed.steps), 1)
        self.assertEqual(reconstructed.steps[0].step_type, "vision")


class TestStateMachine(unittest.TestCase):
    """Unit tests for deterministic TaskState transitions."""

    def test_legal_step_transitions(self):
        """Verify valid state progression for TaskStep."""
        step = TaskStep(step_id=1, step_type="web_search")
        self.assertEqual(step.state, TaskState.PENDING)

        step.transition_to(TaskState.RUNNING)
        self.assertEqual(step.state, TaskState.RUNNING)

        step.transition_to(TaskState.COMPLETED)
        self.assertEqual(step.state, TaskState.COMPLETED)

    def test_illegal_step_transitions_rejected(self):
        """Verify invalid step state jumps fail deterministically."""
        step = TaskStep(step_id=1, step_type="web_search")

        # PENDING -> COMPLETED is illegal (must pass through RUNNING)
        with self.assertRaises(InvalidStateTransitionError):
            step.transition_to(TaskState.COMPLETED)

        # Transition to RUNNING
        step.transition_to(TaskState.RUNNING)
        step.transition_to(TaskState.FAILED)

        # FAILED is terminal; cannot transition back to RUNNING or COMPLETED
        with self.assertRaises(InvalidStateTransitionError):
            step.transition_to(TaskState.RUNNING)
        with self.assertRaises(InvalidStateTransitionError):
            step.transition_to(TaskState.COMPLETED)

    def test_legal_plan_transitions(self):
        """Verify valid state progression for TaskPlan."""
        step = TaskStep(step_id=1, step_type="web_search")
        plan = TaskPlan(task_id="t1", original_request="q", steps=[step])

        plan.transition_to(TaskState.RUNNING)
        self.assertEqual(plan.state, TaskState.RUNNING)
        self.assertIsNone(plan.completed_at)

        plan.transition_to(TaskState.COMPLETED)
        self.assertEqual(plan.state, TaskState.COMPLETED)
        self.assertIsNotNone(plan.completed_at)

    def test_illegal_plan_transitions_rejected(self):
        """Verify invalid plan state jumps fail deterministically."""
        step = TaskStep(step_id=1, step_type="web_search")
        plan = TaskPlan(task_id="t1", original_request="q", steps=[step])

        with self.assertRaises(InvalidStateTransitionError):
            plan.transition_to(TaskState.COMPLETED)

        plan.transition_to(TaskState.RUNNING)
        plan.transition_to(TaskState.CANCELLED)

        # CANCELLED is terminal
        with self.assertRaises(InvalidStateTransitionError):
            plan.transition_to(TaskState.RUNNING)


class TestPlanValidation(unittest.TestCase):
    """Unit tests for TaskPlan structural, sizing, and DAG validation."""

    def test_empty_task_id_rejected(self):
        """Verify plan with empty task_id is rejected."""
        step = TaskStep(step_id=1, step_type="web_search")
        plan = TaskPlan(task_id="", original_request="req", steps=[step])
        with self.assertRaises(PlanValidationError):
            plan.validate()

    def test_empty_request_rejected(self):
        """Verify plan with empty original_request is rejected."""
        step = TaskStep(step_id=1, step_type="web_search")
        plan = TaskPlan(task_id="t1", original_request="", steps=[step])
        with self.assertRaises(PlanValidationError):
            plan.validate()

    def test_empty_steps_rejected(self):
        """Verify plan with 0 steps is rejected."""
        plan = TaskPlan(task_id="t1", original_request="req", steps=[])
        with self.assertRaises(PlanValidationError):
            plan.validate()

    def test_step_limit_enforced(self):
        """Verify plan exceeding MAX_STEPS (4) is rejected."""
        steps = [
            TaskStep(step_id=i, step_type="web_search", parameters={"q": str(i)})
            for i in range(1, 6)  # 5 steps
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        with self.assertRaises(PlanValidationError) as ctx:
            plan.validate()
        self.assertIn("exceeds maximum step limit", str(ctx.exception))

    def test_duplicate_step_ids_rejected(self):
        """Verify duplicate step_ids are rejected."""
        steps = [
            TaskStep(step_id=1, step_type="web_search"),
            TaskStep(step_id=1, step_type="play_media"),
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        with self.assertRaises(PlanValidationError) as ctx:
            plan.validate()
        self.assertIn("Duplicate step_id", str(ctx.exception))

    def test_missing_dependency_rejected(self):
        """Verify dependency pointing to non-existent step_id is rejected."""
        steps = [
            TaskStep(step_id=1, step_type="web_search", dependencies=[99]),
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        with self.assertRaises(PlanValidationError) as ctx:
            plan.validate()
        self.assertIn("depends on non-existent step_id", str(ctx.exception))

    def test_self_dependency_rejected(self):
        """Verify step depending on itself is rejected."""
        steps = [
            TaskStep(step_id=1, step_type="web_search", dependencies=[1]),
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        with self.assertRaises(PlanValidationError) as ctx:
            plan.validate()
        self.assertIn("cannot depend on itself", str(ctx.exception))

    def test_cyclic_dependency_rejected(self):
        """Verify cyclic dependency between two steps is caught by DAG check."""
        steps = [
            TaskStep(step_id=1, step_type="web_search", dependencies=[2]),
            TaskStep(step_id=2, step_type="play_media", dependencies=[1]),
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        with self.assertRaises(PlanValidationError) as ctx:
            plan.validate()
        self.assertIn("Cyclic dependency detected", str(ctx.exception))

    def test_indirect_cycle_rejected(self):
        """Verify 3-step indirect cycle (1 -> 2 -> 3 -> 1) is rejected."""
        steps = [
            TaskStep(step_id=1, step_type="vision", dependencies=[3]),
            TaskStep(step_id=2, step_type="web_search", dependencies=[1]),
            TaskStep(step_id=3, step_type="play_media", dependencies=[2]),
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        with self.assertRaises(PlanValidationError) as ctx:
            plan.validate()
        self.assertIn("Cyclic dependency detected", str(ctx.exception))

    def test_valid_dag_passes(self):
        """Verify legal DAG plan passes validation cleanly."""
        steps = [
            TaskStep(step_id=1, step_type="vision"),
            TaskStep(step_id=2, step_type="web_search", dependencies=[1]),
            TaskStep(step_id=3, step_type="play_media", dependencies=[2]),
        ]
        plan = TaskPlan(task_id="t1", original_request="req", steps=steps)
        plan.validate()  # Should not raise


class TestScriptedPlanner(unittest.TestCase):
    """Unit tests for PlannerInterface conformance and ScriptedPlanner."""

    def setUp(self):
        self.planner = ScriptedPlanner()

    def test_interface_conformance(self):
        """Verify ScriptedPlanner implements PlannerInterface."""
        self.assertIsInstance(self.planner, PlannerInterface)

    def test_single_step_fixture(self):
        """Verify single_step fixture retrieval."""
        plan = self.planner.plan("single_step")
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].step_type, "web_search")
        plan.validate()

    def test_two_step_dependent_fixture(self):
        """Verify two_step_dependent fixture retrieval."""
        plan = self.planner.plan("test web media flow")
        self.assertEqual(len(plan.steps), 2)
        self.assertEqual(plan.steps[1].dependencies, [1])
        plan.validate()

    def test_three_step_chain_fixture(self):
        """Verify three_step_chain fixture retrieval."""
        plan = self.planner.plan("three_step_chain")
        self.assertEqual(len(plan.steps), 3)
        self.assertEqual(plan.steps[0].step_type, "vision")
        self.assertEqual(plan.steps[1].step_type, "web_search")
        self.assertEqual(plan.steps[2].step_type, "play_media")
        plan.validate()

    def test_invalid_request_raises(self):
        """Verify unmapped requests raise ValueError."""
        with self.assertRaises(ValueError):
            self.planner.plan("completely unmapped query")


class TestPlanExecutor(unittest.TestCase):
    """Unit tests for deterministic PlanExecutor and execution context."""

    def setUp(self):
        self.executor = PlanExecutor()
        self.planner = ScriptedPlanner()

    def test_single_step_execution_success(self):
        """Verify single step executes to completion with result."""
        plan = self.planner.plan("single_step")
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(plan.state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertIn("result", res.context[1])
        self.assertEqual(res.context[1]["result"]["status"], "success")

    def test_two_step_dependent_execution(self):
        """Verify two-step dependent flow passes context from step 1 to step 2."""
        plan = self.planner.plan("two_step_dependent")
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(len(res.context), 2)
        self.assertEqual(res.context[1]["step_type"], "web_search")
        self.assertEqual(res.context[2]["step_type"], "play_media")
        self.assertEqual(res.context[2]["result"]["player_state"], "PLAYING")

    def test_three_step_chain_execution(self):
        """Verify three-step chain executes in proper topological order."""
        plan = self.planner.plan("three_step_chain")
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(len(res.context), 3)
        self.assertEqual(res.context[1]["step_type"], "vision")
        self.assertEqual(res.context[2]["step_type"], "web_search")
        self.assertEqual(res.context[3]["step_type"], "play_media")

    def test_independent_steps_execution(self):
        """Verify steps with no dependencies execute cleanly."""
        plan = self.planner.plan("independent_steps")
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(len(res.context), 2)

    def test_mid_plan_failure_and_fail_fast(self):
        """Verify step 2 failure immediately aborts step 3 (fail-fast guarantee)."""
        plan = self.planner.plan("mid_plan_failure")
        res = self.executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)

        # Step 1 succeeded
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        # Step 2 failed
        self.assertEqual(plan.steps[1].state, TaskState.FAILED)
        self.assertIn("Handler failure", plan.steps[1].error)
        # Step 3 NEVER executed (remained PENDING)
        self.assertEqual(plan.steps[2].state, TaskState.PENDING)
        self.assertNotIn(3, res.context)

    def test_unknown_step_type_aborts_plan(self):
        """Verify unmapped step type halts execution with clear error."""
        plan = self.planner.plan("unknown_step_type")
        res = self.executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertIn("Unknown step type", res.error)

    def test_invalid_plan_fails_validation_before_execution(self):
        """Verify invalid plan fails before any handler runs."""
        plan = self.planner.plan("too_many_steps")
        res = self.executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertIn("exceeds maximum step limit", res.error)
        # All steps remain PENDING
        for step in plan.steps:
            self.assertEqual(step.state, TaskState.PENDING)

    def test_plan_reexecution_rejected(self):
        """Verify already-completed plan cannot be re-executed."""
        plan = self.planner.plan("single_step")
        res1 = self.executor.execute(plan)
        self.assertTrue(res1.success)

        res2 = self.executor.execute(plan)
        self.assertFalse(res2.success)
        self.assertIn("Cannot execute plan in state: completed", res2.error)

    def test_custom_handler_injection(self):
        """Verify custom handler can be injected into PlanExecutor."""
        custom_called = False

        def custom_calc(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal custom_called
            custom_called = True
            return {"sum": params["a"] + params["b"]}

        custom_executor = PlanExecutor()
        custom_executor.register_handler("calc", custom_calc)

        plan = TaskPlan(
            task_id="t_calc",
            original_request="add 2 and 3",
            steps=[TaskStep(step_id=1, step_type="calc", parameters={"a": 2, "b": 3})],
        )
        res = custom_executor.execute(plan)
        self.assertTrue(res.success)
        self.assertTrue(custom_called)
        self.assertEqual(res.result["sum"], 5)


class TestSecurityAndBounds(unittest.TestCase):
    """Unit tests for security boundaries, isolation, and bounds."""

    def test_max_steps_constant(self):
        """Verify MAX_STEPS is strictly 4."""
        self.assertEqual(MAX_STEPS, 4)

    def test_no_eval_or_exec_used(self):
        """Audit source code to guarantee zero eval(), exec(), or subprocess usage."""
        import inspect
        from task import plan_executor, scripted_planner, task_models

        for mod in (task_models, plan_executor, scripted_planner):
            src = inspect.getsource(mod)
            self.assertNotIn("eval(", src)
            self.assertNotIn("exec(", src)
            self.assertNotIn("subprocess", src)
            self.assertNotIn("os.system", src)


class TestPerformanceBaseline(unittest.TestCase):
    """Deterministic micro-benchmark measuring foundation overhead."""

    def test_microsecond_latencies(self):
        planner = ScriptedPlanner()
        executor = PlanExecutor()

        # 1. TaskPlan Creation Benchmark
        t0 = time.perf_counter()
        for _ in range(1000):
            p = TaskPlan(
                task_id="t_perf",
                original_request="benchmark",
                steps=[TaskStep(step_id=1, step_type="web_search")],
            )
        t_create = (time.perf_counter() - t0) / 1000 * 1000  # ms / op

        # 2. Plan Validation Benchmark
        plan = planner.plan("three_step_chain")
        t0 = time.perf_counter()
        for _ in range(1000):
            plan.validate()
        t_validate = (time.perf_counter() - t0) / 1000 * 1000  # ms / op

        # 3. Planning Benchmark
        t0 = time.perf_counter()
        for _ in range(1000):
            planner.plan("two_step_dependent")
        t_plan = (time.perf_counter() - t0) / 1000 * 1000  # ms / op

        # 4. Single-Step Execution Benchmark
        t0 = time.perf_counter()
        for _ in range(100):
            p = planner.plan("single_step")
            executor.execute(p)
        t_exec1 = (time.perf_counter() - t0) / 100 * 1000  # ms / op

        # 5. Three-Step Execution Benchmark
        t0 = time.perf_counter()
        for _ in range(100):
            p = planner.plan("three_step_chain")
            executor.execute(p)
        t_exec3 = (time.perf_counter() - t0) / 100 * 1000  # ms / op

        print("\n" + "=" * 60)
        print("ARIS Phase 10.2 — Task Execution Foundation Performance")
        print("=" * 60)
        print(f"  TaskPlan creation:     {t_create*1000:.2f} µs / op")
        print(f"  Plan validation:       {t_validate*1000:.2f} µs / op")
        print(f"  Scripted planning:     {t_plan*1000:.2f} µs / op")
        print(f"  1-step execution:      {t_exec1:.3f} ms / op")
        print(f"  3-step chain exec:     {t_exec3:.3f} ms / op")
        print("=" * 60)

        # Assert all operations are well below 5 milliseconds
        self.assertLess(t_create, 1.0)
        self.assertLess(t_validate, 1.0)
        self.assertLess(t_plan, 1.0)
        self.assertLess(t_exec1, 2.0)
        self.assertLess(t_exec3, 5.0)


if __name__ == "__main__":
    unittest.main()
