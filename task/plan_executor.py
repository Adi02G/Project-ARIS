"""ARIS Phase 10.2 / 10.7 — Sequential Plan Executor & Context Engine.

Provides PlanExecutor for deterministic, fail-fast execution of validated TaskPlans.
Supports cooperative interruption and bounded step timeouts.

NOTE ON TIMEOUT BEHAVIOR:
A timeout stops waiting for the handler result; it does not forcibly kill the
running worker thread (which in CPython cannot be done safely without risking
interpreter corruption, deadlocks on native locks, or memory leaks). A stuck or
long-running handler in an abandoned worker thread may still perform side effects
in the background. Abandoned workers are tracked and bounded by an explicit cap.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.tool_security import ToolSecurityError, validate_tool_arguments, validate_tool_authorization
from task.mock_handlers import get_default_mock_handlers
from task.task_models import (
    PlanValidationError,
    TaskPlan,
    TaskState,
    TaskStep,
)

logger = logging.getLogger("ARIS.PlanExecutor")

DEFAULT_ABANDONED_WORKER_CAP = 10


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
    6. Supports cooperative interruption via non-blocking callbacks.
    7. Supports bounded step timeouts with daemon worker handoffs and abandoned worker caps.

    Timeout Behavior:
    A timeout stops waiting for a step result and marks the step FAILED; it does not
    forcibly kill the underlying execution thread. Abandoned worker threads are bounded
    by abandoned_worker_cap.
    """

    def __init__(
        self,
        handlers: Optional[Dict[str, Callable[[Dict[str, Any], Dict[int, Any]], Any]]] = None,
        default_step_timeout: Optional[float] = None,
        abandoned_worker_cap: int = DEFAULT_ABANDONED_WORKER_CAP,
    ):
        """Initialize PlanExecutor with capability handlers and timeout configuration.

        Args:
            handlers: Dictionary mapping step_type strings to callable handlers.
                      Defaults to standard deterministic mock handlers.
            default_step_timeout: Optional default execution timeout in seconds per step.
            abandoned_worker_cap: Maximum number of active abandoned worker threads permitted
                                  before new timed executions are refused (default: 10).
        """
        self._handlers: Dict[str, Callable[[Dict[str, Any], Dict[int, Any]], Any]] = (
            handlers if handlers is not None else get_default_mock_handlers()
        )
        self.default_step_timeout: Optional[float] = default_step_timeout
        self.abandoned_worker_cap: int = abandoned_worker_cap
        self._abandoned_workers: List[threading.Thread] = []
        self._active_timed_workers: int = 0
        self._workers_lock = threading.Lock()

    @property
    def registered_step_types(self) -> List[str]:
        """Return list of registered step type capability names."""
        return sorted(list(self._handlers.keys()))

    @property
    def active_worker_count(self) -> int:
        """Return number of currently active timed worker reservations."""
        with self._workers_lock:
            return self._active_timed_workers

    @property
    def abandoned_worker_count(self) -> int:
        """Return the number of abandoned worker threads that are currently alive."""
        with self._workers_lock:
            self._abandoned_workers = [t for t in self._abandoned_workers if t.is_alive()]
            return len(self._abandoned_workers)

    @property
    def total_tracked_workers(self) -> int:
        """Return total active worker reservations plus alive abandoned workers."""
        with self._workers_lock:
            self._abandoned_workers = [t for t in self._abandoned_workers if t.is_alive()]
            return len(self._abandoned_workers) + self._active_timed_workers

    def _prune_abandoned_workers(self) -> None:
        """Prune finished worker threads from the abandoned list."""
        with self._workers_lock:
            self._abandoned_workers = [t for t in self._abandoned_workers if t.is_alive()]

    @staticmethod
    def _is_interrupted(is_interrupted_func: Optional[Callable[[], bool]]) -> bool:
        """Safely poll cooperative interruption callback without raising exceptions."""
        if not is_interrupted_func or not callable(is_interrupted_func):
            return False
        try:
            return bool(is_interrupted_func())
        except Exception as exc:
            logger.warning(f"is_interrupted_func raised exception: {exc}; treating as not interrupted")
            return False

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

    def execute(
        self,
        plan: TaskPlan,
        is_interrupted_func: Optional[Callable[[], bool]] = None,
        step_timeout: Optional[float] = None,
        client_scopes: Optional[Iterable[str]] = None,
    ) -> ExecutionResult:
        """Execute a TaskPlan deterministically and sequentially.

        Supports cooperative interruption via is_interrupted_func and bounded
        per-step timeouts via step_timeout or self.default_step_timeout.

        Args:
            plan: TaskPlan instance to execute.
            is_interrupted_func: Optional callable returning True if execution should cancel.
            step_timeout: Optional timeout in seconds per step. Overrides default_step_timeout.

        Returns:
            ExecutionResult: Final outcome containing success flag, state, result, and context.
        """
        context: Dict[int, Dict[str, Any]] = {}

        # 0. Check Cooperative Interruption prior to execution
        if self._is_interrupted(is_interrupted_func):
            logger.info(f"TaskPlan {plan.task_id} cancelled before execution began")
            for step in plan.steps:
                if step.state == TaskState.PENDING:
                    step.transition_to(TaskState.CANCELLED)
            plan.transition_to(TaskState.CANCELLED)
            plan.error = "Execution cancelled by user"
            return ExecutionResult(
                success=False,
                task_id=plan.task_id,
                state=TaskState.CANCELLED,
                error=plan.error,
                context=context,
            )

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

        # 2.5 Server-side Tool Authorization & Schema Validation when scopes provided
        if client_scopes is not None:
            for step in plan.steps:
                try:
                    validate_tool_authorization(step.step_type, client_scopes)
                    validate_tool_arguments(step.step_type, step.parameters)
                except ToolSecurityError as sec_err:
                    error_msg = f"Authorization/validation failed for step {step.step_id} ('{step.step_type}'): {sec_err}"
                    logger.warning(error_msg)
                    plan.error = error_msg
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

        # Determine effective per-step timeout
        effective_timeout = step_timeout if step_timeout is not None else self.default_step_timeout

        # 5. Sequential Step Execution Loop
        for step in sorted_steps:
            # Check Cooperative Interruption before starting each step
            if self._is_interrupted(is_interrupted_func):
                logger.info(f"TaskPlan {plan.task_id} interrupted before step {step.step_id}")
                for rem_step in sorted_steps:
                    if rem_step.state == TaskState.PENDING:
                        rem_step.transition_to(TaskState.CANCELLED)
                plan.transition_to(TaskState.CANCELLED)
                plan.error = "Execution cancelled by user"
                last_completed_result = None
                for completed_candidate in sorted_steps:
                    if completed_candidate.state == TaskState.COMPLETED and completed_candidate.step_id in context:
                        last_completed_result = context[completed_candidate.step_id].get("result")
                plan.final_result = last_completed_result
                return ExecutionResult(
                    success=False,
                    task_id=plan.task_id,
                    state=TaskState.CANCELLED,
                    error=plan.error,
                    result=last_completed_result,
                    context=context,
                )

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
            if effective_timeout is not None and effective_timeout >= 0:
                # 1. Deep-copy parameters before capacity reservation
                try:
                    input_params = deepcopy(step.parameters)
                except Exception as pc_err:
                    error_msg = f"Failed to copy parameters for step {step.step_id}: {pc_err}"
                    logger.error(error_msg)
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

                # 2. Deep-copy execution context before capacity reservation
                try:
                    input_context = deepcopy(context)
                except Exception as cc_err:
                    error_msg = f"Failed to copy context for step {step.step_id}: {cc_err}"
                    logger.error(error_msg)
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

                # 3. Atomically check capacity and reserve a worker slot
                with self._workers_lock:
                    self._abandoned_workers = [t for t in self._abandoned_workers if t.is_alive()]
                    if len(self._abandoned_workers) + self._active_timed_workers >= self.abandoned_worker_cap:
                        error_msg = f"Abandoned worker cap ({self.abandoned_worker_cap}) reached; refusing execution"
                        logger.error(error_msg)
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
                    self._active_timed_workers += 1

                reservation_active = True
                worker_thread = None
                try:
                    worker_done = threading.Event()
                    abandoned = threading.Event()
                    handoff_lock = threading.Lock()
                    worker_outcome: Dict[str, Any] = {
                        "completed": False,
                        "result_payload": None,
                        "copied_result": None,
                        "exception": None,
                    }

                    def _worker_target():
                        try:
                            res = handler(input_params, input_context)
                            if abandoned.is_set():
                                return
                            try:
                                copied = deepcopy(res)
                                with handoff_lock:
                                    if abandoned.is_set():
                                        return
                                    worker_outcome["completed"] = True
                                    worker_outcome["result_payload"] = res
                                    worker_outcome["copied_result"] = copied
                            except Exception as dc_err:
                                with handoff_lock:
                                    if abandoned.is_set():
                                        return
                                    worker_outcome["completed"] = False
                                    worker_outcome["exception"] = dc_err
                        except Exception as h_err:
                            with handoff_lock:
                                if abandoned.is_set():
                                    return
                                worker_outcome["completed"] = False
                                worker_outcome["exception"] = h_err
                        finally:
                            worker_done.set()

                    worker_thread = threading.Thread(
                        target=_worker_target,
                        name=f"PlanExecutor-Worker-{plan.task_id}-{step.step_id}",
                        daemon=True,
                    )

                    try:
                        worker_thread.start()
                    except Exception as start_err:
                        with self._workers_lock:
                            if reservation_active:
                                self._active_timed_workers -= 1
                                reservation_active = False
                        error_msg = f"Failed to start worker thread for step {step.step_id}: {start_err}"
                        logger.error(error_msg)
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

                    deadline = time.monotonic() + effective_timeout
                    interrupted = False
                    timed_out = False

                    while not worker_done.is_set():
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            timed_out = True
                            break
                        if self._is_interrupted(is_interrupted_func):
                            interrupted = True
                            break
                        wait_slice = min(0.01, remaining) if remaining > 0 else 0
                        worker_done.wait(timeout=wait_slice)

                    with handoff_lock:
                        if timed_out:
                            abandoned.set()
                            with self._workers_lock:
                                if reservation_active:
                                    self._active_timed_workers -= 1
                                    reservation_active = False
                                    if worker_thread.is_alive():
                                        self._abandoned_workers.append(worker_thread)
                            error_msg = f"Step {step.step_id} ({step.step_type}) timed out after {effective_timeout:.2f}s"
                            logger.error(f"Step {step.step_id} timed out: {error_msg}")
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

                        elif interrupted:
                            abandoned.set()
                            with self._workers_lock:
                                if reservation_active:
                                    self._active_timed_workers -= 1
                                    reservation_active = False
                                    if worker_thread.is_alive():
                                        self._abandoned_workers.append(worker_thread)
                            step.transition_to(TaskState.CANCELLED)
                            for rem_step in sorted_steps:
                                if rem_step.state == TaskState.PENDING:
                                    rem_step.transition_to(TaskState.CANCELLED)
                            plan.transition_to(TaskState.CANCELLED)
                            plan.error = "Execution cancelled by user"
                            last_completed_result = None
                            for completed_candidate in sorted_steps:
                                if completed_candidate.state == TaskState.COMPLETED and completed_candidate.step_id in context:
                                    last_completed_result = context[completed_candidate.step_id].get("result")
                            plan.final_result = last_completed_result
                            return ExecutionResult(
                                success=False,
                                task_id=plan.task_id,
                                state=TaskState.CANCELLED,
                                error=plan.error,
                                result=last_completed_result,
                                context=context,
                            )

                        else:
                            # Worker completed within timeout without interruption
                            with self._workers_lock:
                                if reservation_active:
                                    self._active_timed_workers -= 1
                                    reservation_active = False

                            if worker_outcome["completed"]:
                                result_payload = worker_outcome["result_payload"]
                                copied_result = worker_outcome["copied_result"]
                                context[step.step_id] = {
                                    "step_id": step.step_id,
                                    "step_type": step.step_type,
                                    "state": TaskState.COMPLETED,
                                    "result": copied_result,
                                }
                                step.result = result_payload
                                step.transition_to(TaskState.COMPLETED)
                            else:
                                exc = worker_outcome.get("exception")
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

                finally:
                    if reservation_active:
                        with self._workers_lock:
                            if reservation_active:
                                self._active_timed_workers -= 1
                                reservation_active = False
                                if worker_thread is not None and worker_thread.is_alive():
                                    self._abandoned_workers.append(worker_thread)

            else:
                # Synchronous untimed execution branch (preserves exact baseline behavior)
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

        # 6. Check Cooperative Interruption immediately before transitioning plan to COMPLETED
        if self._is_interrupted(is_interrupted_func):
            logger.info(f"TaskPlan {plan.task_id} interrupted at final completion boundary")
            for rem_step in sorted_steps:
                if rem_step.state == TaskState.PENDING:
                    rem_step.transition_to(TaskState.CANCELLED)
            plan.transition_to(TaskState.CANCELLED)
            plan.error = "Execution cancelled by user"
            last_step_result = context[sorted_steps[-1].step_id]["result"] if sorted_steps else None
            plan.final_result = last_step_result
            return ExecutionResult(
                success=False,
                task_id=plan.task_id,
                state=TaskState.CANCELLED,
                error=plan.error,
                result=last_step_result,
                context=context,
            )

        # 7. All Steps Succeeded and No Interruption -> Mark Plan COMPLETED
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
