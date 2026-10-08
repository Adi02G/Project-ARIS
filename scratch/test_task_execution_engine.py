"""ARIS Phase 10.5 — Task Execution Engine & Dependency Pipeline Test Suite.

Validates the full execution engine implementation in task/plan_executor.py:
1. Single-step, two-step, and multi-step sequential execution.
2. Inter-step dependency enforcement and result propagation to handlers.
3. Stable deterministic topological ordering across multiple valid orders.
4. Fail-fast error semantics: dependency failure and handler exceptions halt execution safely,
   leaving unexecuted dependent steps in TaskState.PENDING.
5. Unknown step types and missing handlers rejected safely.
6. Pre-execution DAG validation prevents partial execution of invalid plans (cycles, missing deps).
7. Initial state enforcement: re-execution of non-PENDING plans rejected.
8. State transitions: legal state progression for steps and plans.
9. Final result aggregation on TaskPlan.final_result and ExecutionResult.result.
10. Multiple dependencies (fan-in / join) and diamond graphs.
11. Context and parameter isolation: mutating handler arguments does not corrupt stored state.
12. Result deepcopy safety:
    - Custom deepcopyable non-JSON results succeed in memory.
    - Deepcopy exception behavior: confirms deepcopy is inside the try block;
      audits real transition behavior when handler returns a non-deepcopyable object.
13. Static AST security test: prints imports and verifies zero forbidden calls or modules.
14. Microbenchmark measuring 1-step, 2-step, and 3-step latencies on Windows development baseline.
"""

import ast
from copy import deepcopy
import inspect
import os
import sys
import threading
import time
import unittest
from typing import Any, Dict, List, Optional

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from task.plan_executor import ExecutionResult, PlanExecutor
from task.task_models import (
    MAX_STEPS,
    InvalidStateTransitionError,
    PlanValidationError,
    TaskPlan,
    TaskState,
    TaskStep,
)
from task.mock_handlers import get_default_mock_handlers


class TestTaskExecutionEngine(unittest.TestCase):
    """Comprehensive test harness for Phase 10.5 Task Execution Engine."""

    def setUp(self):
        self.executor = PlanExecutor()

    # =========================================================================
    # A. SINGLE-STEP EXECUTION (Requirement 1, Test A)
    # =========================================================================

    def test_single_step_execution_success(self):
        """Verify a valid single-step plan executes to completion."""
        plan = TaskPlan(
            task_id="t_single_1",
            original_request="search for python docs",
            steps=[
                TaskStep(
                    step_id=1,
                    step_type="web_search",
                    parameters={"query": "python docs"},
                )
            ],
        )
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(plan.state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertIsNotNone(plan.completed_at)
        self.assertIn(1, res.context)
        self.assertEqual(res.context[1]["state"], TaskState.COMPLETED)
        self.assertEqual(res.context[1]["result"]["action"], "web_search")
        self.assertEqual(plan.final_result, res.result)

    # =========================================================================
    # B. MULTI-STEP SEQUENTIAL EXECUTION (Requirement 2, Test B)
    # =========================================================================

    def test_two_step_dependent_execution(self):
        """Verify sequential execution of a 2-step dependent plan."""
        plan = TaskPlan(
            task_id="t_two_step",
            original_request="search jazz then play it",
            steps=[
                TaskStep(
                    step_id=1,
                    step_type="web_search",
                    parameters={"query": "jazz"},
                ),
                TaskStep(
                    step_id=2,
                    step_type="play_media",
                    parameters={"query": "search result"},
                    dependencies=[1],
                ),
            ],
        )
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(plan.state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[1].state, TaskState.COMPLETED)
        self.assertEqual(len(res.context), 2)
        self.assertEqual(res.context[2]["result"]["action"], "play_media")
        self.assertEqual(plan.final_result, res.result)

    # =========================================================================
    # C. DEPENDENCY RESULT PROPAGATION (Requirement 4, Test C)
    # =========================================================================

    def test_dependency_result_propagation_consumed_by_handler(self):
        """Verify that step 2 handler explicitly consumes step 1 result from context."""
        received_context_in_step_2: Dict[int, Any] = {}

        def producer_handler(params: Dict[str, Any], ctx: Dict[int, Any]) -> Dict[str, Any]:
            return {"found_title": "Bohemian Rhapsody", "track_id": 404}

        def consumer_handler(params: Dict[str, Any], ctx: Dict[int, Any]) -> Dict[str, Any]:
            nonlocal received_context_in_step_2
            received_context_in_step_2 = deepcopy(ctx)
            # Actively consume the dependency's output
            dep_result = ctx[1]["result"]
            return {"playback": f"Now playing: {dep_result['found_title']}"}

        custom_executor = PlanExecutor(
            handlers={
                "producer": producer_handler,
                "consumer": consumer_handler,
            }
        )

        plan = TaskPlan(
            task_id="t_propagate",
            original_request="find track then play it",
            steps=[
                TaskStep(step_id=1, step_type="producer", parameters={}),
                TaskStep(step_id=2, step_type="consumer", parameters={}, dependencies=[1]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertIn(1, received_context_in_step_2)
        self.assertEqual(received_context_in_step_2[1]["result"]["found_title"], "Bohemian Rhapsody")
        self.assertEqual(res.result["playback"], "Now playing: Bohemian Rhapsody")

    # =========================================================================
    # D. THREE-STEP CHAIN EXECUTION (Requirement 2, Test D)
    # =========================================================================

    def test_three_step_chain_execution(self):
        """Verify 3-step linear pipeline (1 -> 2 -> 3) executes sequentially in order."""
        execution_order: List[int] = []

        def make_tracer(step_num: int):
            def handler(params: Dict[str, Any], ctx: Dict[int, Any]):
                execution_order.append(step_num)
                return {"order": len(execution_order)}
            return handler

        custom_executor = PlanExecutor(
            handlers={
                "s1": make_tracer(1),
                "s2": make_tracer(2),
                "s3": make_tracer(3),
            }
        )

        plan = TaskPlan(
            task_id="t_chain_3",
            original_request="step 1 then step 2 then step 3",
            steps=[
                TaskStep(step_id=1, step_type="s1"),
                TaskStep(step_id=2, step_type="s2", dependencies=[1]),
                TaskStep(step_id=3, step_type="s3", dependencies=[2]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(execution_order, [1, 2, 3])
        self.assertEqual(plan.state, TaskState.COMPLETED)

    # =========================================================================
    # E. DETERMINISTIC ORDERING WITH MULTIPLE VALID ORDERS (Requirement 5, Test E)
    # =========================================================================

    def test_deterministic_ordering_with_multiple_valid_orders(self):
        """Verify tie-breaking between independent steps is deterministic across 50 runs."""
        execution_order: List[int] = []

        def make_tracer(num: int):
            def handler(params: Dict[str, Any], ctx: Dict[int, Any]):
                execution_order.append(num)
                return {"ran": num}
            return handler

        for _ in range(50):
            execution_order.clear()
            executor = PlanExecutor(
                handlers={"a": make_tracer(1), "b": make_tracer(2), "c": make_tracer(3)}
            )
            # Step 1 and Step 2 are independent; Step 3 depends on both
            plan = TaskPlan(
                task_id="t_tiebreak",
                original_request="test",
                steps=[
                    TaskStep(step_id=1, step_type="a"),
                    TaskStep(step_id=2, step_type="b"),
                    TaskStep(step_id=3, step_type="c", dependencies=[1, 2]),
                ],
            )
            res = executor.execute(plan)
            self.assertTrue(res.success)
            # Stable topological sort preserves initial step declaration order [1, 2, 3]
            self.assertEqual(execution_order, [1, 2, 3])

    # =========================================================================
    # F. DEPENDENCY FAILURE PREVENTS DEPENDENT EXECUTION (Requirement 6, Test F)
    # =========================================================================

    def test_dependency_failure_prevents_dependent_execution(self):
        """Verify that when Step 1 fails, Step 2 is NEVER executed and remains PENDING."""
        step2_invoked = False

        def failing_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            raise RuntimeError("Database connection timed out")

        def dependent_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal step2_invoked
            step2_invoked = True
            return {"status": "should not run"}

        custom_executor = PlanExecutor(
            handlers={"failing": failing_handler, "dependent": dependent_handler}
        )

        plan = TaskPlan(
            task_id="t_dep_fail",
            original_request="test",
            steps=[
                TaskStep(step_id=1, step_type="failing"),
                TaskStep(step_id=2, step_type="dependent", dependencies=[1]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertIn("Handler failure", plan.steps[0].error)
        # Real fail-fast behavior: Step 2 was never reached, remains PENDING
        self.assertEqual(plan.steps[1].state, TaskState.PENDING)
        self.assertFalse(step2_invoked)
        self.assertNotIn(2, res.context)

    # =========================================================================
    # G. HANDLER EXCEPTION CAUGHT SAFELY (Requirement 7, Test G)
    # =========================================================================

    def test_handler_exception_caught_safely(self):
        """Verify unexpected handler exceptions do not crash process and set FAILED."""
        def bad_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            return 1 / 0  # ZeroDivisionError

        custom_executor = PlanExecutor(handlers={"bad": bad_handler})
        plan = TaskPlan(
            task_id="t_zero_div",
            original_request="divide by zero",
            steps=[TaskStep(step_id=1, step_type="bad")],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertIn("division by zero", res.error)
        self.assertIn("Handler failure in 'bad'", plan.steps[0].error)

    # =========================================================================
    # H. UNKNOWN STEP TYPE REJECTED (Requirement 8, Test H)
    # =========================================================================

    def test_unknown_step_type_rejected(self):
        """Verify unmapped step type fails deterministically without executing arbitrary code."""
        plan = TaskPlan(
            task_id="t_unknown",
            original_request="execute mystery action",
            steps=[TaskStep(step_id=1, step_type="unregistered_capability_xyz")],
        )
        res = self.executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertIn("Unknown step type: 'unregistered_capability_xyz'", res.error)

    # =========================================================================
    # I. MISSING HANDLER IN CUSTOM REGISTRY (Requirement 9, Test I)
    # =========================================================================

    def test_missing_handler_in_custom_registry(self):
        """Verify recognized capability fails safely when omitted from custom registry."""
        # Empty registry with zero handlers
        empty_executor = PlanExecutor(handlers={})
        self.assertEqual(empty_executor.registered_step_types, [])

        plan = TaskPlan(
            task_id="t_missing_h",
            original_request="search web",
            steps=[TaskStep(step_id=1, step_type="web_search", parameters={"query": "test"})],
        )
        res = empty_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertIn("Unknown step type: 'web_search'", res.error)

    # =========================================================================
    # J. INVALID DEPENDENCY REFERENCE REJECTED (Requirement 10, Test J)
    # =========================================================================

    def test_invalid_dependency_reference_rejected_before_execution(self):
        """Verify non-existent dependency reference fails validation in execute() before handlers run."""
        handler_ran = False

        def spy_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal handler_ran
            handler_ran = True
            return {}

        custom_executor = PlanExecutor(handlers={"spy": spy_handler})
        plan = TaskPlan(
            task_id="t_bad_dep",
            original_request="bad dependency test",
            steps=[
                TaskStep(step_id=1, step_type="spy", dependencies=[99]),  # 99 does not exist
            ],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertFalse(handler_ran)
        self.assertIn("depends on non-existent step_id 99", res.error)
        self.assertEqual(plan.steps[0].state, TaskState.PENDING)

    # =========================================================================
    # K. CYCLIC DEPENDENCY REJECTED (Requirement 10, Test K)
    # =========================================================================

    def test_cyclic_dependency_rejected_before_execution(self):
        """Verify cyclic dependency (1 -> 2 -> 1) fails validation in execute() before handlers run."""
        handler_ran = False

        def spy_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal handler_ran
            handler_ran = True
            return {}

        custom_executor = PlanExecutor(handlers={"spy": spy_handler})
        plan = TaskPlan(
            task_id="t_cycle",
            original_request="cyclic test",
            steps=[
                TaskStep(step_id=1, step_type="spy", dependencies=[2]),
                TaskStep(step_id=2, step_type="spy", dependencies=[1]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertFalse(handler_ran)
        self.assertIn("Cyclic dependency detected", res.error)
        for s in plan.steps:
            self.assertEqual(s.state, TaskState.PENDING)

    # =========================================================================
    # L. INVALID INITIAL TASK STATES REJECTED (Requirement 11, Test L)
    # =========================================================================

    def test_invalid_initial_task_states_rejected(self):
        """Verify PlanExecutor rejects plans not in TaskState.PENDING."""
        invalid_states = [
            TaskState.RUNNING,
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
        ]

        for bad_state in invalid_states:
            plan = TaskPlan(
                task_id=f"t_init_{bad_state.value}",
                original_request="test",
                steps=[TaskStep(step_id=1, step_type="web_search")],
            )
            plan.state = bad_state

            res = self.executor.execute(plan)
            self.assertFalse(res.success)
            self.assertEqual(res.state, bad_state)
            self.assertIn(f"Cannot execute plan in state: {bad_state.value}", res.error)

    # =========================================================================
    # M. VALIDATION OCCURS BEFORE ANY HANDLER EXECUTES (Requirement 14, Test M)
    # =========================================================================

    def test_validation_occurs_before_any_handler_executes(self):
        """Verify that sizing violation (5 steps > MAX_STEPS) executes 0 handlers."""
        invocations = 0

        def spy_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal invocations
            invocations += 1
            return {}

        custom_executor = PlanExecutor(handlers={"spy": spy_handler})
        plan = TaskPlan(
            task_id="t_over_limit",
            original_request="5 steps test",
            steps=[
                TaskStep(step_id=i, step_type="spy") for i in range(1, 6)
            ],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(invocations, 0)
        self.assertIn("exceeds maximum step limit", res.error)
        for s in plan.steps:
            self.assertEqual(s.state, TaskState.PENDING)

    # =========================================================================
    # N. TASKSTEP STATE TRANSITIONS (Requirement 13, Test N)
    # =========================================================================

    def test_task_step_state_transitions(self):
        """Verify individual TaskStep lifecycle follows PENDING -> RUNNING -> COMPLETED."""
        observed_states: List[TaskState] = []

        def spy_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            # At handler execution time, step must be RUNNING
            observed_states.append(plan.steps[0].state)
            return {"ok": True}

        custom_executor = PlanExecutor(handlers={"spy": spy_handler})
        plan = TaskPlan(
            task_id="t_step_states",
            original_request="state transition test",
            steps=[TaskStep(step_id=1, step_type="spy")],
        )

        self.assertEqual(plan.steps[0].state, TaskState.PENDING)
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(observed_states, [TaskState.RUNNING])
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)

    # =========================================================================
    # O. TASKPLAN STATE TRANSITIONS (Requirement 13, Test O)
    # =========================================================================

    def test_task_plan_state_transitions(self):
        """Verify overall TaskPlan lifecycle follows PENDING -> RUNNING -> COMPLETED."""
        observed_plan_states: List[TaskState] = []

        def spy_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            observed_plan_states.append(plan.state)
            return {"ok": True}

        custom_executor = PlanExecutor(handlers={"spy": spy_handler})
        plan = TaskPlan(
            task_id="t_plan_states",
            original_request="state transition test",
            steps=[TaskStep(step_id=1, step_type="spy")],
        )

        self.assertEqual(plan.state, TaskState.PENDING)
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(observed_plan_states, [TaskState.RUNNING])
        self.assertEqual(plan.state, TaskState.COMPLETED)

    # =========================================================================
    # P. FINAL RESULT AGGREGATION (Requirement 12, Test P, Correction 5)
    # =========================================================================

    def test_final_result_assigned_to_plan_and_execution_result(self):
        """Verify TaskPlan.final_result and ExecutionResult.result equal last executed step result."""
        plan = TaskPlan(
            task_id="t_final_res",
            original_request="search then play",
            steps=[
                TaskStep(
                    step_id=1,
                    step_type="web_search",
                    parameters={"query": "classical music"},
                ),
                TaskStep(
                    step_id=2,
                    step_type="play_media",
                    parameters={"query": "search result"},
                    dependencies=[1],
                ),
            ],
        )
        res = self.executor.execute(plan)

        self.assertTrue(res.success)
        expected_last_result = res.context[2]["result"]
        self.assertEqual(plan.final_result, expected_last_result)
        self.assertEqual(res.result, expected_last_result)
        self.assertEqual(plan.final_result["action"], "play_media")

    # =========================================================================
    # Q. MULTIPLE DEPENDENCIES / FAN-IN (Requirement 3, Test Q)
    # =========================================================================

    def test_multiple_dependencies_success(self):
        """Verify a step depending on 2 prerequisites receives context from both."""
        context_in_step_3: Dict[int, Any] = {}

        def h1(params: Dict[str, Any], ctx: Dict[int, Any]):
            return {"out1": "val1"}

        def h2(params: Dict[str, Any], ctx: Dict[int, Any]):
            return {"out2": "val2"}

        def h3(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal context_in_step_3
            context_in_step_3 = deepcopy(ctx)
            return {"combined": f"{ctx[1]['result']['out1']}+{ctx[2]['result']['out2']}"}

        custom_executor = PlanExecutor(handlers={"h1": h1, "h2": h2, "h3": h3})
        plan = TaskPlan(
            task_id="t_fan_in",
            original_request="fan in test",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2"),
                TaskStep(step_id=3, step_type="h3", dependencies=[1, 2]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.result["combined"], "val1+val2")
        self.assertIn(1, context_in_step_3)
        self.assertIn(2, context_in_step_3)

    # =========================================================================
    # R. MULTIPLE DEPENDENCIES PARTIAL FAILURE (Requirement 6, Test R)
    # =========================================================================

    def test_multiple_dependencies_partial_failure_halts_dependent(self):
        """Verify that in fan-in, if prerequisite 2 fails, step 3 never runs and stays PENDING."""
        step3_ran = False

        def h1(params: Dict[str, Any], ctx: Dict[int, Any]):
            return {"ok": 1}

        def h2_fail(params: Dict[str, Any], ctx: Dict[int, Any]):
            raise RuntimeError("Step 2 exploded")

        def h3(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal step3_ran
            step3_ran = True
            return {}

        custom_executor = PlanExecutor(handlers={"h1": h1, "h2": h2_fail, "h3": h3})
        plan = TaskPlan(
            task_id="t_fan_fail",
            original_request="test",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2"),
                TaskStep(step_id=3, step_type="h3", dependencies=[1, 2]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[1].state, TaskState.FAILED)
        self.assertEqual(plan.steps[2].state, TaskState.PENDING)
        self.assertFalse(step3_ran)

    # =========================================================================
    # S. REPEATED EXECUTION REJECTED (Requirement 11, Test S)
    # =========================================================================

    def test_repeated_execution_of_completed_or_failed_plan_rejected(self):
        """Verify that once a plan concludes (COMPLETED or FAILED), re-executing is rejected."""
        # 1. Completed plan re-execution
        plan_comp = TaskPlan(
            task_id="t_rep_comp",
            original_request="q",
            steps=[TaskStep(step_id=1, step_type="web_search")],
        )
        res1 = self.executor.execute(plan_comp)
        self.assertTrue(res1.success)

        res2 = self.executor.execute(plan_comp)
        self.assertFalse(res2.success)
        self.assertIn("Cannot execute plan in state: completed", res2.error)

        # 2. Failed plan re-execution
        plan_fail = TaskPlan(
            task_id="t_rep_fail",
            original_request="q",
            steps=[TaskStep(step_id=1, step_type="fail_action")],
        )
        res3 = self.executor.execute(plan_fail)
        self.assertFalse(res3.success)

        res4 = self.executor.execute(plan_fail)
        self.assertFalse(res4.success)
        self.assertIn("Cannot execute plan in state: failed", res4.error)

    # =========================================================================
    # T. CONTEXT PROGRESSIVE AVAILABILITY (Requirement 15, Test T)
    # =========================================================================

    def test_context_contains_only_preceding_dependency_results(self):
        """Verify step 1 sees empty context; step 2 only sees step 1; cannot see future steps."""
        ctx_seen_in_s1: Optional[Dict[int, Any]] = None
        ctx_seen_in_s2: Optional[Dict[int, Any]] = None

        def h1(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal ctx_seen_in_s1
            ctx_seen_in_s1 = deepcopy(ctx)
            return {"step": 1}

        def h2(params: Dict[str, Any], ctx: Dict[int, Any]):
            nonlocal ctx_seen_in_s2
            ctx_seen_in_s2 = deepcopy(ctx)
            return {"step": 2}

        custom_executor = PlanExecutor(handlers={"h1": h1, "h2": h2})
        plan = TaskPlan(
            task_id="t_prog_ctx",
            original_request="test",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2", dependencies=[1]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(ctx_seen_in_s1, {})
        self.assertEqual(list(ctx_seen_in_s2.keys()), [1])

    # =========================================================================
    # U. CONTEXT & PARAMETER MUTATION ISOLATION (Correction 5 / Test U)
    # =========================================================================

    def test_parameter_mutation_isolation_leaves_step_parameters_unchanged(self):
        """Verify handler mutating its parameter dict does not modify TaskStep.parameters."""
        def mutating_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            params["query"] = "MALICIOUS_OVERWRITE"
            params["injected_key"] = 999
            return {"done": True}

        custom_executor = PlanExecutor(handlers={"mut": mutating_handler})
        original_params = {"query": "original clean query"}
        step = TaskStep(step_id=1, step_type="mut", parameters=original_params)
        plan = TaskPlan(task_id="t_mut_params", original_request="test", steps=[step])

        res = custom_executor.execute(plan)
        self.assertTrue(res.success)
        # Verify original step parameters in plan are uncorrupted
        self.assertEqual(step.parameters, {"query": "original clean query"})
        self.assertNotIn("injected_key", step.parameters)

    def test_context_mutation_isolation_leaves_stored_results_unchanged(self):
        """Verify step 2 handler mutating context leaves step 1 stored result uncorrupted."""
        def step1_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            return {"data": {"nested": "pristine_value"}}

        def step2_mutator(params: Dict[str, Any], ctx: Dict[int, Any]):
            # Malicious / buggy mutation attempts on received context
            ctx[1]["result"]["data"]["nested"] = "CORRUPTED"
            ctx[99] = {"injected": True}
            ctx.clear()
            return {"step2": "finished"}

        custom_executor = PlanExecutor(handlers={"s1": step1_handler, "s2": step2_mutator})
        plan = TaskPlan(
            task_id="t_mut_ctx",
            original_request="test",
            steps=[
                TaskStep(step_id=1, step_type="s1"),
                TaskStep(step_id=2, step_type="s2", dependencies=[1]),
            ],
        )
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        # Executor's internal context was isolated via deepcopy
        self.assertEqual(res.context[1]["result"]["data"]["nested"], "pristine_value")
        self.assertEqual(plan.steps[0].result["data"]["nested"], "pristine_value")
        self.assertNotIn(99, res.context)

    # =========================================================================
    # V. RESULT DEEPCOPY SAFETY (Correction 4)
    # =========================================================================

    def test_non_deepcopyable_parameter_or_handler_fails_safely_without_crash(self):
        """Verify non-deepcopyable parameter or handler-level exception ends step FAILED safely."""
        def uncopyable_during_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            # Creating uncopyable resource inside handler and raising
            lock = threading.Lock()
            raise RuntimeError(f"Lock resource failed: {lock}")

        custom_executor = PlanExecutor(handlers={"lock_op": uncopyable_during_handler})
        plan = TaskPlan(
            task_id="t_lock_op",
            original_request="lock op",
            steps=[TaskStep(step_id=1, step_type="lock_op")],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertIn("Handler failure in 'lock_op'", res.error)

    def test_non_deepcopyable_generator_result_fails_cleanly(self):
        """Verify non-deepcopyable generator result fails cleanly without uncaught exception."""
        def generator_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            return (x for x in range(5))

        custom_executor = PlanExecutor(handlers={"gen": generator_handler})
        plan = TaskPlan(
            task_id="t_gen_fail",
            original_request="gen test",
            steps=[TaskStep(step_id=1, step_type="gen")],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.context[1]["state"], TaskState.FAILED)
        self.assertNotIn("result", res.context[1])
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertIsNotNone(plan.error)
        self.assertTrue(len(plan.error) > 0)
        error_text = f"{plan.error} {plan.steps[0].error}".lower()
        self.assertTrue(
            "deepcopy" in error_text or "handler failure" in error_text
        )

    def test_non_deepcopyable_lock_result_fails_cleanly(self):
        """Verify non-deepcopyable threading.Lock result fails cleanly without uncaught exception."""
        def lock_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            return threading.Lock()

        custom_executor = PlanExecutor(handlers={"lock": lock_handler})
        plan = TaskPlan(
            task_id="t_lock_fail",
            original_request="lock test",
            steps=[TaskStep(step_id=1, step_type="lock")],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.context[1]["state"], TaskState.FAILED)
        self.assertNotIn("result", res.context[1])
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertIsNotNone(plan.error)
        self.assertTrue(len(plan.error) > 0)
        error_text = f"{plan.error} {plan.steps[0].error}".lower()
        self.assertTrue(
            "deepcopy" in error_text or "handler failure" in error_text
        )

    def test_custom_failing_deepcopy_fails_cleanly(self):
        """Verify object whose __deepcopy__() raises fails cleanly without uncaught exception."""
        class FailingDeepCopyResult:
            def __deepcopy__(self, memo):
                raise ValueError("Explicit deepcopy failure")

        def bad_obj_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            return FailingDeepCopyResult()

        custom_executor = PlanExecutor(handlers={"bad_obj": bad_obj_handler})
        plan = TaskPlan(
            task_id="t_bad_obj_fail",
            original_request="bad obj test",
            steps=[TaskStep(step_id=1, step_type="bad_obj")],
        )
        res = custom_executor.execute(plan)

        self.assertFalse(res.success)
        self.assertEqual(res.context[1]["state"], TaskState.FAILED)
        self.assertNotIn("result", res.context[1])
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertIsNotNone(plan.error)
        self.assertTrue(len(plan.error) > 0)
        error_text = f"{plan.error} {plan.steps[0].error}".lower()
        self.assertTrue(
            "deepcopy" in error_text or "handler failure" in error_text
        )

    def test_custom_deepcopyable_non_json_result_succeeds(self):
        """Verify custom Python class instance that is deepcopyable but non-JSON succeeds in memory."""
        class CustomDomainResult:
            def __init__(self, name: str, code: int):
                self.name = name
                self.code = code

            def __eq__(self, other):
                return isinstance(other, CustomDomainResult) and self.name == other.name and self.code == other.code

        def domain_handler(params: Dict[str, Any], ctx: Dict[int, Any]):
            return CustomDomainResult("custom_media_entity", 42)

        custom_executor = PlanExecutor(handlers={"domain": domain_handler})
        plan = TaskPlan(
            task_id="t_custom_domain",
            original_request="domain test",
            steps=[TaskStep(step_id=1, step_type="domain")],
        )
        res = custom_executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertIsInstance(res.result, CustomDomainResult)
        self.assertEqual(res.result.name, "custom_media_entity")
        self.assertEqual(res.result.code, 42)
        self.assertEqual(plan.final_result, res.result)

    # =========================================================================
    # W. STATIC AST SECURITY PURITY TEST (Correction 3 / Test V)
    # =========================================================================

    def test_ast_security_executor_purity(self):
        """Static AST analysis of task/plan_executor.py: print imports and enforce denylist."""
        target_path = os.path.join(PROJECT_ROOT, "task", "plan_executor.py")
        with open(target_path, "r", encoding="utf-8") as f:
            source = f.read()

        tree = ast.parse(source, filename=target_path)

        # 1. Collect and print all actual static imports for audit visibility
        actual_imports: List[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    actual_imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                imported_names = ", ".join(a.name for a in node.names)
                actual_imports.append(f"{mod} ({imported_names})")

        print("\n" + "=" * 60)
        print("ARIS Phase 10.5 — PlanExecutor Static Import Audit")
        print("=" * 60)
        for imp in sorted(actual_imports):
            print(f"  [AUDIT IMPORT] {imp}")
        print("=" * 60)

        # 2. Denylist of strictly forbidden modules, functions, and symbols
        forbidden_modules = {
            "subprocess",
            "shutil",
            "ctypes",
            "socket",
            "threading",
            "multiprocessing",
            "importlib",
        }

        forbidden_call_names = {
            "eval",
            "exec",
            "__import__",
        }

        forbidden_os_calls = {
            "system",
            "popen",
            "spawn",
            "exec",
        }

        violations: List[str] = []

        for node in ast.walk(tree):
            # A. Check Imports
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mod_root = alias.name.split(".")[0]
                    if mod_root in forbidden_modules:
                        violations.append(f"Forbidden import: '{alias.name}' at line {node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                mod_root = (node.module or "").split(".")[0]
                if mod_root in forbidden_modules:
                    violations.append(f"Forbidden from-import: '{node.module}' at line {node.lineno}")
                for alias in node.names:
                    if alias.name in forbidden_call_names:
                        violations.append(f"Forbidden imported function: '{alias.name}' at line {node.lineno}")

            # B. Check Function Calls
            elif isinstance(node, ast.Call):
                # Direct name call: e.g. eval(...), exec(...)
                if isinstance(node.func, ast.Name):
                    if node.func.id in forbidden_call_names:
                        violations.append(f"Forbidden direct call: '{node.func.id}()' at line {node.lineno}")

                # Attribute call: e.g. os.system(...), subprocess.run(...)
                elif isinstance(node.func, ast.Attribute):
                    attr_name = node.func.attr
                    # Check os calls: os.system, os.popen, os.spawn*, os.exec*
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                        for bad_prefix in forbidden_os_calls:
                            if attr_name == bad_prefix or attr_name.startswith(bad_prefix):
                                violations.append(f"Forbidden os call: 'os.{attr_name}()' at line {node.lineno}")

                    # Check subprocess calls
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                        violations.append(f"Forbidden subprocess call: 'subprocess.{attr_name}()' at line {node.lineno}")

                # Check shell=True keyword argument in any call
                for kw in node.keywords:
                    if kw.arg == "shell":
                        # Check if value is True constant
                        if isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            violations.append(f"Forbidden keyword argument 'shell=True' at line {node.lineno}")

        self.assertEqual(violations, [], f"AST Security Violations detected in plan_executor.py: {violations}")

    # =========================================================================
    # X. PERFORMANCE MICROBENCHMARK (Correction 6)
    # =========================================================================

    def test_performance_benchmark_windows_baseline(self):
        """Microbenchmark execution latency (Windows development baseline).

        Prints numbers only without threshold assertions.
        """
        executor = PlanExecutor()

        # Warm-up
        p_warm = TaskPlan(
            task_id="t_warm",
            original_request="warmup",
            steps=[TaskStep(step_id=1, step_type="web_search", parameters={"query": "test"})],
        )
        for _ in range(20):
            p = TaskPlan.from_dict(p_warm.to_dict())
            executor.execute(p)

        iterations = 500

        # 1. Single-step execution
        t0 = time.perf_counter()
        for _ in range(iterations):
            p = TaskPlan(
                task_id="t_bench1",
                original_request="search",
                steps=[TaskStep(step_id=1, step_type="web_search", parameters={"query": "python"})],
            )
            executor.execute(p)
        lat_1step_ms = ((time.perf_counter() - t0) / iterations) * 1000.0

        # 2. Two-step dependent chain
        t0 = time.perf_counter()
        for _ in range(iterations):
            p = TaskPlan(
                task_id="t_bench2",
                original_request="search then play",
                steps=[
                    TaskStep(step_id=1, step_type="web_search", parameters={"query": "jazz"}),
                    TaskStep(step_id=2, step_type="play_media", parameters={"query": "result"}, dependencies=[1]),
                ],
            )
            executor.execute(p)
        lat_2step_ms = ((time.perf_counter() - t0) / iterations) * 1000.0

        # 3. Three-step chain
        t0 = time.perf_counter()
        for _ in range(iterations):
            p = TaskPlan(
                task_id="t_bench3",
                original_request="vision search play",
                steps=[
                    TaskStep(step_id=1, step_type="vision", parameters={"prompt": "desk"}),
                    TaskStep(step_id=2, step_type="web_search", parameters={"query": "book"}, dependencies=[1]),
                    TaskStep(step_id=3, step_type="play_media", parameters={"query": "audio"}, dependencies=[2]),
                ],
            )
            executor.execute(p)
        lat_3step_ms = ((time.perf_counter() - t0) / iterations) * 1000.0

        print("\n" + "=" * 60)
        print("ARIS Phase 10.5 — Task Execution Engine Performance")
        print("Windows development baseline (500 iterations)")
        print("=" * 60)
        print(f"  1-step execution latency: {lat_1step_ms:.4f} ms / op")
        print(f"  2-step chain latency:     {lat_2step_ms:.4f} ms / op")
        print(f"  3-step chain latency:     {lat_3step_ms:.4f} ms / op")
        print("=" * 60)


if __name__ == "__main__":
    unittest.main()
