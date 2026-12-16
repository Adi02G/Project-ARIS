"""Lightweight deterministic state and facial expression manager for ARIS."""

from dataclasses import dataclass
from enum import Enum
import re
import threading
import time
from typing import Any, Dict, Optional

from core.state_manager import BotStates


class SystemState(str, Enum):
    """Canonical interaction states exposed by the ARIS Phase 1 backend."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    ERROR = "ERROR"


class Expression(str, Enum):
    """Supported facial expressions for Web UI and ESP32-S3 OLED display."""

    NEUTRAL = "neutral"
    LISTENING = "listening"
    THINKING = "thinking"
    HAPPY = "happy"
    SAD = "sad"
    CONFUSED = "confused"
    SURPRISED = "surprised"
    SPEAKING = "speaking"
    ERROR = "error"
    SLEEPING = "sleeping"


_BOT_STATE_MAP: Dict[str, SystemState] = {
    BotStates.IDLE: SystemState.IDLE,
    BotStates.WARMUP: SystemState.IDLE,
    BotStates.LISTENING: SystemState.LISTENING,
    BotStates.THINKING: SystemState.THINKING,
    BotStates.SEARCHING: SystemState.THINKING,
    BotStates.CAPTURING: SystemState.THINKING,
    BotStates.SPEAKING: SystemState.SPEAKING,
    BotStates.ERROR: SystemState.ERROR,
    BotStates.OFFLINE: SystemState.ERROR,
}

_CONFUSED_RE = re.compile(
    r"\b(not sure|couldn't understand|could not understand|don't know|do not know|"
    r"cannot verify|could not verify|unclear|clarify|which one|ambiguous|unknown)\b",
    re.IGNORECASE,
)
_SAD_RE = re.compile(
    r"\b(sorry|unfortunately|apologize|apologies|sad|cannot complete|unable to|failed to|"
    r"don't have any saved|cannot reach the internet|offline)\b",
    re.IGNORECASE,
)
_SURPRISED_RE = re.compile(
    r"\b(wow|whoa|amazing|incredible|unbelievable|astonishing|surprising|unexpected)\b",
    re.IGNORECASE,
)
_HAPPY_RE = re.compile(
    r"\b(hello|hi|hey|glad|happy|great|awesome|wonderful|sure|of course|"
    r"you're welcome|welcome|i will remember|updated your|resuming playback|ready to assist)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ExpressionSnapshot:
    """Point-in-time state and expression snapshot."""

    state: SystemState
    expression: Expression
    updated_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state.value,
            "expression": self.expression.value,
            "updated_at": self.updated_at,
        }


class ExpressionManager:
    """Selects and tracks lightweight ARIS facial expressions without extra LLMs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: SystemState = SystemState.IDLE
        self._expression: Expression = Expression.NEUTRAL
        self._updated_at: float = time.time()

    @staticmethod
    def normalize_state(raw_state: Any) -> SystemState:
        """Map ARIS BotStates or raw strings into a canonical SystemState."""
        if isinstance(raw_state, SystemState):
            return raw_state
        if not isinstance(raw_state, str):
            return SystemState.IDLE
        cleaned = raw_state.strip()
        upper = cleaned.upper()
        if upper in SystemState.__members__:
            return SystemState[upper]
        return _BOT_STATE_MAP.get(cleaned.lower(), SystemState.IDLE)

    def select_expression(
        self,
        state: Any,
        response_text: str = "",
        context: Optional[Dict[str, Any]] = None,
    ) -> Expression:
        """Deterministically choose an expression from system state and response context."""
        sys_state = self.normalize_state(state)
        ctx = context or {}

        if ctx.get("sleeping") and sys_state == SystemState.IDLE:
            return Expression.SLEEPING

        if ctx.get("error") or sys_state == SystemState.ERROR:
            return Expression.ERROR

        if sys_state == SystemState.LISTENING:
            return Expression.LISTENING

        if sys_state == SystemState.THINKING:
            return Expression.THINKING

        text = (response_text or "").strip()
        if text:
            if _CONFUSED_RE.search(text) or text.endswith("?"):
                return Expression.CONFUSED
            if _SAD_RE.search(text):
                return Expression.SAD
            if _SURPRISED_RE.search(text) or text.count("!") >= 2:
                return Expression.SURPRISED
            if _HAPPY_RE.search(text):
                return Expression.HAPPY

        if sys_state == SystemState.SPEAKING:
            return Expression.SPEAKING

        return Expression.NEUTRAL

    def update(
        self,
        state: Any,
        response_text: str = "",
        context: Optional[Dict[str, Any]] = None,
    ) -> ExpressionSnapshot:
        """Update and return the current state and selected expression."""
        sys_state = self.normalize_state(state)
        expression = self.select_expression(sys_state, response_text=response_text, context=context)
        now = time.time()
        with self._lock:
            self._state = sys_state
            self._expression = expression
            self._updated_at = now
        return ExpressionSnapshot(state=sys_state, expression=expression, updated_at=now)

    def get_snapshot(self) -> ExpressionSnapshot:
        """Return the latest recorded state and expression."""
        with self._lock:
            return ExpressionSnapshot(
                state=self._state,
                expression=self._expression,
                updated_at=self._updated_at,
            )
