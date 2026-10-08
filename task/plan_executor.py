"""ARIS Phase 10.2 — Sequential Plan Executor & Context Engine.

Provides PlanExecutor for deterministic, fail-fast execution of validated TaskPlans.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import logging
from typing import Any, Callable, Dict, List, Optional

from task.mock_handlers import get_default_mock_handlers
from task.task_models import (
    PlanValidationError,
    TaskPlan,
    TaskState,
    TaskStep,
)

logger = logging.getLogger("ARIS.PlanExecutor")


@dataclass
class ExecutionResult:
    """Structured result returned by PlanExecutor after executing a TaskPlan."""

    success: bool
    task_id: str
    state: TaskState
    result: Optional[Any] = None
    error: Optional[str] = None
    context: Dict[int, Dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert ExecutionResult to serializable dictionary."""
        return {
            "success": self.success,
            "task_id": self.task_id,
            "state": self.state.value,
            "result": deepcopy(self.result) if self.result is not None else None,
            "error": self.error,
            "context": deepcopy(self.context),
        }


class PlanExecutor:
    """Deterministic, fail-fast execution engine for validated TaskPlans.

    Responsibilities:
    1. Validates structural and DAG invariants before starting execution.
    2. Sequentially executes steps in dependency-safe topological order.
    3. Maintains structured inter-step result context without string templating.
    4. Enforces fail-fast behavior: halts immediately on any step failure.
    5. Updates step and plan lifecycle states accurately.
    """

    def __init__(
        self,
        handlers: Optional[Dict[str, Callable[[Dict[str, Any], Dict[int, Any]], Any]]] = None,
    ):
        """Initialize PlanExecutor with capability handlers.

        Args:
            handlers: Dictionary mapping step_type strings to callable handlers.
                      Defaults to standard deterministic mock handlers.
        """
        self._handlers: Dict[str, Callable[[Dict[str, Any], Dict[int, Any]], Any]] = (
            handlers if handlers is not None else get_default_mock_handlers()
        )

    @property
    def registered_step_types(self) -> List[str]:
        """Return list of registered step type capability names."""
        return sorted(list(self._handlers.keys()))

    def register_handler(
        self,
        step_type: str,
        handler: Callable[[Dict[str, Any], Dict[int, Any]], Any],
    ) -> None:
        """Register or override a capability handler."""
        if not step_type or not isinstance(step_type, str):
            raise ValueError("step_type must be a non-empty string")
        if not callable(handler):
            raise TypeError(f"Handler for '{step_type}' must be callable")
        self._handlers[step_type.strip()] = handler

    def execute(self, plan: TaskPlan) -> ExecutionResult:
        """Execute a TaskPlan deterministically and sequentially.

        Args:
            plan: TaskPlan instance to execute.

        Returns:
            ExecutionResult: Final outcome containing success flag, state, result, and context.
        """
        context: Dict[int, Dict[str, Any]] = {}

        # 1. State check: only PENDING plans can begin execution
        if plan.state != TaskState.PENDING:
            err = f"Cannot execute plan in state: {plan.state.value}"
            logger.warning(f"TaskPlan {plan.task_id} rejected: {err}")
            return ExecutionResult(
                success=False,
                task_id=plan.task_id,
                state=plan.state,
                error=err,
                context=context,
            )

        # 2. Pre-execution Structural & DAG Validation
        try:
            plan.validate()
        except PlanValidationError as val_err:
            error_msg = f"Validation failed: {str(val_err)}"
            logger.error(f"TaskPlan {plan.task_id} failed validation: {error_msg}")
            plan.error = error_msg
            # Transition to RUNNING then FAILED to respect state machine
            try:
                plan.transition_to(TaskState.RUNNING)
                plan.transition_to(TaskState.FAILED)
            except Exception:
                plan.state = TaskState.FAILED
            return ExecutionResult(
                success=False,
                task_id=plan.task_id,
                state=TaskState.FAILED,
                error=error_msg,
                context=context,
            )

        # 3. Transition TaskPlan to RUNNING
        plan.transition_to(TaskState.RUNNING)

        # 4. Compute Dependency Topological Order
        sorted_steps = self._topological_sort(plan.steps)

        # 5. Sequential Step Execution Loop
        for step in sorted_steps:
            # A. Dependency Verification
            for dep_id in step.dependencies:
                dep_data = context.get(dep_id)
                if not dep_data or dep_data.get("state") != TaskState.COMPLETED:
                    error_msg = f"Prerequisite dependency step {dep_id} was not completed"
                    logger.error(f"Step {step.step_id} failed dependency check: {error_msg}")
                    step.error = error_msg
                    step.transition_to(TaskState.RUNNING)
                    step.transition_to(TaskState.FAILED)
                    plan.error = error_msg
                    plan.transition_to(TaskState.FAILED)
                    return ExecutionResult(
                        success=False,
                        task_id=plan.task_id,
                        state=TaskState.FAILED,
                        error=error_msg,
                        context=context,
                    )

            # B. Handler Lookup
            handler = self._handlers.get(step.step_type)
            if not handler:
                error_msg = f"Unknown step type: '{step.step_type}'"
                logger.error(f"Step {step.step_id} execution aborted: {error_msg}")
                step.error = error_msg
                step.transition_to(TaskState.RUNNING)
                step.transition_to(TaskState.FAILED)
                plan.error = error_msg
                plan.transition_to(TaskState.FAILED)
                return ExecutionResult(
                    success=False,
                    task_id=plan.task_id,
                    state=TaskState.FAILED,
                    error=error_msg,
                    context=context,
                )

            # C. Transition Step to RUNNING
            step.transition_to(TaskState.RUNNING)

            # D. Execute Step Handler (Fail-Fast Boundary)
            try:
                result_payload = handler(deepcopy(step.parameters), deepcopy(context))
                copied_result = deepcopy(result_payload)
                context[step.step_id] = {
                    "step_id": step.step_id,
                    "step_type": step.step_type,
                    "state": TaskState.COMPLETED,
                    "result": copied_result,
                }
                step.result = result_payload
                step.transition_to(TaskState.COMPLETED)
            except Exception as exc:
                error_msg = f"Handler failure in '{step.step_type}': {str(exc)}"
                logger.error(f"Step {step.step_id} encountered exception: {error_msg}")
                step.error = error_msg
                step.transition_to(TaskState.FAILED)
                context[step.step_id] = {
                    "step_id": step.step_id,
                    "step_type": step.step_type,
                    "state": TaskState.FAILED,
                    "error": error_msg,
                }
                plan.error = error_msg
                plan.transition_to(TaskState.FAILED)
                return ExecutionResult(
                    success=False,
                    task_id=plan.task_id,
                    state=TaskState.FAILED,
                    error=error_msg,
                    context=context,
                )

        # 6. All Steps Succeeded -> Mark Plan COMPLETED
        plan.transition_to(TaskState.COMPLETED)
        last_step_result = context[sorted_steps[-1].step_id]["result"] if sorted_steps else None
        plan.final_result = last_step_result

        return ExecutionResult(
            success=True,
            task_id=plan.task_id,
            state=TaskState.COMPLETED,
            result=last_step_result,
            context=context,
        )

    def _topological_sort(self, steps: List[TaskStep]) -> List[TaskStep]:
        """Sort steps topologically by dependencies while preserving stable order."""
        step_map: Dict[int, TaskStep] = {s.step_id: s for s in steps}
        in_degree: Dict[int, int] = {s.step_id: len(s.dependencies) for s in steps}
        adj: Dict[int, List[int]] = {s.step_id: [] for s in steps}

        for s in steps:
            for dep in s.dependencies:
                adj[dep].append(s.step_id)

        # Stable initial queue in step order
        queue: List[int] = [s.step_id for s in steps if in_degree[s.step_id] == 0]
        sorted_steps: List[TaskStep] = []

        while queue:
            curr_id = queue.pop(0)
            sorted_steps.append(step_map[curr_id])
            for neighbor_id in adj[curr_id]:
                in_degree[neighbor_id] -= 1
                if in_degree[neighbor_id] == 0:
                    queue.append(neighbor_id)

        return sorted_steps
