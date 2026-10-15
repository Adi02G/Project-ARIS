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

        violations = self._audit_ast_security(tree)
        self.assertEqual(violations, [], f"AST Security Violations detected in plan_executor.py: {violations}")

    @staticmethod
    def _audit_ast_security(tree: ast.AST) -> List[str]:
        """Audit an AST for forbidden modules, dangerous calls, and non-daemon threads.

        Policy:
        - Allows 'threading' module exclusively for daemon worker threads.
        - Keeps forbidden: subprocess, shutil, ctypes, socket, multiprocessing, importlib.
        - Requires every recognized Thread(...) construction to explicitly pass literal daemon=True.
        - Covers:
            import threading; threading.Thread(...)
            import threading as th; th.Thread(...)
            from threading import Thread; Thread(...)
            from threading import Thread as WorkerThread; WorkerThread(...)
        - Rejects missing daemon, daemon=False, daemon=some_var, daemon=None, or non-True literal.

        Limitations of static AST inspection:
        - Cannot inspect dynamic lookup, e.g. getattr(threading, "Thread")(daemon=False)
        - Cannot inspect external subclasses of Thread that override daemon behavior
        - Cannot inspect indirect or factory-dispatched thread construction
        In this repository, dynamic execution primitives (eval, exec, __import__) remain strictly forbidden.
        """
        forbidden_modules = {
            "subprocess",
            "shutil",
            "ctypes",
            "socket",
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

        # Statically track aliases resolving to threading module and Thread class
        threading_module_aliases = set()
        thread_class_aliases = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mod_root = alias.name.split(".")[0]
                    if mod_root == "threading":
                        threading_module_aliases.add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod_root = (node.module or "").split(".")[0]
                if mod_root == "threading":
                    for alias in node.names:
                        if alias.name == "Thread":
                            thread_class_aliases.add(alias.asname or alias.name)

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
                # Direct name call: e.g. eval(...), exec(...), Thread(...)
                if isinstance(node.func, ast.Name):
                    if node.func.id in forbidden_call_names:
                        violations.append(f"Forbidden direct call: '{node.func.id}()' at line {node.lineno}")
                    elif node.func.id in thread_class_aliases:
                        daemon_kw = next((kw for kw in node.keywords if kw.arg == "daemon"), None)
                        if daemon_kw is None:
                            violations.append(f"Thread construction '{node.func.id}()' missing required 'daemon=True' at line {node.lineno}")
                        elif not (isinstance(daemon_kw.value, ast.Constant) and daemon_kw.value.value is True):
                            violations.append(f"Thread construction '{node.func.id}()' must pass explicit literal 'daemon=True' at line {node.lineno}")

                # Attribute call: e.g. os.system(...), subprocess.run(...), threading.Thread(...)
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

                    # Check threading.Thread(...) calls: check daemon=True
                    if (
                        attr_name == "Thread"
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in threading_module_aliases
                    ):
                        daemon_kw = next((kw for kw in node.keywords if kw.arg == "daemon"), None)
                        if daemon_kw is None:
                            violations.append(f"Thread construction '{node.func.value.id}.Thread()' missing required 'daemon=True' at line {node.lineno}")
                        elif not (isinstance(daemon_kw.value, ast.Constant) and daemon_kw.value.value is True):
                            violations.append(f"Thread construction '{node.func.value.id}.Thread()' must pass explicit literal 'daemon=True' at line {node.lineno}")

                # Check shell=True keyword argument in any call
                for kw in node.keywords:
                    if kw.arg == "shell":
                        if isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            violations.append(f"Forbidden keyword argument 'shell=True' at line {node.lineno}")

        return violations

    def test_ast_security_threading_daemon_policy_synthetic_cases(self):
        """Synthetic AST tests validating explicit daemon=True enforcement across all import forms."""
        # 1. Accepted forms with explicit daemon=True
        valid_snippets = [
            "import threading\nt = threading.Thread(target=fn, daemon=True)",
            "import threading as th\nt = th.Thread(target=fn, daemon=True)",
            "from threading import Thread\nt = Thread(target=fn, daemon=True)",
            "from threading import Thread as WorkerThread\nt = WorkerThread(target=fn, daemon=True)",
        ]
        for snippet in valid_snippets:
            tree = ast.parse(snippet)
            violations = self._audit_ast_security(tree)
            self.assertEqual(violations, [], f"Expected zero violations for valid snippet: {snippet}")

        # 2. Rejected forms: missing daemon argument
        missing_daemon_snippets = [
            "from threading import Thread\nt = Thread(target=fn)",
            "import threading\nt = threading.Thread(target=fn)",
            "import threading as th\nt = th.Thread(target=fn)",
            "from threading import Thread as WorkerThread\nt = WorkerThread(target=fn)",
        ]
        for snippet in missing_daemon_snippets:
            tree = ast.parse(snippet)
            violations = self._audit_ast_security(tree)
            self.assertTrue(
                any("missing required 'daemon=True'" in v for v in violations),
                f"Expected missing daemon violation for: {snippet}, got {violations}",
            )

        # 3. Rejected forms: daemon=False
        false_daemon_snippets = [
            "from threading import Thread\nt = Thread(target=fn, daemon=False)",
            "import threading\nt = threading.Thread(target=fn, daemon=False)",
            "import threading as th\nt = th.Thread(target=fn, daemon=False)",
            "from threading import Thread as WorkerThread\nt = WorkerThread(target=fn, daemon=False)",
        ]
        for snippet in false_daemon_snippets:
            tree = ast.parse(snippet)
            violations = self._audit_ast_security(tree)
            self.assertTrue(
                any("must pass explicit literal 'daemon=True'" in v for v in violations),
                f"Expected explicit literal violation for: {snippet}, got {violations}",
            )

        # 4. Rejected forms: daemon=some_var (non-literal)
        non_literal_snippets = [
            "from threading import Thread\nt = Thread(target=fn, daemon=is_daemon)",
            "import threading\nt = threading.Thread(target=fn, daemon=is_daemon)",
        ]
        for snippet in non_literal_snippets:
            tree = ast.parse(snippet)
            violations = self._audit_ast_security(tree)
            self.assertTrue(
                any("must pass explicit literal 'daemon=True'" in v for v in violations),
                f"Expected non-literal daemon violation for: {snippet}, got {violations}",
            )

        # 5. Rejected forms: daemon=None
        none_daemon_snippets = [
            "from threading import Thread\nt = Thread(target=fn, daemon=None)",
            "import threading\nt = threading.Thread(target=fn, daemon=None)",
        ]
        for snippet in none_daemon_snippets:
            tree = ast.parse(snippet)
            violations = self._audit_ast_security(tree)
            self.assertTrue(
                any("must pass explicit literal 'daemon=True'" in v for v in violations),
                f"Expected literal True violation for daemon=None snippet: {snippet}, got {violations}",
            )

        # 6. Rejected: all six forbidden modules continue to be rejected
        forbidden_snippets = [
            "import subprocess",
            "import shutil",
            "import ctypes",
            "import socket",
            "import multiprocessing",
            "import importlib",
            "from subprocess import Popen",
            "from multiprocessing import Process",
        ]
        for snippet in forbidden_snippets:
            tree = ast.parse(snippet)
            violations = self._audit_ast_security(tree)
            self.assertTrue(
                any("Forbidden" in v for v in violations),
                f"Expected forbidden module violation for: {snippet}, got {violations}",
            )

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


class TestTaskExecutionEngineReliability(unittest.TestCase):
    """ARIS Phase 10.7 — Reliability, Timeouts & Cooperative Interruption Test Suite.

    Validates:
    1. Cooperative cancellation before execution: unexecuted steps and plan transition to CANCELLED.
    2. Cooperative cancellation inter-step: completed step results preserved, unexecuted steps CANCELLED.
    3. Cooperative cancellation exception tolerance: exceptions in is_interrupted_func are logged and tolerated.
    4. Bounded step timeout: timed-out step transitions to FAILED, plan to FAILED, downstream steps PENDING.
    5. Timeout priority over subsequent cancellation: timed-out step stays FAILED and is not overwritten.
    6. Downstream step preservation: unexecuted steps remain PENDING after timeout.
    7. Strict late-result isolation: late-returning handlers in abandoned workers cannot mutate state/context.
    8. Abandoned-worker cap enforcement: execution refused when cap reached with handler that never returns.
    9. Abandoned-worker pruning: completed abandoned threads pruned from active count.
    10. Untimed baseline equivalence: execution without timeout behaves identically to baseline.
    """

    def test_cooperative_cancellation_before_execution(self):
        """Verify that when cancellation is signaled before start, steps and plan transition to CANCELLED."""
        executor = PlanExecutor()
        plan = TaskPlan(
            task_id="t_cancel_pre",
            original_request="cancel before start",
            steps=[
                TaskStep(step_id=1, step_type="web_search", parameters={"query": "python"}),
                TaskStep(step_id=2, step_type="play_media", parameters={"query": "result"}, dependencies=[1]),
            ],
        )

        res = executor.execute(plan, is_interrupted_func=lambda: True)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.CANCELLED)
        self.assertEqual(plan.state, TaskState.CANCELLED)
        self.assertEqual(plan.steps[0].state, TaskState.CANCELLED)
        self.assertEqual(plan.steps[1].state, TaskState.CANCELLED)
        self.assertEqual(res.context, {})
        self.assertIn("cancelled", (res.error or "").lower())

    def test_cooperative_cancellation_inter_step(self):
        """Verify that when cancellation occurs between steps, Step 1 is COMPLETED and Step 2 is CANCELLED."""
        interrupted_flag = False

        def step1_handler(params, ctx):
            nonlocal interrupted_flag
            interrupted_flag = True
            return {"step1_out": "val1"}

        def step2_handler(params, ctx):
            raise AssertionError("Step 2 handler must never be executed after cancellation!")

        executor = PlanExecutor({"s1": step1_handler, "s2": step2_handler})
        plan = TaskPlan(
            task_id="t_cancel_inter",
            original_request="cancel inter step",
            steps=[
                TaskStep(step_id=1, step_type="s1"),
                TaskStep(step_id=2, step_type="s2", dependencies=[1]),
            ],
        )

        res = executor.execute(plan, is_interrupted_func=lambda: interrupted_flag)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.CANCELLED)
        self.assertEqual(plan.state, TaskState.CANCELLED)
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[0].result, {"step1_out": "val1"})
        self.assertEqual(plan.steps[1].state, TaskState.CANCELLED)
        self.assertIn(1, res.context)
        self.assertEqual(res.context[1]["state"], TaskState.COMPLETED)
        self.assertEqual(res.context[1]["result"], {"step1_out": "val1"})
        self.assertNotIn(2, res.context)

    def test_cooperative_cancellation_exception_tolerance(self):
        """Verify that exceptions inside is_interrupted_func are caught, logged, and treated as not interrupted."""
        call_count = 0

        def faulty_interrupted():
            nonlocal call_count
            call_count += 1
            raise RuntimeError("Hardware sensor failure in interrupt detection")

        executor = PlanExecutor({"echo": lambda p, c: {"msg": "ok"}})
        plan = TaskPlan(
            task_id="t_faulty_interrupt",
            original_request="faulty interrupt test",
            steps=[TaskStep(step_id=1, step_type="echo")],
        )

        res = executor.execute(plan, is_interrupted_func=faulty_interrupted)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(plan.state, TaskState.COMPLETED)
        self.assertEqual(res.result, {"msg": "ok"})
        self.assertGreater(call_count, 0)

    def test_step_timeout_fail_fast(self):
        """Verify that a step exceeding step_timeout transitions to FAILED and halts plan execution."""
        gate = threading.Event()

        def slow_handler(params, ctx):
            gate.wait(timeout=1.5)
            return {"data": 42}

        def downstream_handler(params, ctx):
            raise AssertionError("Downstream step must not execute after prerequisite timeout!")

        executor = PlanExecutor({"slow": slow_handler, "downstream": downstream_handler})
        plan = TaskPlan(
            task_id="t_timeout_fail_fast",
            original_request="timeout fail fast",
            steps=[
                TaskStep(step_id=1, step_type="slow"),
                TaskStep(step_id=2, step_type="downstream", dependencies=[1]),
            ],
        )

        try:
            res = executor.execute(plan, step_timeout=0.03)

            self.assertFalse(res.success)
            self.assertEqual(res.state, TaskState.FAILED)
            self.assertEqual(plan.state, TaskState.FAILED)
            self.assertEqual(plan.steps[0].state, TaskState.FAILED)
            self.assertIn("timed out after 0.03s", plan.steps[0].error)
            self.assertEqual(plan.steps[1].state, TaskState.PENDING)
            self.assertIn(1, res.context)
            self.assertEqual(res.context[1]["state"], TaskState.FAILED)
            self.assertNotIn(2, res.context)
        finally:
            gate.set()

    def test_step_timeout_stays_failed_ignoring_subsequent_cancellation(self):
        """Verify that an abandoned timed-out step stays FAILED and is not overwritten by subsequent cancellation."""
        gate = threading.Event()
        cancel_requested = False

        def timed_out_handler(params, ctx):
            gate.wait(timeout=1.5)
            return {"late": True}

        executor = PlanExecutor({"timed": timed_out_handler})
        plan = TaskPlan(
            task_id="t_timeout_override",
            original_request="timeout over cancellation",
            steps=[TaskStep(step_id=1, step_type="timed")],
        )

        try:
            res = executor.execute(
                plan,
                is_interrupted_func=lambda: cancel_requested,
                step_timeout=0.03,
            )

            # Signal cancellation after timeout has occurred
            cancel_requested = True

            self.assertFalse(res.success)
            self.assertEqual(res.state, TaskState.FAILED)
            self.assertEqual(plan.state, TaskState.FAILED)
            self.assertEqual(plan.steps[0].state, TaskState.FAILED)
            self.assertIn("timed out", plan.steps[0].error.lower())
        finally:
            gate.set()

    def test_downstream_steps_remain_pending_on_step_timeout(self):
        """Verify that on 3-step chain (1->2->3), Step 1 is COMPLETED, Step 2 is FAILED, and Step 3 is PENDING."""
        gate = threading.Event()

        def step1_ok(p, c): return {"step1": "done"}
        def step2_slow(p, c):
            gate.wait(timeout=1.5)
            return {"step2": "late"}
        def step3_never(p, c):
            raise AssertionError("Step 3 must not run")

        executor = PlanExecutor({"s1": step1_ok, "s2": step2_slow, "s3": step3_never})
        plan = TaskPlan(
            task_id="t_3step_timeout",
            original_request="3 step timeout chain",
            steps=[
                TaskStep(step_id=1, step_type="s1"),
                TaskStep(step_id=2, step_type="s2", dependencies=[1]),
                TaskStep(step_id=3, step_type="s3", dependencies=[2]),
            ],
        )

        try:
            res = executor.execute(plan, step_timeout=0.03)

            self.assertFalse(res.success)
            self.assertEqual(res.state, TaskState.FAILED)
            self.assertEqual(plan.state, TaskState.FAILED)
            self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
            self.assertEqual(plan.steps[1].state, TaskState.FAILED)
            self.assertEqual(plan.steps[2].state, TaskState.PENDING)
            self.assertIn(1, res.context)
            self.assertEqual(res.context[1]["state"], TaskState.COMPLETED)
            self.assertIn(2, res.context)
            self.assertEqual(res.context[2]["state"], TaskState.FAILED)
            self.assertNotIn(3, res.context)
        finally:
            gate.set()

    def test_late_result_isolation_strict(self):
        """Strict verification that an abandoned worker thread cannot mutate plan or result state."""
        handler_gate = threading.Event()
        worker_started = threading.Event()

        def slow_handler(params, ctx):
            worker_started.set()
            # Bounded wait on gate to prevent test hangs if failure occurs
            handler_gate.wait(timeout=1.5)
            return {"late_mutation_key": "unauthorized_data"}

        executor = PlanExecutor(
            handlers={
                "slow_step": slow_handler,
                "downstream_step": lambda p, c: {"downstream": "ran"},
            }
        )

        plan = TaskPlan(
            task_id="t_strict_late_result",
            original_request="late result isolation verification",
            steps=[
                TaskStep(step_id=1, step_type="slow_step"),
                TaskStep(step_id=2, step_type="downstream_step", dependencies=[1]),
            ],
        )

        # 1 & 2. Execute with short timeout and allow executor to time out and return
        result = executor.execute(plan, step_timeout=0.03)

        self.assertFalse(result.success)
        self.assertEqual(result.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertEqual(plan.steps[1].state, TaskState.PENDING)

        # 3. Snapshot plan.to_dict() and observable execution result state
        plan_snapshot_before = plan.to_dict()
        res_snapshot_before = result.to_dict()
        res_context_before = deepcopy(result.context)
        res_result_before = deepcopy(result.result)
        res_state_before = result.state
        res_success_before = result.success
        res_error_before = result.error

        # 4. Release the handler
        handler_gate.set()

        # 5. Wait briefly, maximum wait approximately one second
        time.sleep(0.1)

        # 6. Snapshot the same values again
        plan_snapshot_after = plan.to_dict()
        res_snapshot_after = result.to_dict()
        res_context_after = deepcopy(result.context)
        res_result_after = deepcopy(result.result)
        res_state_after = result.state
        res_success_after = result.success
        res_error_after = result.error

        # 7. Assert that no attribute of the plan or execution result changed after executor returned
        self.assertEqual(plan_snapshot_before, plan_snapshot_after)
        self.assertEqual(res_snapshot_before, res_snapshot_after)
        self.assertEqual(res_context_before, res_context_after)
        self.assertEqual(res_result_before, res_result_after)
        self.assertEqual(res_state_before, res_state_after)
        self.assertEqual(res_success_before, res_success_after)
        self.assertEqual(res_error_before, res_error_after)

        # 8. Assert that late result never entered execution context and no downstream step ran
        self.assertNotIn("late_mutation_key", str(result.context))
        self.assertNotIn("unauthorized_data", str(result.context))
        self.assertNotIn(2, result.context)
        self.assertEqual(plan.steps[1].state, TaskState.PENDING)

        # Assert that no non-daemon worker threads leak
        non_daemon_threads = [
            t for t in threading.enumerate()
            if not t.daemon and t != threading.main_thread()
        ]
        self.assertEqual(len(non_daemon_threads), 0, f"Non-daemon thread leaked: {non_daemon_threads}")

    def test_abandoned_worker_cap_enforcement(self):
        """Verify that when abandoned worker cap is reached, execution is refused with clear failure."""
        block_gate = threading.Event()

        def hanging_handler(params, ctx):
            # Bounded wait to prevent eternal test hang
            block_gate.wait(timeout=2.0)
            return {"status": "eventually_done"}

        executor = PlanExecutor(
            handlers={"hanging": hanging_handler},
            abandoned_worker_cap=2,
        )
        self.assertEqual(executor.abandoned_worker_cap, 2)
        self.assertEqual(executor.abandoned_worker_count, 0)

        try:
            # Execution 1: times out, worker 1 abandoned
            p1 = TaskPlan(task_id="t_cap_1", original_request="cap 1", steps=[TaskStep(step_id=1, step_type="hanging")])
            r1 = executor.execute(p1, step_timeout=0.02)
            self.assertFalse(r1.success)
            self.assertEqual(r1.state, TaskState.FAILED)
            self.assertEqual(executor.abandoned_worker_count, 1)

            # Execution 2: times out, worker 2 abandoned (reaches cap of 2)
            p2 = TaskPlan(task_id="t_cap_2", original_request="cap 2", steps=[TaskStep(step_id=1, step_type="hanging")])
            r2 = executor.execute(p2, step_timeout=0.02)
            self.assertFalse(r2.success)
            self.assertEqual(r2.state, TaskState.FAILED)
            self.assertEqual(executor.abandoned_worker_count, 2)

            # Execution 3: cap reached -> must refuse to start another timed execution
            p3 = TaskPlan(task_id="t_cap_3", original_request="cap 3", steps=[TaskStep(step_id=1, step_type="hanging")])
            r3 = executor.execute(p3, step_timeout=0.02)
            self.assertFalse(r3.success)
            self.assertEqual(r3.state, TaskState.FAILED)
            self.assertIn("Abandoned worker cap (2) reached", r3.error)
            self.assertEqual(p3.state, TaskState.FAILED)
            self.assertEqual(p3.steps[0].state, TaskState.FAILED)
            # Worker count must not exceed 2 because execution 3 was refused without spawning a new worker
            self.assertEqual(executor.abandoned_worker_count, 2)

        finally:
            block_gate.set()

    def test_abandoned_worker_pruning(self):
        """Verify finished abandoned workers are pruned from tracking list."""
        finish_gate = threading.Event()

        def delayed_handler(params, ctx):
            finish_gate.wait(timeout=1.0)
            return {"ok": True}

        executor = PlanExecutor(handlers={"delay": delayed_handler}, abandoned_worker_cap=2)
        p = TaskPlan(task_id="t_prune", original_request="prune", steps=[TaskStep(step_id=1, step_type="delay")])
        r = executor.execute(p, step_timeout=0.02)
        self.assertFalse(r.success)
        self.assertEqual(executor.abandoned_worker_count, 1)

        # Release handler and allow thread to terminate
        finish_gate.set()
        time.sleep(0.05)

        # Prune and verify count is 0
        executor._prune_abandoned_workers()
        self.assertEqual(executor.abandoned_worker_count, 0)

    def test_no_timeout_baseline_behavior_identical(self):
        """Verify that untimed execution executes synchronously in-thread identically to baseline."""
        call_threads = []

        def tracking_handler(params, ctx):
            call_threads.append(threading.current_thread())
            return {"track": "ok"}

        executor = PlanExecutor({"track": tracking_handler})
        plan = TaskPlan(
            task_id="t_notimeout_baseline",
            original_request="baseline equivalence",
            steps=[TaskStep(step_id=1, step_type="track")],
        )

        res = executor.execute(plan)

        self.assertTrue(res.success)
        self.assertEqual(res.state, TaskState.COMPLETED)
        self.assertEqual(len(call_threads), 1)
        # Handler executed synchronously on caller thread, zero background worker threads spawned
        self.assertEqual(call_threads[0], threading.current_thread())
        self.assertEqual(executor.abandoned_worker_count, 0)

    def test_result_deepcopy_blocked_past_deadline_returns_bounded(self):
        """Verify that a handler returning an object whose deepcopy blocks past deadline does not block executor."""
        copy_block_gate = threading.Event()

        class BlockingPayload:
            def __init__(self, gate: threading.Event):
                self.gate = gate
                self.data = "payload"

            def __deepcopy__(self, memo):
                # Block on event with finite timeout to prevent infinite test hangs
                self.gate.wait(timeout=2.0)
                return BlockingPayload(self.gate)

        def blocking_copy_handler(params, ctx):
            return BlockingPayload(copy_block_gate)

        executor = PlanExecutor(handlers={"blocking_copy": blocking_copy_handler})
        plan = TaskPlan(
            task_id="t_block_dc",
            original_request="test blocked deepcopy",
            steps=[TaskStep(step_id=1, step_type="blocking_copy")],
        )

        start_time = time.time()
        # Execute with 0.04s timeout
        res = executor.execute(plan, step_timeout=0.04)
        elapsed = time.time() - start_time

        # Executor must return boundedly without waiting for deepcopy to unblock (must be well under the 2.0s block)
        self.assertLess(elapsed, 0.5)
        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertIn("timed out after 0.04s", res.error)

        # Snapshot result before unblocking
        context_before = deepcopy(res.context)

        # Cleanly release the worker so thread can exit
        copy_block_gate.set()
        time.sleep(0.05)

        # Confirm late worker did not mutate returned execution context or plan state
        self.assertEqual(res.context, context_before)
        self.assertEqual(plan.state, TaskState.FAILED)

    def test_concurrent_worker_cap_enforcement_multithreaded(self):
        """Verify that multiple concurrent execute() calls atomically enforce the worker cap."""
        handler_gate = threading.Event()
        worker_0_entered = threading.Event()
        worker_1_entered = threading.Event()
        started_count = 0
        count_lock = threading.Lock()

        def blocking_worker(params, ctx):
            nonlocal started_count
            with count_lock:
                started_count += 1
                curr = started_count
            if curr == 1:
                worker_0_entered.set()
            elif curr == 2:
                worker_1_entered.set()
            handler_gate.wait(timeout=2.0)
            return {"status": "ok"}

        executor = PlanExecutor(
            handlers={"block": blocking_worker, "done": lambda p, c: {"status": "success"}},
            abandoned_worker_cap=2,
        )

        results = [None, None, None]
        exceptions = [None, None, None]

        def runner(idx):
            p = TaskPlan(
                task_id=f"t_concurrent_{idx}",
                original_request=f"concurrent {idx}",
                steps=[TaskStep(step_id=1, step_type="block")],
            )
            try:
                results[idx] = executor.execute(p, step_timeout=2.0)
            except Exception as e:
                exceptions[idx] = e

        threads = [threading.Thread(target=runner, args=(i,), daemon=True) for i in range(3)]

        try:
            # Start Thread 0 and Thread 1 (they should consume cap of 2)
            threads[0].start()
            threads[1].start()

            # Wait for both workers to enter handler
            worker_0_entered.wait(timeout=1.0)
            worker_1_entered.wait(timeout=1.0)

            # Thread 2 attempts to execute concurrently while cap of 2 is fully active
            threads[2].start()
            threads[2].join(timeout=1.0)

            # Thread 2 must have completed and been refused execution
            self.assertIsNotNone(results[2])
            self.assertFalse(results[2].success)
            self.assertEqual(results[2].state, TaskState.FAILED)
            self.assertIn("Abandoned worker cap (2) reached", results[2].error)

            # Started count in handler must be exactly 2, never 3
            with count_lock:
                self.assertEqual(started_count, 2)

            # Active worker count must be 2
            self.assertEqual(executor.active_worker_count, 2)
            self.assertEqual(executor.total_tracked_workers, 2)

        finally:
            # Release handler gate so workers 0 and 1 can complete
            handler_gate.set()
            threads[0].join(timeout=1.0)
            threads[1].join(timeout=1.0)

        # Both workers 0 and 1 must succeed
        self.assertIsNotNone(results[0])
        self.assertIsNotNone(results[1])
        self.assertTrue(results[0].success)
        self.assertTrue(results[1].success)

        # Both reservations released
        self.assertEqual(executor.active_worker_count, 0)
        self.assertEqual(executor.abandoned_worker_count, 0)
        self.assertEqual(executor.total_tracked_workers, 0)

        # Capacity fully restored: a new execution can now run and succeed
        p_new = TaskPlan(task_id="t_new", original_request="new", steps=[TaskStep(step_id=1, step_type="done")])
        r_new = executor.execute(p_new, step_timeout=0.5)
        self.assertTrue(r_new.success)

    def test_thread_start_failure_does_not_leak_capacity(self):
        """Verify that if worker_thread.start() raises an exception, the reserved capacity is released."""
        from unittest.mock import patch

        executor = PlanExecutor(abandoned_worker_cap=1)
        self.assertEqual(executor.active_worker_count, 0)
        self.assertEqual(executor.total_tracked_workers, 0)

        plan = TaskPlan(
            task_id="t_start_fail",
            original_request="simulate start failure",
            steps=[TaskStep(step_id=1, step_type="web_search")],
        )

        with patch.object(threading.Thread, "start", side_effect=RuntimeError("System thread limit reached")):
            res = executor.execute(plan, step_timeout=0.5)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertIn("Failed to start worker thread for step 1: System thread limit reached", res.error)

        # Capacity must be clean and not leaked
        self.assertEqual(executor.active_worker_count, 0)
        self.assertEqual(executor.abandoned_worker_count, 0)
        self.assertEqual(executor.total_tracked_workers, 0)

        # Subsequent execution succeeds normally
        plan2 = TaskPlan(
            task_id="t_subsequent_ok",
            original_request="subsequent ok",
            steps=[TaskStep(step_id=1, step_type="web_search")],
        )
        res2 = executor.execute(plan2, step_timeout=0.5)
        self.assertTrue(res2.success)

    def test_cancellation_at_final_step_completion_single_step(self):
        """Verify that when cancellation arrives right as a single final step finishes, plan is CANCELLED and step is COMPLETED."""
        interrupted_flag = False

        def handler_single(params, ctx):
            nonlocal interrupted_flag
            # Handler completes normally, then flag is flipped
            interrupted_flag = True
            return {"data": "single_step_done"}

        executor = PlanExecutor(handlers={"single": handler_single})
        plan = TaskPlan(
            task_id="t_final_cancel_1",
            original_request="single final cancel",
            steps=[TaskStep(step_id=1, step_type="single")],
        )

        res = executor.execute(plan, is_interrupted_func=lambda: interrupted_flag, step_timeout=0.5)

        # Plan marked CANCELLED
        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.CANCELLED)
        self.assertEqual(plan.state, TaskState.CANCELLED)
        self.assertEqual(plan.error, "Execution cancelled by user")

        # Step 1 was executed and remains COMPLETED
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[0].result, {"data": "single_step_done"})

        # Step 1's completed result is preserved in ExecutionResult.result and plan.final_result
        self.assertEqual(res.result, {"data": "single_step_done"})
        self.assertEqual(plan.final_result, {"data": "single_step_done"})
        self.assertEqual(res.context[1]["result"], {"data": "single_step_done"})

    def test_cancellation_at_final_step_completion_multi_step(self):
        """Verify that when cancellation arrives as the last step in a multi-step plan finishes, both steps remain COMPLETED and plan is CANCELLED."""
        interrupted_flag = False

        def h1(params, ctx):
            return {"step": 1}

        def h2(params, ctx):
            nonlocal interrupted_flag
            interrupted_flag = True
            return {"step": 2}

        executor = PlanExecutor(handlers={"h1": h1, "h2": h2})
        plan = TaskPlan(
            task_id="t_final_cancel_multi",
            original_request="multi final cancel",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2", dependencies=[1]),
            ],
        )

        res = executor.execute(plan, is_interrupted_func=lambda: interrupted_flag, step_timeout=0.5)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.CANCELLED)
        self.assertEqual(plan.state, TaskState.CANCELLED)
        self.assertEqual(plan.error, "Execution cancelled by user")

        # Both steps completed and are preserved as COMPLETED
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[1].state, TaskState.COMPLETED)

        # Context contains both results and final_result reflects last completed step
        self.assertEqual(res.result, {"step": 2})
        self.assertEqual(plan.final_result, {"step": 2})
        self.assertEqual(res.context[1]["result"], {"step": 1})
        self.assertEqual(res.context[2]["result"], {"step": 2})

    def test_completed_results_remain_available_when_cancelled_between_steps(self):
        """Verify completed results remain available when plan is cancelled before subsequent step."""
        step1_done = False

        def h1(params, ctx):
            nonlocal step1_done
            step1_done = True
            return {"step1": "preserved"}

        def h2(params, ctx):
            return {"step2": "never_run"}

        executor = PlanExecutor(handlers={"h1": h1, "h2": h2})
        plan = TaskPlan(
            task_id="t_inter_cancel_preserves",
            original_request="preserve completed results",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2", dependencies=[1]),
            ],
        )

        # Interrupt as soon as step 1 is done
        res = executor.execute(plan, is_interrupted_func=lambda: step1_done, step_timeout=0.5)

        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.CANCELLED)
        self.assertEqual(plan.state, TaskState.CANCELLED)
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[1].state, TaskState.CANCELLED)

        # Completed result is preserved on res.result and plan.final_result
        self.assertEqual(res.result, {"step1": "preserved"})
        self.assertEqual(plan.final_result, {"step1": "preserved"})
        self.assertEqual(res.context[1]["result"], {"step1": "preserved"})

    def test_parameter_copy_failure_does_not_leak_capacity(self):
        """Verify that parameter deepcopy failure halts execution, marks step/plan FAILED, and does not leak worker capacity."""
        class FailingParamPayload:
            def __deepcopy__(self, memo):
                raise TypeError("Deliberate parameter-copy failure")

        def h1(params, ctx):
            return {"status": "h1_ok"}

        def h2(params, ctx):
            return {"status": "h2_ok"}

        executor = PlanExecutor(handlers={"h1": h1, "h2": h2})
        plan = TaskPlan(
            task_id="t_param_copy_fail",
            original_request="test param copy failure",
            steps=[
                TaskStep(
                    step_id=1,
                    step_type="h1",
                    parameters={"bad_param": FailingParamPayload()},
                ),
                TaskStep(
                    step_id=2,
                    step_type="h2",
                    dependencies=[1],
                ),
            ],
        )

        active_before = executor.active_worker_count
        abandoned_before = executor.abandoned_worker_count
        total_before = executor.total_tracked_workers

        res = executor.execute(plan, step_timeout=0.5)

        # ExecutionResult & Plan failure assertions
        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertIn("Failed to copy parameters for step 1", res.error)
        self.assertIn("Deliberate parameter-copy failure", res.error)

        # Step state progression: active step FAILED, downstream step PENDING
        self.assertEqual(plan.steps[0].state, TaskState.FAILED)
        self.assertEqual(plan.steps[1].state, TaskState.PENDING)

        # Worker count invariants: no capacity leaked
        self.assertEqual(executor.active_worker_count, active_before)
        self.assertEqual(executor.abandoned_worker_count, abandoned_before)
        self.assertEqual(executor.total_tracked_workers, total_before)

        # Subsequent timed execution on the same executor succeeds
        subsequent_plan = TaskPlan(
            task_id="t_param_copy_subsequent",
            original_request="subsequent timed execution",
            steps=[TaskStep(step_id=1, step_type="h1", parameters={"val": 42})],
        )
        sub_res = executor.execute(subsequent_plan, step_timeout=0.5)
        self.assertTrue(sub_res.success)
        self.assertEqual(sub_res.state, TaskState.COMPLETED)
        self.assertEqual(subsequent_plan.state, TaskState.COMPLETED)
        self.assertEqual(sub_res.result, {"status": "h1_ok"})

    def test_context_copy_failure_does_not_leak_capacity(self):
        """Verify that context deepcopy failure halts execution, leaves earlier steps COMPLETED, and does not leak worker capacity.

        Trigger mechanism:
        Step results are deep-copied when stored in execution context (Call #1).
        When the subsequent step executes, the entire context dictionary is deep-copied
        prior to worker reservation (Call #2).
        An object that always raises in __deepcopy__ would fail in Step 1 itself when the
        handler result is copied, never reaching Step 2's context-copy operation.
        Using CountedContextCopyPayload with a shared tracker dict ensures Call #1
        succeeds during Step 1 result storage, but Call #2 raises during Step 2's
        pre-worker deepcopy(context), cleanly isolating the context-copy failure path.
        """
        copy_tracker = {"count": 0}

        class CountedContextCopyPayload:
            def __init__(self, tracker: Dict[str, int]):
                self.tracker = tracker

            def __deepcopy__(self, memo):
                self.tracker["count"] += 1
                if self.tracker["count"] > 1:
                    raise RuntimeError("Deliberate context-copy failure on subsequent deepcopy")
                new_inst = CountedContextCopyPayload(self.tracker)
                memo[id(self)] = new_inst
                return new_inst

        def h1(params, ctx):
            return CountedContextCopyPayload(copy_tracker)

        def h2(params, ctx):
            return {"status": "h2_ok"}

        def h3(params, ctx):
            return {"status": "h3_ok"}

        executor = PlanExecutor(handlers={"h1": h1, "h2": h2, "h3": h3})
        plan = TaskPlan(
            task_id="t_context_copy_fail",
            original_request="test context copy failure",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2", dependencies=[1]),
                TaskStep(step_id=3, step_type="h3", dependencies=[2]),
            ],
        )

        active_before = executor.active_worker_count
        abandoned_before = executor.abandoned_worker_count
        total_before = executor.total_tracked_workers

        res = executor.execute(plan, step_timeout=0.5)

        # ExecutionResult & Plan failure assertions
        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.FAILED)
        self.assertEqual(plan.state, TaskState.FAILED)
        self.assertIn("Failed to copy context for step 2", res.error)
        self.assertIn("Deliberate context-copy failure on subsequent deepcopy", res.error)

        # Verify call counter confirmed the failure happened on call #2 (context copy)
        self.assertEqual(copy_tracker["count"], 2)

        # Step state progression:
        # Step 1 succeeded before Step 2 failed -> remains COMPLETED
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        # Step 2 failed during input-context deepcopy -> FAILED
        self.assertEqual(plan.steps[1].state, TaskState.FAILED)
        # Step 3 downstream step was never started -> remains PENDING
        self.assertEqual(plan.steps[2].state, TaskState.PENDING)

        # Worker count invariants: no capacity leaked
        self.assertEqual(executor.active_worker_count, active_before)
        self.assertEqual(executor.abandoned_worker_count, abandoned_before)
        self.assertEqual(executor.total_tracked_workers, total_before)

        # Subsequent timed execution on the same executor succeeds
        subsequent_plan = TaskPlan(
            task_id="t_context_copy_subsequent",
            original_request="subsequent timed execution",
            steps=[TaskStep(step_id=1, step_type="h2")],
        )
        sub_res = executor.execute(subsequent_plan, step_timeout=0.5)
        self.assertTrue(sub_res.success)
        self.assertEqual(sub_res.state, TaskState.COMPLETED)
        self.assertEqual(subsequent_plan.state, TaskState.COMPLETED)
        self.assertEqual(sub_res.result, {"status": "h2_ok"})

    def test_race_b_cancellation_after_worker_done_preserves_completed_step_and_cancels_plan(self):
        """Verify Race B: cancellation arriving after worker finishes preserves completed step result and cancels plan.

        Execution boundary:
        Step 1 executes in a timed daemon worker thread. When the handler completes its work,
        it flips the cooperative interruption flag as part of returning its payload.
        The worker thread completes deepcopy of the result, marks worker_outcome['completed']=True,
        and triggers worker_done.set().
        The caller's wait loop exits because worker_done is set.
        Under handoff_lock, the step result is accepted and Step 1 legally transitions to COMPLETED.
        When the executor reaches the inter-step boundary (before Step 2 starts), it observes
        the cooperative cancellation flag. Step 2 transitions from PENDING to CANCELLED, and the
        overall plan transitions to CANCELLED.
        Step 1's completed result is preserved in context and on plan.final_result / res.result.
        Worker capacity is fully reclaimed with zero leaks.
        """
        interrupted = False

        def h1(params, ctx):
            nonlocal interrupted
            # Worker produces valid result and signals cancellation as part of completion
            interrupted = True
            return {"step1_output": "retained_data"}

        def h2(params, ctx):
            raise AssertionError("Step 2 must never run when cancelled after Step 1!")

        executor = PlanExecutor(handlers={"h1": h1, "h2": h2})
        plan = TaskPlan(
            task_id="t_race_b_cancel",
            original_request="test race b cancellation",
            steps=[
                TaskStep(step_id=1, step_type="h1"),
                TaskStep(step_id=2, step_type="h2", dependencies=[1]),
            ],
        )

        active_before = executor.active_worker_count
        abandoned_before = executor.abandoned_worker_count
        total_before = executor.total_tracked_workers

        res = executor.execute(plan, is_interrupted_func=lambda: interrupted, step_timeout=0.5)

        # Plan & ExecutionResult assertions: cancelled with preserved final result
        self.assertFalse(res.success)
        self.assertEqual(res.state, TaskState.CANCELLED)
        self.assertEqual(plan.state, TaskState.CANCELLED)
        self.assertEqual(plan.error, "Execution cancelled by user")
        self.assertEqual(res.result, {"step1_output": "retained_data"})
        self.assertEqual(plan.final_result, {"step1_output": "retained_data"})

        # Step state progression:
        # Step 1 was completed by worker before cancellation was acknowledged -> COMPLETED
        self.assertEqual(plan.steps[0].state, TaskState.COMPLETED)
        self.assertEqual(plan.steps[0].result, {"step1_output": "retained_data"})
        self.assertIn(1, res.context)
        self.assertEqual(res.context[1]["state"], TaskState.COMPLETED)
        self.assertEqual(res.context[1]["result"], {"step1_output": "retained_data"})

        # Step 2 was never started -> CANCELLED
        self.assertEqual(plan.steps[1].state, TaskState.CANCELLED)
        self.assertNotIn(2, res.context)

        # Worker capacity accounting: zero leaks
        self.assertEqual(executor.active_worker_count, active_before)
        self.assertEqual(executor.abandoned_worker_count, abandoned_before)
        self.assertEqual(executor.total_tracked_workers, total_before)

        # Subsequent timed execution on same executor succeeds
        subsequent_plan = TaskPlan(
            task_id="t_race_b_subsequent",
            original_request="subsequent timed execution",
            steps=[TaskStep(step_id=1, step_type="h1")],
        )
        # Reset interruption flag for subsequent execution
        interrupted = False
        sub_res = executor.execute(subsequent_plan, step_timeout=0.5)
        self.assertTrue(sub_res.success)
        self.assertEqual(sub_res.state, TaskState.COMPLETED)
        self.assertEqual(subsequent_plan.state, TaskState.COMPLETED)
        self.assertEqual(sub_res.result, {"step1_output": "retained_data"})


if __name__ == "__main__":
    unittest.main()
