"""ARIS Phase 10.2 — Task Planning Data Contracts, States & Validation.

Provides:
- TaskState: String enum of deterministic execution states with legal transition validation.
- TaskStep: Minimal atomic step definition with parameters, dependencies, and state tracking.
- TaskPlan: Bounded, validated multi-step plan data contract with DAG cycle detection.
- MAX_STEPS: Hard ceiling on plan size (4) to guard against runaway generation.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import time
from typing import Any, Dict, List, Optional, Set

MAX_STEPS = 4


class TaskState(str, Enum):
    """Deterministic lifecycle states for task plans and individual steps."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


# Legal state transitions map
LEGAL_STATE_TRANSITIONS: Dict[TaskState, Set[TaskState]] = {
    TaskState.PENDING: {TaskState.RUNNING, TaskState.CANCELLED},
    TaskState.RUNNING: {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED},
    TaskState.COMPLETED: set(),  # Terminal state
    TaskState.FAILED: set(),     # Terminal state
    TaskState.CANCELLED: set(),  # Terminal state
}


class PlanValidationError(ValueError):
    """Raised when a TaskPlan or TaskStep fails structural validation."""
    pass


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal state machine transition is attempted."""
    pass


class ExecutionError(RuntimeError):
    """Raised when plan or step execution encounters an unrecoverable failure."""
    pass


@dataclass
class TaskStep:
    """Represents an atomic, single-action execution step within a TaskPlan.

    Attributes:
        step_id: Unique positive integer identifying this step within its plan.
        step_type: Target capability or handler identifier (e.g. 'web_search', 'play_media').
        parameters: Dictionary of arguments required by the step handler.
        dependencies: List of prerequisite step_ids that must complete before this step.
        state: Current lifecycle TaskState of this step.
        result: Structured output data once completed successfully.
        error: Safe, sanitized error message string if execution failed.
    """

    step_id: int
    step_type: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    dependencies: List[int] = field(default_factory=list)
    state: TaskState = TaskState.PENDING
    result: Optional[Any] = None
    error: Optional[str] = None

    def __post_init__(self):
        """Validate step types and initial attributes."""
        if not isinstance(self.step_id, int) or self.step_id <= 0:
            raise PlanValidationError(f"step_id must be a positive integer, got: {self.step_id}")
        if not isinstance(self.step_type, str) or not self.step_type.strip():
            raise PlanValidationError(f"step_type cannot be empty for step {self.step_id}")
        if not isinstance(self.parameters, dict):
            raise PlanValidationError(f"parameters for step {self.step_id} must be a dictionary")
        if not isinstance(self.dependencies, list) or not all(isinstance(d, int) for d in self.dependencies):
            raise PlanValidationError(f"dependencies for step {self.step_id} must be a list of integers")

        self.step_type = self.step_type.strip()
        if not isinstance(self.state, TaskState):
            try:
                self.state = TaskState(self.state)
            except ValueError:
                raise PlanValidationError(f"Invalid TaskState: {self.state}")

    def transition_to(self, new_state: TaskState) -> None:
        """Transition step to a new state according to legal transition rules."""
        if not isinstance(new_state, TaskState):
            new_state = TaskState(new_state)

        legal_targets = LEGAL_STATE_TRANSITIONS.get(self.state, set())
        if new_state not in legal_targets:
            raise InvalidStateTransitionError(
                f"Illegal step transition: cannot transition Step {self.step_id} "
                f"from {self.state.value} to {new_state.value}"
            )
        self.state = new_state

    def to_dict(self) -> Dict[str, Any]:
        """Convert TaskStep to a serializable dictionary."""
        return {
            "step_id": self.step_id,
            "step_type": self.step_type,
            "parameters": deepcopy(self.parameters),
            "dependencies": list(self.dependencies),
            "state": self.state.value,
            "result": deepcopy(self.result) if self.result is not None else None,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TaskStep":
        """Reconstruct a TaskStep from a dictionary."""
        return cls(
            step_id=data["step_id"],
            step_type=data["step_type"],
            parameters=deepcopy(data.get("parameters", {})),
            dependencies=list(data.get("dependencies", [])),
            state=TaskState(data.get("state", TaskState.PENDING.value)),
            result=deepcopy(data.get("result")),
            error=data.get("error"),
        )


@dataclass
class TaskPlan:
    """Represents a validated, multi-step execution plan for a user request.

    Attributes:
        task_id: Unique string identifier for this plan instance.
        original_request: Exact user query that originated this plan.
        steps: Ordered list of TaskStep objects.
        state: Overall TaskState of the plan.
        created_at: Unix epoch timestamp when plan was formulated.
        completed_at: Unix epoch timestamp when plan execution concluded.
        final_result: Final aggregated output value or summary.
        error: Safe error message string if plan execution failed.
    """

    task_id: str
    original_request: str
    steps: List[TaskStep]
    state: TaskState = TaskState.PENDING
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    final_result: Optional[Any] = None
    error: Optional[str] = None

    def __post_init__(self):
        """Normalize fields on construction."""
        if not isinstance(self.task_id, str):
            raise PlanValidationError("task_id must be a string")
        self.task_id = self.task_id.strip()

        if not isinstance(self.original_request, str):
            raise PlanValidationError("original_request must be a string")
        self.original_request = self.original_request.strip()

        if not isinstance(self.state, TaskState):
            try:
                self.state = TaskState(self.state)
            except ValueError:
                raise PlanValidationError(f"Invalid TaskState: {self.state}")

    def transition_to(self, new_state: TaskState) -> None:
        """Transition task plan to a new state according to legal transition rules."""
        if not isinstance(new_state, TaskState):
            new_state = TaskState(new_state)

        legal_targets = LEGAL_STATE_TRANSITIONS.get(self.state, set())
        if new_state not in legal_targets:
            raise InvalidStateTransitionError(
                f"Illegal plan transition: cannot transition TaskPlan {self.task_id} "
                f"from {self.state.value} to {new_state.value}"
            )
        self.state = new_state
        if new_state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
            self.completed_at = time.time()

    def validate(self) -> None:
        """Validate structural integrity, bounds, and dependency DAG of this plan.

        Raises:
            PlanValidationError: If any structural, sizing, or DAG invariant is violated.
        """
        # 1. Non-empty identifiers
        if not self.task_id:
            raise PlanValidationError("TaskPlan task_id cannot be empty")
        if not self.original_request:
            raise PlanValidationError("TaskPlan original_request cannot be empty")

        # 2. Step list existence and bounds
        if not isinstance(self.steps, list) or len(self.steps) == 0:
            raise PlanValidationError("TaskPlan must contain at least one step")
        if len(self.steps) > MAX_STEPS:
            raise PlanValidationError(
                f"TaskPlan exceeds maximum step limit of {MAX_STEPS} (received {len(self.steps)} steps)"
            )

        # 3. Step ID uniqueness and presence
        step_ids: Set[int] = set()
        for step in self.steps:
            if not isinstance(step, TaskStep):
                raise PlanValidationError(f"Expected TaskStep instance, got {type(step).__name__}")
            if step.step_id in step_ids:
                raise PlanValidationError(f"Duplicate step_id {step.step_id} found in TaskPlan")
            step_ids.add(step.step_id)

        # 4. Dependency validity & self-dependency check
        for step in self.steps:
            for dep_id in step.dependencies:
                if dep_id == step.step_id:
                    raise PlanValidationError(
                        f"Step {step.step_id} cannot depend on itself"
                    )
                if dep_id not in step_ids:
                    raise PlanValidationError(
                        f"Step {step.step_id} depends on non-existent step_id {dep_id}"
                    )

        # 5. Cycle Detection in Dependency Graph (DAG verification)
        # Build adjacency list: dep_id -> [steps that depend on dep_id]
        # Equivalent to directed edge: prereq -> dependent
        adj: Dict[int, List[int]] = {sid: [] for sid in step_ids}
        in_degree: Dict[int, int] = {sid: 0 for sid in step_ids}

        for step in self.steps:
            in_degree[step.step_id] = len(step.dependencies)
            for dep_id in step.dependencies:
                adj[dep_id].append(step.step_id)

        # Kahn's algorithm for topological sorting and cycle detection
        queue: List[int] = [sid for sid, deg in in_degree.items() if deg == 0]
        processed_count = 0

        while queue:
            curr = queue.pop(0)
            processed_count += 1
            for neighbor in adj[curr]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if processed_count != len(step_ids):
            raise PlanValidationError("Cyclic dependency detected in TaskPlan dependency graph")

    def to_dict(self) -> Dict[str, Any]:
        """Convert TaskPlan to a serializable dictionary."""
        return {
            "task_id": self.task_id,
            "original_request": self.original_request,
            "steps": [s.to_dict() for s in self.steps],
            "state": self.state.value,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
            "final_result": deepcopy(self.final_result) if self.final_result is not None else None,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TaskPlan":
        """Reconstruct a TaskPlan from a dictionary."""
        steps = [TaskStep.from_dict(s) for s in data.get("steps", [])]
        plan = cls(
            task_id=data["task_id"],
            original_request=data["original_request"],
            steps=steps,
            state=TaskState(data.get("state", TaskState.PENDING.value)),
            created_at=data.get("created_at", time.time()),
            completed_at=data.get("completed_at"),
            final_result=deepcopy(data.get("final_result")),
            error=data.get("error"),
        )
        return plan
