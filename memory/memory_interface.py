"""ARIS Phase 9.2 — Memory Abstractions and Storage Interfaces.

Provides:
1. ConversationTurn: Data structure representing one complete user <-> assistant interaction.
2. MemoryEntry: Data structure representing a persistent declarative fact or preference.
3. BaseMemoryStore: Abstract interface defining contracts for long-term and short-term memory storage.
"""

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass, field
import time
from typing import Any, Dict, List, Optional

DEFAULT_SESSION_ID = "legacy_default"
DEFAULT_CLIENT_ID = "legacy"


class SessionOwnershipError(PermissionError):
    """Raised when a client attempts to read, write, or delete another owner's session."""


class SessionNotFoundError(LookupError):
    """Raised when attempting to access or clear an unregistered session."""


@dataclass
class ConversationTurn:
    """Represents a complete paired user <-> assistant conversation turn.

    Attributes:
        user_message: Sanitized natural language message spoken or typed by the user.
        assistant_message: Response delivered by the assistant (text / spoken).
        timestamp: Deterministic Unix timestamp in seconds (epoch float).
        id: Optional unique integer identifier (assigned by store upon persistence).
        metadata: Optional dictionary for contextual flags (intent, model, latency, etc.).
        session_id: Session identifier isolating conversation streams.
        client_id: Originating client identifier.
    """
    user_message: str
    assistant_message: str
    timestamp: float = field(default_factory=time.time)
    id: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    session_id: str = DEFAULT_SESSION_ID
    client_id: str = DEFAULT_CLIENT_ID

    def __post_init__(self):
        """Validate turn fields upon creation."""
        if not isinstance(self.user_message, str) or not self.user_message.strip():
            raise ValueError("ConversationTurn user_message cannot be empty.")
        if not isinstance(self.assistant_message, str) or not self.assistant_message.strip():
            raise ValueError("ConversationTurn assistant_message cannot be empty.")
        if not isinstance(self.timestamp, (int, float)) or self.timestamp <= 0:
            raise ValueError("ConversationTurn timestamp must be a positive numeric value.")
        if self.id is not None and (not isinstance(self.id, int) or self.id <= 0):
            raise ValueError("ConversationTurn id must be a positive integer or None.")

        # Normalize message and identity strings
        self.user_message = self.user_message.strip()
        self.assistant_message = self.assistant_message.strip()
        self.timestamp = float(self.timestamp)
        self.session_id = (
            self.session_id.strip()
            if isinstance(self.session_id, str) and self.session_id.strip()
            else DEFAULT_SESSION_ID
        )
        self.client_id = (
            self.client_id.strip()
            if isinstance(self.client_id, str) and self.client_id.strip()
            else DEFAULT_CLIENT_ID
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert conversation turn to serializable dictionary."""
        return {
            "id": self.id,
            "user_message": self.user_message,
            "assistant_message": self.assistant_message,
            "timestamp": self.timestamp,
            "metadata": deepcopy(self.metadata),
            "session_id": self.session_id,
            "client_id": self.client_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ConversationTurn":
        """Reconstruct a ConversationTurn from a dictionary."""
        return cls(
            user_message=data["user_message"],
            assistant_message=data["assistant_message"],
            timestamp=data.get("timestamp", time.time()),
            id=data.get("id"),
            metadata=data.get("metadata", {}),
            session_id=data.get("session_id", DEFAULT_SESSION_ID),
            client_id=data.get("client_id", DEFAULT_CLIENT_ID),
        )


@dataclass
class SessionRecord:
    """Represents a registered client session in the ARIS session registry."""
    session_id: str
    client_id: str
    client_type: str = "api_client"
    created_at: float = field(default_factory=time.time)
    last_active_at: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("SessionRecord session_id cannot be empty.")
        if not isinstance(self.client_id, str) or not self.client_id.strip():
            raise ValueError("SessionRecord client_id cannot be empty.")
        if not isinstance(self.client_type, str) or not self.client_type.strip():
            raise ValueError("SessionRecord client_type cannot be empty.")
        self.session_id = self.session_id.strip()
        self.client_id = self.client_id.strip()
        self.client_type = self.client_type.strip()
        self.created_at = float(self.created_at)
        self.last_active_at = float(self.last_active_at)


@dataclass
class SensorEvent:
    """Represents an IoT/hardware sensor event isolated from conversational turns."""
    client_id: str
    sensor_type: str
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    acknowledged: bool = False
    id: Optional[int] = None

    def __post_init__(self):
        if not isinstance(self.client_id, str) or not self.client_id.strip():
            raise ValueError("SensorEvent client_id cannot be empty.")
        if not isinstance(self.sensor_type, str) or not self.sensor_type.strip():
            raise ValueError("SensorEvent sensor_type cannot be empty.")
        self.client_id = self.client_id.strip()
        self.sensor_type = self.sensor_type.strip()
        self.timestamp = float(self.timestamp)
        self.acknowledged = bool(self.acknowledged)


@dataclass
class MemoryEntry:
    """Represents a persistent long-term memory candidate (fact, preference, profile item).

    Attributes:
        category: Broad categorization (e.g. 'profile', 'preference', 'fact', 'task', 'custom').
        key: Lookup key identifying the memory entity (e.g. 'user_name', 'favorite_artist').
        value: Extracted or explicitly saved value string (e.g. 'Aditya', 'Queen').
        confidence: Confidence score of the memory fact (bounded between 0.0 and 1.0).
        id: Optional unique integer identifier (assigned by store upon persistence).
        created_at: Unix timestamp in seconds when the memory was first recorded.
        updated_at: Unix timestamp in seconds when the memory was last updated.
        metadata: Optional dictionary for entity tags, access counts, or origin details.
    """
    category: str
    key: str
    value: str
    confidence: float = 1.0
    id: Optional[int] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)
    client_id: str = DEFAULT_CLIENT_ID

    def __post_init__(self):
        """Validate memory entry fields upon creation."""
        if not isinstance(self.category, str) or not self.category.strip():
            raise ValueError("MemoryEntry category cannot be empty.")
        if not isinstance(self.key, str) or not self.key.strip():
            raise ValueError("MemoryEntry key cannot be empty.")
        if not isinstance(self.value, str) or not self.value.strip():
            raise ValueError("MemoryEntry value cannot be empty.")
        if not isinstance(self.confidence, (int, float)) or not (0.0 <= self.confidence <= 1.0):
            raise ValueError("MemoryEntry confidence must be a float between 0.0 and 1.0 inclusive.")
        if self.id is not None and (not isinstance(self.id, int) or self.id <= 0):
            raise ValueError("MemoryEntry id must be a positive integer or None.")
        if not isinstance(self.created_at, (int, float)) or self.created_at <= 0:
            raise ValueError("MemoryEntry created_at must be a positive numeric value.")
        if not isinstance(self.updated_at, (int, float)) or self.updated_at <= 0:
            raise ValueError("MemoryEntry updated_at must be a positive numeric value.")

        # Normalize fields
        self.category = self.category.strip().lower()
        self.key = self.key.strip()
        self.value = self.value.strip()
        self.confidence = float(self.confidence)
        self.created_at = float(self.created_at)
        self.updated_at = float(self.updated_at)
        self.client_id = (
            self.client_id.strip()
            if isinstance(self.client_id, str) and self.client_id.strip()
            else DEFAULT_CLIENT_ID
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert memory entry to serializable dictionary."""
        return {
            "id": self.id,
            "category": self.category,
            "key": self.key,
            "value": self.value,
            "confidence": self.confidence,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": deepcopy(self.metadata),
            "client_id": self.client_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MemoryEntry":
        """Reconstruct a MemoryEntry from a dictionary."""
        now = time.time()
        return cls(
            category=data["category"],
            key=data["key"],
            value=data["value"],
            confidence=data.get("confidence", 1.0),
            id=data.get("id"),
            created_at=data.get("created_at", now),
            updated_at=data.get("updated_at", now),
            metadata=data.get("metadata", {}),
            client_id=data.get("client_id", DEFAULT_CLIENT_ID),
        )


class BaseMemoryStore(ABC):
    """Abstract interface defining memory persistence contracts for ARIS.

    Covers both durable long-term memories and sequential short-term conversation turns.
    Decoupled from concrete storage engines (SQLite, file system), Ollama, and domain agents.
    """

    # =========================================================================
    # LONG-TERM MEMORY CONTRACTS
    # =========================================================================

    @abstractmethod
    def save_memory(self, entry: MemoryEntry) -> int:
        """Persist a new memory entry or save an entry with a specified ID.

        Args:
            entry: MemoryEntry instance containing memory details.

        Returns:
            int: The assigned unique positive integer ID for the memory entry.
        """
        pass

    @abstractmethod
    def get_memory(self, memory_id: int) -> Optional[MemoryEntry]:
        """Retrieve a stored memory entry by its unique ID.

        Args:
            memory_id: Positive integer ID of the target entry.

        Returns:
            Optional[MemoryEntry]: The matching MemoryEntry if found, or None.
        """
        pass

    @abstractmethod
    def update_memory(self, entry: MemoryEntry) -> bool:
        """Update an existing memory entry matching entry.id.

        Preserves original created_at timestamp while updating updated_at.

        Args:
            entry: MemoryEntry containing updated data and a valid existing ID.

        Returns:
            bool: True if entry was found and updated, False if no entry exists with entry.id.

        Raises:
            ValueError: If entry.id is None or not a positive integer.
        """
        pass

    @abstractmethod
    def delete_memory(self, memory_id: int) -> bool:
        """Delete a stored memory entry by ID.

        Args:
            memory_id: Unique ID of the memory entry to remove.

        Returns:
            bool: True if entry was found and deleted, False if not found.
        """
        pass

    @abstractmethod
    def list_memories(self, category: Optional[str] = None) -> List[MemoryEntry]:
        """List stored memories, optionally filtered by category.

        Args:
            category: Optional category filter string (e.g. 'preference', 'profile').
                      If None, returns all stored memories.

        Returns:
            List[MemoryEntry]: List of matching MemoryEntry instances.
        """
        pass

    @abstractmethod
    def clear_memories(self, category: Optional[str] = None) -> int:
        """Remove long-term memories.

        Must NOT affect conversation history.

        Args:
            category: Optional category to clear. If None, clears all long-term memories.

        Returns:
            int: The number of memory entries removed.
        """
        pass

    # =========================================================================
    # SHORT-TERM CONVERSATION HISTORY CONTRACTS
    # =========================================================================

    @abstractmethod
    def save_conversation_turn(self, turn: ConversationTurn) -> int:
        """Append a complete user <-> assistant conversation turn.

        Args:
            turn: ConversationTurn instance.

        Returns:
            int: Assigned unique integer turn ID.
        """
        pass

    @abstractmethod
    def get_recent_conversation(
        self,
        limit: int = 10,
        session_id: Optional[str] = None,
    ) -> List[ConversationTurn]:
        """Retrieve up to limit most recent conversation turns in chronological order.

        Args:
            limit: Maximum number of recent turns to retrieve (default 10).
                   If limit <= 0, returns an empty list.
            session_id: Optional session identifier. Defaults to DEFAULT_SESSION_ID.

        Returns:
            List[ConversationTurn]: Chronologically ordered list (oldest to newest
            within the retrieved window).
        """
        pass

    @abstractmethod
    def clear_conversation(self, session_id: Optional[str] = None) -> int:
        """Clear conversation history turns for the specified session.

        Must NOT affect long-term memories or other sessions.

        Args:
            session_id: Optional session identifier. Defaults to DEFAULT_SESSION_ID.

        Returns:
            int: Number of conversation turns removed.
        """
        pass

    # =========================================================================
    # SESSION REGISTRY & SENSOR EVENT CONTRACTS (STAGE C1)
    # =========================================================================

    def register_session(
        self,
        session_id: str,
        client_id: str,
        client_type: str = "api_client",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SessionRecord:
        """Register or touch a client session."""
        raise NotImplementedError

    def get_session(self, session_id: str) -> Optional[SessionRecord]:
        """Look up a registered session by session_id."""
        raise NotImplementedError

    def save_sensor_event(self, event: SensorEvent) -> int:
        """Persist a hardware/IoT sensor event."""
        raise NotImplementedError

    def get_sensor_events(
        self,
        client_id: Optional[str] = None,
        limit: int = 50,
        unacknowledged_only: bool = False,
    ) -> List[SensorEvent]:
        """Retrieve sensor events ordered newest-first."""
        raise NotImplementedError

    def acknowledge_sensor_event(self, event_id: int) -> bool:
        """Mark a sensor event as acknowledged."""
        raise NotImplementedError
