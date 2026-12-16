"""ARIS Phase 9.4 — MemoryManager Coordinator and Context Builder.

Provides:
MemoryManager: High-level facade coordinating both short-term conversation history
and long-term persistent memories via dependency injection of BaseMemoryStore.
Constructs bounded, deterministic context strings for future LLM prompt injection.
"""

from copy import deepcopy
import logging
import threading
from typing import Any, Dict, List, Optional

from memory.memory_interface import (
    BaseMemoryStore,
    ConversationTurn,
    DEFAULT_CLIENT_ID,
    DEFAULT_SESSION_ID,
    MemoryEntry,
    SensorEvent,
    SessionNotFoundError,
    SessionOwnershipError,
    SessionRecord,
)
from memory.privacy_guard import MemoryPrivacyGuard, PrivacyViolationError

logger = logging.getLogger("ARIS.MemoryManager")

DEFAULT_CONTEXT_TURNS = 10


def authorize_session(
    store_or_manager: Any,
    session_id: Optional[str],
    client_id: Optional[str],
    client_type: str = "api_client",
    allow_create: bool = False,
    metadata: Optional[Dict[str, Any]] = None,
) -> SessionRecord:
    """Shared session ownership validation helper across API, bridge, orchestrator, and memory layers.

    - Rejects empty client_id or empty session_id.
    - Rejects access if session_id is already owned by a different client_id (raises SessionOwnershipError).
    - Rejects unknown/unregistered sessions when allow_create=False (raises SessionNotFoundError).
    - Registers new sessions under the verified client_id when allow_create=True.
    """
    clean_sid = session_id.strip() if isinstance(session_id, str) else ""
    clean_cid = client_id.strip() if isinstance(client_id, str) else ""
    clean_ctype = client_type.strip() if isinstance(client_type, str) and client_type.strip() else "api_client"

    if not clean_sid:
        raise ValueError("session_id cannot be empty.")
    if not clean_cid:
        raise ValueError("Authenticated client_id is required.")

    existing = store_or_manager.get_session(clean_sid)
    if existing is not None:
        if existing.client_id != clean_cid:
            raise SessionOwnershipError(
                f"Access denied: session '{clean_sid}' belongs to another client."
            )
        if allow_create:
            return store_or_manager.register_session(
                session_id=clean_sid,
                client_id=clean_cid,
                client_type=clean_ctype,
                metadata=metadata,
            )
        return existing

    if not allow_create:
        raise SessionNotFoundError(f"Session '{clean_sid}' is not registered.")

    return store_or_manager.register_session(
        session_id=clean_sid,
        client_id=clean_cid,
        client_type=clean_ctype,
        metadata=metadata,
    )


class MemoryManager:
    """High-level coordinator and prompt context builder for ARIS Memory.

    Encapsulates all interaction with underlying memory stores (MockMemoryStore,
    SQLiteMemoryStore, etc.) through dependency injection. Provides bounded
    chronological conversation windows and deterministic context formatting
    suitable for LLM ingestion. Enforces centralized privacy guards on all long-term
    persistence operations.
    """

    def __init__(
        self,
        store: BaseMemoryStore,
        default_context_turns: int = DEFAULT_CONTEXT_TURNS,
        privacy_guard: Optional[MemoryPrivacyGuard] = None,
    ):
        """Initialize MemoryManager with an injected memory storage backend.

        Args:
            store: An instance conforming to BaseMemoryStore interface.
            default_context_turns: Number of recent turns to include in standard context.
            privacy_guard: Optional MemoryPrivacyGuard instance. Defaults to new MemoryPrivacyGuard.

        Raises:
            TypeError: If store does not implement BaseMemoryStore.
            ValueError: If default_context_turns is not a positive integer.
        """
        if not isinstance(store, BaseMemoryStore):
            raise TypeError(
                f"Expected instance of BaseMemoryStore, got {type(store).__name__}"
            )
        if not isinstance(default_context_turns, int) or default_context_turns <= 0:
            raise ValueError("default_context_turns must be a positive integer.")

        self._store = store
        self._default_context_turns = default_context_turns
        self._privacy_guard = privacy_guard or MemoryPrivacyGuard()
        self._lock = threading.RLock()

    @property
    def privacy_guard(self) -> MemoryPrivacyGuard:
        """Return the configured MemoryPrivacyGuard instance."""
        return self._privacy_guard

    @property
    def store(self) -> BaseMemoryStore:
        """Return the underlying BaseMemoryStore instance."""
        return self._store

    @property
    def default_context_turns(self) -> int:
        """Return configured default conversation turn limit."""
        return self._default_context_turns

    # =========================================================================
    # SHORT-TERM CONVERSATION MANAGEMENT
    # =========================================================================

    def record_conversation_turn(
        self,
        user_message: str,
        assistant_message: str,
        metadata: Optional[Dict[str, Any]] = None,
        timestamp: Optional[float] = None,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Construct and record a validated complete user <-> assistant conversation turn.

        Args:
            user_message: User utterance or text command.
            assistant_message: System/assistant response.
            metadata: Optional dictionary with intent tags, origin, latency, etc.
            timestamp: Optional epoch float. Defaults to current time if None.
            session_id: Optional session identifier. Defaults to DEFAULT_SESSION_ID.
            client_id: Optional client identifier. Defaults to DEFAULT_CLIENT_ID.

        Returns:
            int: The unique turn ID assigned by the storage backend.

        Raises:
            ValueError: If user_message or assistant_message is empty or invalid.
            PrivacyViolationError: If user_message or assistant_message contains sensitive credentials or secrets.
        """
        with self._lock:
            is_user_safe, user_reason = self._privacy_guard.validate_text(user_message)
            if not is_user_safe:
                logger.warning(
                    "Rejected sensitive conversation turn (user_message): reason=%s",
                    user_reason,
                )
                raise PrivacyViolationError(
                    category="conversation",
                    key="user_message",
                    reason=user_reason,
                )

            is_asst_safe, asst_reason = self._privacy_guard.validate_text(assistant_message)
            if not is_asst_safe:
                logger.warning(
                    "Rejected sensitive conversation turn (assistant_message): reason=%s",
                    asst_reason,
                )
                raise PrivacyViolationError(
                    category="conversation",
                    key="assistant_message",
                    reason=asst_reason,
                )

            sid = session_id or DEFAULT_SESSION_ID
            cid = client_id or DEFAULT_CLIENT_ID
            authorize_session(self._store, sid, cid, allow_create=True)

            kwargs: Dict[str, Any] = {
                "user_message": user_message,
                "assistant_message": assistant_message,
                "metadata": metadata or {},
                "session_id": sid,
                "client_id": cid,
            }
            if timestamp is not None:
                kwargs["timestamp"] = timestamp

            turn = ConversationTurn(**kwargs)
            return self._store.save_conversation_turn(turn)

    def authorize_session(
        self,
        session_id: Optional[str],
        client_id: Optional[str],
        client_type: str = "api_client",
        allow_create: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SessionRecord:
        """Validate session ownership or safely create an unregistered session for the verified owner."""
        with self._lock:
            return authorize_session(
                self._store,
                session_id=session_id,
                client_id=client_id,
                client_type=client_type,
                allow_create=allow_create,
                metadata=metadata,
            )

    def get_recent_conversation(
        self,
        limit: Optional[int] = None,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> List[ConversationTurn]:
        """Retrieve recent conversation turns for a session, validating ownership when client_id is given."""
        with self._lock:
            effective_limit = self._default_context_turns if limit is None else limit
            if client_id is not None:
                target_sid = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
                existing = self._store.get_session(target_sid)
                if existing is not None and existing.client_id != client_id.strip():
                    raise SessionOwnershipError(
                        f"Access denied: session '{target_sid}' belongs to another client."
                    )
                if existing is None:
                    return []
                return self._store.get_recent_conversation(
                    limit=effective_limit,
                    session_id=target_sid,
                    client_id=client_id.strip(),
                )
            return self._store.get_recent_conversation(limit=effective_limit, session_id=session_id)

    def clear_conversation(
        self,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Clear conversation history for a session after validating ownership when client_id is given."""
        with self._lock:
            if client_id is not None:
                target_sid = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
                existing = self._store.get_session(target_sid)
                if existing is not None and existing.client_id != client_id.strip():
                    raise SessionOwnershipError(
                        f"Access denied: session '{target_sid}' belongs to another client."
                    )
                if existing is None:
                    return 0
                return self._store.clear_conversation(session_id=target_sid, client_id=client_id.strip())
            return self._store.clear_conversation(session_id=session_id)

    def register_session(
        self,
        session_id: str,
        client_id: str,
        client_type: str = "api_client",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SessionRecord:
        """Register or update a client session in the underlying store."""
        with self._lock:
            return self._store.register_session(
                session_id=session_id,
                client_id=client_id,
                client_type=client_type,
                metadata=metadata,
            )

    def get_session(self, session_id: str) -> Optional[SessionRecord]:
        """Retrieve session metadata from the underlying store."""
        with self._lock:
            return self._store.get_session(session_id=session_id)

    def record_sensor_event(
        self,
        client_id: str,
        sensor_type: str,
        payload: Optional[Dict[str, Any]] = None,
        timestamp: Optional[float] = None,
        acknowledged: bool = False,
    ) -> int:
        """Persist a hardware sensor event isolated from conversational history."""
        with self._lock:
            kwargs: Dict[str, Any] = {
                "client_id": client_id,
                "sensor_type": sensor_type,
                "payload": payload or {},
                "acknowledged": acknowledged,
            }
            if timestamp is not None:
                kwargs["timestamp"] = timestamp
            return self._store.save_sensor_event(SensorEvent(**kwargs))

    def get_sensor_events(
        self,
        client_id: Optional[str] = None,
        limit: int = 50,
        unacknowledged_only: bool = False,
    ) -> List[SensorEvent]:
        """Retrieve stored sensor events."""
        with self._lock:
            return self._store.get_sensor_events(
                client_id=client_id,
                limit=limit,
                unacknowledged_only=unacknowledged_only,
            )

    def acknowledge_sensor_event(self, event_id: int) -> bool:
        """Acknowledge a stored sensor event."""
        with self._lock:
            return self._store.acknowledge_sensor_event(event_id)

    # =========================================================================
    # LONG-TERM MEMORY MANAGEMENT
    # =========================================================================

    def remember(
        self,
        category: str,
        key: str,
        value: str,
        confidence: float = 1.0,
        metadata: Optional[Dict[str, Any]] = None,
        entry_id: Optional[int] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Persist a structured long-term memory candidate.

        Validates candidate against centralized MemoryPrivacyGuard before storage.

        Args:
            category: Broad categorization (e.g. 'profile', 'preference', 'fact').
            key: Semantic identifier (e.g. 'user_name', 'favorite_artist').
            value: Declarative content string.
            confidence: Confidence score between 0.0 and 1.0. Default 1.0.
            metadata: Optional dictionary of tags or provenance information.
            entry_id: Optional existing ID if updating/inserting with explicit ID.

        Returns:
            int: The unique positive integer ID assigned to the memory.

        Raises:
            PrivacyViolationError: If category, key, or value fails privacy check.
        """
        with self._lock:
            is_safe, reason = self._privacy_guard.validate(category, key, value)
            if not is_safe:
                logger.warning(
                    "Rejected sensitive memory candidate: category=%s, key=%s, reason=%s",
                    category,
                    key,
                    reason,
                )
                raise PrivacyViolationError(category=category, key=key, reason=reason)

            entry = MemoryEntry(
                category=category,
                key=key,
                value=value,
                confidence=confidence,
                metadata=metadata or {},
                id=entry_id,
                client_id=client_id or DEFAULT_CLIENT_ID,
            )
            return self._store.save_memory(entry)

    def get_memory(self, memory_id: int, client_id: Optional[str] = None) -> Optional[MemoryEntry]:
        """Retrieve a long-term memory by its integer ID."""
        with self._lock:
            if client_id is not None:
                return self._store.get_memory(memory_id, client_id=client_id)
            return self._store.get_memory(memory_id)

    def get_memory_by_key(
        self,
        category: str,
        key: str,
        client_id: Optional[str] = None,
    ) -> Optional[MemoryEntry]:
        """Retrieve the first matching long-term memory by category, key, and optional client_id."""
        with self._lock:
            if not category or not key:
                return None

            normalized_key = key.strip().lower()
            candidates = self.list_memories(category=category, client_id=client_id)
            for entry in candidates:
                if entry.key.strip().lower() == normalized_key:
                    return entry
            return None

    def update_memory(self, entry: MemoryEntry, client_id: Optional[str] = None) -> bool:
        """Update an existing memory entry.

        Validates updated entry against centralized MemoryPrivacyGuard before persistence.

        Args:
            entry: MemoryEntry containing an existing ID.

        Returns:
            bool: True if updated, False if ID not found.

        Raises:
            PrivacyViolationError: If category, key, or value fails privacy check.
        """
        with self._lock:
            is_safe, reason = self._privacy_guard.validate(entry.category, entry.key, entry.value)
            if not is_safe:
                logger.warning(
                    "Rejected sensitive memory update: category=%s, key=%s, reason=%s",
                    entry.category,
                    entry.key,
                    reason,
                )
                raise PrivacyViolationError(category=entry.category, key=entry.key, reason=reason)
            if client_id is not None:
                return self._store.update_memory(entry, client_id=client_id)
            return self._store.update_memory(entry)

    def upsert_memory(
        self,
        category: str,
        key: str,
        value: str,
        confidence: float = 1.0,
        metadata: Optional[Dict[str, Any]] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Insert or update a memory entry by category and key.

        Validates candidate against centralized MemoryPrivacyGuard before updating or saving.
        If an entry with the given category and key (case-insensitive) already exists,
        updates its value, confidence, and metadata while preserving created_at.
        Otherwise, inserts a new entry.

        Args:
            category: Broad categorization (e.g. 'profile', 'preference', 'fact').
            key: Semantic identifier (e.g. 'favorite_color', 'name').
            value: Declarative content string.
            confidence: Confidence score between 0.0 and 1.0. Default 1.0.
            metadata: Optional dictionary of tags or provenance information.

        Returns:
            int: The unique positive integer ID assigned to the memory.

        Raises:
            PrivacyViolationError: If category, key, or value fails privacy check.
        """
        import time
        with self._lock:
            is_safe, reason = self._privacy_guard.validate(category, key, value)
            if not is_safe:
                logger.warning(
                    "Rejected sensitive memory candidate: category=%s, key=%s, reason=%s",
                    category,
                    key,
                    reason,
                )
                raise PrivacyViolationError(category=category, key=key, reason=reason)

            existing = self.get_memory_by_key(category, key, client_id=client_id)
            if existing is not None:
                existing.value = value
                existing.confidence = confidence
                if metadata:
                    existing.metadata = metadata
                existing.updated_at = time.time()
                self.update_memory(existing, client_id=client_id)
                return existing.id
            else:
                return self.remember(
                    category=category,
                    key=key,
                    value=value,
                    confidence=confidence,
                    metadata=metadata,
                    client_id=client_id,
                )

    def wipe_all_memories(self, client_id: Optional[str] = None) -> int:
        """Permanently wipe durable long-term memories (optionally scoped to client_id)."""
        with self._lock:
            return self.clear_memories(category=None, client_id=client_id)

    def forget(self, memory_id: int, client_id: Optional[str] = None) -> bool:
        """Delete a long-term memory by its ID."""
        with self._lock:
            if client_id is not None:
                return self._store.delete_memory(memory_id, client_id=client_id)
            return self._store.delete_memory(memory_id)

    def list_memories(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> List[MemoryEntry]:
        """List long-term memories, optionally filtered by category and/or owner client_id."""
        with self._lock:
            if client_id is not None:
                return self._store.list_memories(category=category, client_id=client_id)
            return self._store.list_memories(category=category)

    def clear_memories(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Remove long-term memories, optionally scoped by category and/or owner client_id."""
        with self._lock:
            if client_id is not None:
                return self._store.clear_memories(category=category, client_id=client_id)
            return self._store.clear_memories(category=category)

    # =========================================================================
    # CONTEXT BUILDER (FORMATTING FOR LLM INGESTION)
    # =========================================================================

    def format_conversation_context(
        self,
        limit: Optional[int] = None,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> str:
        """Format recent conversation turns for a session into a clean, bounded text block."""
        turns = self.get_recent_conversation(limit=limit, session_id=session_id, client_id=client_id)
        if not turns:
            return ""

        lines = ["[CONVERSATION HISTORY]"]
        for turn in turns:
            u_safe, _ = self._privacy_guard.validate_text(turn.user_message)
            a_safe, _ = self._privacy_guard.validate_text(turn.assistant_message)
            if not (u_safe and a_safe):
                continue
            lines.append(f"User: {turn.user_message}")
            lines.append(f"Assistant: {turn.assistant_message}")
            lines.append("")  # Empty separator between turns

        if len(lines) <= 1:
            return ""
        return "\n".join(lines).strip()

    def format_memory_context(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> str:
        """Format long-term memories into a deterministic, structured text block."""
        memories = self.list_memories(category=category, client_id=client_id)
        if not memories:
            return ""

        # Sort deterministically: category ASC, key ASC, id ASC
        sorted_memories = sorted(
            memories,
            key=lambda m: (m.category.lower(), m.key.lower(), m.id or 0),
        )

        lines = ["[LONG-TERM MEMORY]"]
        for entry in sorted_memories:
            safe, _ = self._privacy_guard.validate(entry.category, entry.key, entry.value)
            if not safe:
                continue
            lines.append(f"- {entry.category}/{entry.key}: {entry.value}")

        if len(lines) <= 1:
            return ""
        return "\n".join(lines).strip()

    def build_context(
        self,
        include_conversation: bool = True,
        include_memories: bool = True,
        conversation_limit: Optional[int] = None,
        memory_category: Optional[str] = None,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> str:
        """Construct a unified, deterministic context string for LLM ingestion."""
        with self._lock:
            sections: List[str] = []

            if include_conversation:
                conv_text = self.format_conversation_context(
                    limit=conversation_limit,
                    session_id=session_id,
                    client_id=client_id,
                )
                if conv_text:
                    sections.append(conv_text)

            if include_memories:
                mem_text = self.format_memory_context(category=memory_category, client_id=client_id)
                if mem_text:
                    sections.append(mem_text)

            return "\n\n".join(sections).strip()

    # =========================================================================
    # RESOURCE MANAGEMENT
    # =========================================================================

    def close(self) -> None:
        """Safely close underlying store if it supports closing."""
        with self._lock:
            if hasattr(self._store, "close") and callable(getattr(self._store, "close")):
                self._store.close()

    def __enter__(self) -> "MemoryManager":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
