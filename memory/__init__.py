"""ARIS Memory Package.

Exposes core memory abstractions and mock implementations for Phase 9.
"""

from memory.memory_interface import (
    BaseMemoryStore,
    ConversationTurn,
    MemoryEntry,
)
from memory.memory_manager import (
    DEFAULT_CONTEXT_TURNS,
    MemoryManager,
)
from memory.mock_memory import MockMemoryStore
from memory.sqlite_memory import SQLiteMemoryStore
from memory.fact_extractor import FactCandidate, FactExtractor
from memory.privacy_guard import MemoryPrivacyGuard, PrivacyCheckResult, PrivacyViolationError

__all__ = [
    "BaseMemoryStore",
    "ConversationTurn",
    "DEFAULT_CONTEXT_TURNS",
    "FactCandidate",
    "FactExtractor",
    "MemoryEntry",
    "MemoryManager",
    "MemoryPrivacyGuard",
    "MockMemoryStore",
    "PrivacyCheckResult",
    "PrivacyViolationError",
    "SQLiteMemoryStore",
]


