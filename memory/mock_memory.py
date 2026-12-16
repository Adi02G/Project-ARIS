"""ARIS Phase 9.2 — Mock Memory Store Implementation.

Provides:
MockMemoryStore: Deterministic, in-memory, thread-safe implementation of BaseMemoryStore
for unit testing and offline development without disk or database dependencies.
"""

from copy import deepcopy
import threading
import time
from typing import Any, Dict, List, Optional

from memory.memory_interface import (
    BaseMemoryStore,
    ConversationTurn,
    DEFAULT_CLIENT_ID,
    DEFAULT_SESSION_ID,
    MemoryEntry,
    SensorEvent,
    SessionOwnershipError,
    SessionRecord,
)


class MockMemoryStore(BaseMemoryStore):
    """In-memory, lock-synchronized implementation of BaseMemoryStore.

    Maintains long-term memories and conversation turns in isolated in-memory
    data structures with thread safety and zero external dependencies.
    """

    def __init__(self):
        """Initialize empty memory and conversation registries with reentrant lock."""
        self._lock = threading.RLock()
        self._memories: Dict[int, MemoryEntry] = {}
        self._conversation: List[ConversationTurn] = []
        self._sessions: Dict[str, SessionRecord] = {}
        self._sensor_events: List[SensorEvent] = []
        self._next_memory_id: int = 1
        self._next_turn_id: int = 1
        self._next_sensor_id: int = 1

    # =========================================================================
    # LONG-TERM MEMORY METHODS
    # =========================================================================

    def save_memory(self, entry: MemoryEntry) -> int:
        """Persist a memory entry in-memory and assign an ID.

        Args:
            entry: MemoryEntry instance to store.

        Returns:
            int: The unique positive integer ID assigned to the entry.
        """
        with self._lock:
            stored_entry = deepcopy(entry)
            if stored_entry.id is None:
                assigned_id = self._next_memory_id
                self._next_memory_id += 1
                stored_entry.id = assigned_id
            else:
                assigned_id = stored_entry.id
                if assigned_id >= self._next_memory_id:
                    self._next_memory_id = assigned_id + 1

            self._memories[assigned_id] = stored_entry
            return assigned_id

    def get_memory(self, memory_id: int, client_id: Optional[str] = None) -> Optional[MemoryEntry]:
        """Retrieve a stored memory entry by ID, optionally scoped to owner client_id."""
        with self._lock:
            entry = self._memories.get(memory_id)
            if entry is None:
                return None
            if client_id is not None and entry.client_id != client_id.strip():
                return None
            return deepcopy(entry)

    def update_memory(self, entry: MemoryEntry, client_id: Optional[str] = None) -> bool:
        """Update an existing memory entry matching entry.id (and optional owner client_id)."""
        with self._lock:
            if entry.id is None:
                raise ValueError("Cannot update MemoryEntry without a valid id.")

            existing = self._memories.get(entry.id)
            if existing is None:
                return False
            if client_id is not None and existing.client_id != client_id.strip():
                return False

            updated = deepcopy(entry)
            # Preserve original creation timestamp
            updated.created_at = existing.created_at
            # Bump updated_at timestamp to now
            updated.updated_at = time.time()

            self._memories[entry.id] = updated
            return True

    def delete_memory(self, memory_id: int, client_id: Optional[str] = None) -> bool:
        """Delete a memory entry by ID, optionally scoped to owner client_id."""
        with self._lock:
            existing = self._memories.get(memory_id)
            if existing is None:
                return False
            if client_id is not None and existing.client_id != client_id.strip():
                return False
            del self._memories[memory_id]
            return True

    def list_memories(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> List[MemoryEntry]:
        """Return stored memories, optionally filtered by category and/or owner client_id."""
        with self._lock:
            results: List[MemoryEntry] = []
            normalized_cat = category.strip().lower() if category else None
            normalized_client = client_id.strip() if client_id is not None else None

            for entry in self._memories.values():
                if (normalized_cat is None or entry.category == normalized_cat) and (
                    normalized_client is None or entry.client_id == normalized_client
                ):
                    results.append(deepcopy(entry))
            return results

    def clear_memories(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Clear long-term memories. Leaves conversation history intact."""
        with self._lock:
            normalized_cat = category.strip().lower() if category is not None else None
            normalized_client = client_id.strip() if client_id is not None else None
            if normalized_cat is None and normalized_client is None:
                count = len(self._memories)
                self._memories.clear()
                return count

            ids_to_remove = [
                mid for mid, entry in self._memories.items()
                if (normalized_cat is None or entry.category == normalized_cat)
                and (normalized_client is None or entry.client_id == normalized_client)
            ]
            for mid in ids_to_remove:
                del self._memories[mid]
            return len(ids_to_remove)

    # =========================================================================
    # SHORT-TERM CONVERSATION HISTORY METHODS
    # =========================================================================

    def save_conversation_turn(self, turn: ConversationTurn) -> int:
        """Append a complete user <-> assistant conversation turn with ownership check."""
        with self._lock:
            existing = self._sessions.get(turn.session_id)
            if existing is not None:
                if existing.client_id != turn.client_id:
                    raise SessionOwnershipError(
                        f"Access denied: session '{turn.session_id}' belongs to another client."
                    )
                existing.last_active_at = time.time()
            else:
                now = time.time()
                self._sessions[turn.session_id] = SessionRecord(
                    session_id=turn.session_id,
                    client_id=turn.client_id,
                    client_type="legacy" if turn.client_id == DEFAULT_CLIENT_ID else "api_client",
                    created_at=now,
                    last_active_at=now,
                    metadata={},
                )

            stored_turn = deepcopy(turn)
            if stored_turn.id is None:
                assigned_id = self._next_turn_id
                self._next_turn_id += 1
                stored_turn.id = assigned_id
            else:
                assigned_id = stored_turn.id
                if assigned_id >= self._next_turn_id:
                    self._next_turn_id = assigned_id + 1

            self._conversation.append(stored_turn)
            return assigned_id

    def get_recent_conversation(
        self,
        limit: int = 10,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> List[ConversationTurn]:
        """Retrieve up to limit most recent conversation turns for a session."""
        with self._lock:
            if limit <= 0:
                return []
            target_session = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
            if client_id is not None:
                clean_client = client_id.strip()
                existing = self._sessions.get(target_session)
                if existing is not None and existing.client_id != clean_client:
                    raise SessionOwnershipError(
                        f"Access denied: session '{target_session}' belongs to another client."
                    )
                session_turns = [
                    t for t in self._conversation
                    if t.session_id == target_session and t.client_id == clean_client
                ]
            else:
                session_turns = [t for t in self._conversation if t.session_id == target_session]
            slice_turns = session_turns[-limit:]
            return [deepcopy(t) for t in slice_turns]

    def clear_conversation(
        self,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Clear conversation turns for a session. Enforces ownership when client_id is supplied."""
        with self._lock:
            target_session = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
            if client_id is not None:
                clean_client = client_id.strip()
                existing = self._sessions.get(target_session)
                if existing is not None and existing.client_id != clean_client:
                    raise SessionOwnershipError(
                        f"Access denied: session '{target_session}' belongs to another client."
                    )
                kept = [
                    t for t in self._conversation
                    if not (t.session_id == target_session and t.client_id == clean_client)
                ]
            else:
                kept = [t for t in self._conversation if t.session_id != target_session]
            removed = len(self._conversation) - len(kept)
            self._conversation = kept
            return removed

    # =========================================================================
    # SESSION REGISTRY & SENSOR EVENT METHODS
    # =========================================================================

    def register_session(
        self,
        session_id: str,
        client_id: str,
        client_type: str = "api_client",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SessionRecord:
        with self._lock:
            now = time.time()
            existing = self._sessions.get(session_id)
            if existing is not None:
                if existing.client_id != client_id.strip():
                    raise SessionOwnershipError(
                        f"Access denied: session '{session_id}' belongs to another client."
                    )
                existing.last_active_at = now
                if metadata:
                    existing.metadata.update(metadata)
                return deepcopy(existing)
            rec = SessionRecord(
                session_id=session_id,
                client_id=client_id,
                client_type=client_type,
                created_at=now,
                last_active_at=now,
                metadata=deepcopy(metadata) if metadata else {},
            )
            self._sessions[rec.session_id] = rec
            return deepcopy(rec)

    def get_session(self, session_id: str) -> Optional[SessionRecord]:
        with self._lock:
            rec = self._sessions.get((session_id or "").strip())
            return deepcopy(rec) if rec is not None else None

    def save_sensor_event(self, event: SensorEvent) -> int:
        if not isinstance(event, SensorEvent):
            raise TypeError(f"Expected SensorEvent instance, got {type(event).__name__}")
        with self._lock:
            stored = deepcopy(event)
            if stored.id is None:
                stored.id = self._next_sensor_id
                self._next_sensor_id += 1
            elif stored.id >= self._next_sensor_id:
                self._next_sensor_id = stored.id + 1
            self._sensor_events.append(stored)
            return int(stored.id)

    def get_sensor_events(
        self,
        client_id: Optional[str] = None,
        limit: int = 50,
        unacknowledged_only: bool = False,
    ) -> List[SensorEvent]:
        with self._lock:
            if limit <= 0:
                return []
            filtered = self._sensor_events
            if client_id is not None:
                cid = client_id.strip()
                filtered = [e for e in filtered if e.client_id == cid]
            if unacknowledged_only:
                filtered = [e for e in filtered if not e.acknowledged]
            ordered = sorted(filtered, key=lambda e: (e.timestamp, e.id or 0), reverse=True)
            return [deepcopy(e) for e in ordered[:limit]]

    def acknowledge_sensor_event(self, event_id: int) -> bool:
        if not isinstance(event_id, int) or event_id <= 0:
            return False
        with self._lock:
            for e in self._sensor_events:
                if e.id == event_id:
                    e.acknowledged = True
                    return True
            return False
