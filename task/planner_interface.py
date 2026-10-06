"""ARIS Phase 10.2 — Task Planner Abstract Interface.

Defines the contract for task planning sources, completely decoupled from
concrete LLMs, agents, or execution engines.
"""

from abc import ABC, abstractmethod
from task.task_models import TaskPlan


class PlannerInterface(ABC):
    """Abstract interface defining task plan construction.

    Implementations can be deterministic (ScriptedPlanner), template-based,
    or model-assisted (future LLMPlanner). The executor interacts exclusively
    with the resulting TaskPlan contract.
    """

    @abstractmethod
    def plan(self, user_request: str) -> TaskPlan:
        """Formulate a TaskPlan from a user request string.

        Args:
            user_request: Raw user utterance or command.

        Returns:
            TaskPlan: Formulated multi-step task plan.

        Raises:
            ValueError: If user_request cannot be planned or mapped.
        """
        pass
