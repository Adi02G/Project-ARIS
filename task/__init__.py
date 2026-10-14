"""ARIS Phase 10 — Task Planning & Execution Foundation.

Exposes core data contracts, state machines, planner interface,
scripted test planner, sequential plan executor, and deterministic
compound request decomposer.
"""

from task.task_models import (
    MAX_STEPS,
    ExecutionError,
    InvalidStateTransitionError,
    PlanValidationError,
    TaskPlan,
    TaskState,
    TaskStep,
)
from task.planner_interface import PlannerInterface
from task.scripted_planner import ScriptedPlanner
from task.plan_executor import ExecutionResult, PlanExecutor
from task.mock_handlers import (
    get_default_mock_handlers,
    mock_failing_handler,
    mock_play_media,
    mock_vision,
    mock_web_search,
)
from task.compound_decomposer import (
    CompoundDecomposer,
    decompose_compound_request,
    is_planner_enabled,
    set_planner_enabled,
    SEQUENCING_CUES,
    SUPPORTED_COMPOUND_PATTERNS,
)
from task.real_handlers import (
    RealHandlerAdapter,
    create_real_handlers,
    extract_subject_from_vision_description,
)

__all__ = [
    "MAX_STEPS",
    "ExecutionError",
    "InvalidStateTransitionError",
    "PlanValidationError",
    "TaskPlan",
    "TaskState",
    "TaskStep",
    "PlannerInterface",
    "ScriptedPlanner",
    "PlanExecutor",
    "ExecutionResult",
    "get_default_mock_handlers",
    "mock_web_search",
    "mock_play_media",
    "mock_vision",
    "mock_failing_handler",
    "CompoundDecomposer",
    "decompose_compound_request",
    "is_planner_enabled",
    "set_planner_enabled",
    "SEQUENCING_CUES",
    "SUPPORTED_COMPOUND_PATTERNS",
    "RealHandlerAdapter",
    "create_real_handlers",
    "extract_subject_from_vision_description",
]
