"""ARIS Phase 9.3 — SQLite Persistent Storage Backend.

Provides:
SQLiteMemoryStore: ACID-compliant, crash-resilient implementation of BaseMemoryStore
using Python's standard-library sqlite3 module with WAL mode, parameterized queries,
schema versioning, and re-entrant thread safety.
"""

from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Union

from memory.memory_interface import (
    BaseMemoryStore,
    ConversationTurn,
    MemoryEntry,
)

DEFAULT_DB_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_DB_PATH = DEFAULT_DB_DIR / "aris_memory.db"
CURRENT_SCHEMA_VERSION = 1


class SQLiteMemoryStore(BaseMemoryStore):
    """ACID-compliant SQLite persistence backend for ARIS Memory System.

    Implements BaseMemoryStore using Python's standard library sqlite3.
    Features:
    - Thread-safe access via re-entrant lock (threading.RLock).
    - Write-Ahead Logging (WAL mode) and NORMAL synchronous PRAGMA for high concurrency
      and reduced SD-card write cycles on edge devices (Raspberry Pi).
    - Idempotent schema creation and schema versioning.
    - Zero external library dependencies.
    - Strict domain isolation between short-term conversation turns and long-term memories.
    """

    def __init__(self, db_path: Optional[Union[str, Path]] = None):
        """Initialize SQLiteMemoryStore with the specified database path.

        Args:
            db_path: Path to the SQLite database file, or ':memory:' for an in-memory db.
                     If None, defaults to os.environ.get('ARIS_DB_PATH') or 'data/aris_memory.db'.
        """
        self._lock = threading.RLock()

        if db_path is None:
            env_path = os.environ.get("ARIS_DB_PATH")
            self._db_path = Path(env_path) if env_path else DEFAULT_DB_PATH
        elif str(db_path) == ":memory:":
            self._db_path = ":memory:"
        else:
            self._db_path = Path(db_path)

        if self._db_path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self._db_path)), exist_ok=True)

        self._conn: Optional[sqlite3.Connection] = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            timeout=5.0,
        )

        self._configure_pragmas()
        self._initialize_schema()

    @property
    def db_path(self) -> Union[str, Path]:
        """Return the database path used by this store."""
        return self._db_path

    def _ensure_open(self) -> None:
        """Ensure connection is currently active."""
        if self._conn is None:
            raise RuntimeError("Database connection is closed.")

    def _configure_pragmas(self) -> None:
        """Apply performance, concurrency, and durability PRAGMAs."""
        if self._conn is None:
            return

        # Enforce foreign key constraints
        self._conn.execute("PRAGMA foreign_keys = ON;")
        # Set 5-second busy timeout to wait rather than fail if locked
        self._conn.execute("PRAGMA busy_timeout = 5000;")

        # Apply WAL mode and NORMAL synchronous for persistent file databases
        if self._db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.execute("PRAGMA synchronous = NORMAL;")

    def _initialize_schema(self) -> None:
        """Initialize or migrate the database schema to the latest version."""
        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_version (
                        version INTEGER PRIMARY KEY,
                        applied_at REAL NOT NULL
                    );
                    """
                )
                cursor.execute("SELECT MAX(version) FROM schema_version;")
                row = cursor.fetchone()
                current_version = row[0] if (row and row[0] is not None) else 0

                if current_version < 1:
                    self._apply_schema_v1(cursor)
                    cursor.execute(
                        "INSERT INTO schema_version (version, applied_at) VALUES (1, ?);",
                        (time.time(),),
                    )

    def _apply_schema_v1(self, cursor: sqlite3.Cursor) -> None:
        """Apply Version 1 schema: memories and conversations tables + indexes."""
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL COLLATE NOCASE,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                confidence REAL NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}'
            );
            """
        )
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_memories_category ON memories(category);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_memories_key ON memories(key);")

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_message TEXT NOT NULL,
                assistant_message TEXT NOT NULL,
                timestamp REAL NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}'
            );
            """
        )
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_timestamp ON conversations(timestamp);")

    # =========================================================================
    # LONG-TERM MEMORY METHODS
    # =========================================================================

    def save_memory(self, entry: MemoryEntry) -> int:
        """Persist a new memory entry or save an entry with a specified ID.

        Args:
            entry: MemoryEntry instance containing memory details.

        Returns:
            int: The assigned unique positive integer ID for the memory entry.
        """
        if not isinstance(entry, MemoryEntry):
            raise TypeError(f"Expected MemoryEntry instance, got {type(entry).__name__}")

        with self._lock:
            self._ensure_open()
            meta_str = json.dumps(entry.metadata) if entry.metadata else "{}"
            now = time.time()
            created_at = float(entry.created_at) if entry.created_at else now
            updated_at = float(entry.updated_at) if entry.updated_at else now

            with self._conn:
                cursor = self._conn.cursor()
                if entry.id is None:
                    cursor.execute(
                        """
                        INSERT INTO memories (category, key, value, confidence, created_at, updated_at, metadata)
                        VALUES (?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            entry.category.strip().lower(),
                            entry.key.strip(),
                            entry.value.strip(),
                            float(entry.confidence),
                            created_at,
                            updated_at,
                            meta_str,
                        ),
                    )
                    return int(cursor.lastrowid)
                else:
                    cursor.execute(
                        """
                        INSERT INTO memories (id, category, key, value, confidence, created_at, updated_at, metadata)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            category = excluded.category,
                            key = excluded.key,
                            value = excluded.value,
                            confidence = excluded.confidence,
                            created_at = excluded.created_at,
                            updated_at = excluded.updated_at,
                            metadata = excluded.metadata;
                        """,
                        (
                            entry.id,
                            entry.category.strip().lower(),
                            entry.key.strip(),
                            entry.value.strip(),
                            float(entry.confidence),
                            created_at,
                            updated_at,
                            meta_str,
                        ),
                    )
                    return entry.id

    def get_memory(self, memory_id: int) -> Optional[MemoryEntry]:
        """Retrieve a stored memory entry by its unique ID.

        Args:
            memory_id: Positive integer ID of the target entry.

        Returns:
            Optional[MemoryEntry]: The matching MemoryEntry if found, or None.
        """
        if not isinstance(memory_id, int) or memory_id <= 0:
            return None

        with self._lock:
            self._ensure_open()
            cursor = self._conn.cursor()
            cursor.execute(
                """
                SELECT id, category, key, value, confidence, created_at, updated_at, metadata
                FROM memories
                WHERE id = ?;
                """,
                (memory_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return None

            try:
                meta = json.loads(row[7]) if row[7] else {}
            except Exception:
                meta = {}

            return MemoryEntry(
                id=row[0],
                category=row[1],
                key=row[2],
                value=row[3],
                confidence=row[4],
                created_at=row[5],
                updated_at=row[6],
                metadata=meta,
            )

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
        if not isinstance(entry, MemoryEntry):
            raise TypeError(f"Expected MemoryEntry instance, got {type(entry).__name__}")
        if entry.id is None or not isinstance(entry.id, int) or entry.id <= 0:
            raise ValueError("Cannot update MemoryEntry without a valid positive integer id.")

        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute("SELECT created_at FROM memories WHERE id = ?;", (entry.id,))
                row = cursor.fetchone()
                if row is None:
                    return False

                orig_created_at = row[0]
                now = time.time()
                meta_str = json.dumps(entry.metadata) if entry.metadata else "{}"

                cursor.execute(
                    """
                    UPDATE memories
                    SET category = ?, key = ?, value = ?, confidence = ?, created_at = ?, updated_at = ?, metadata = ?
                    WHERE id = ?;
                    """,
                    (
                        entry.category.strip().lower(),
                        entry.key.strip(),
                        entry.value.strip(),
                        float(entry.confidence),
                        float(orig_created_at),
                        float(now),
                        meta_str,
                        entry.id,
                    ),
                )
                return True

    def delete_memory(self, memory_id: int) -> bool:
        """Delete a stored memory entry by ID.

        Args:
            memory_id: Unique ID of the memory entry to remove.

        Returns:
            bool: True if entry was found and deleted, False if not found.
        """
        if not isinstance(memory_id, int) or memory_id <= 0:
            return False

        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute("DELETE FROM memories WHERE id = ?;", (memory_id,))
                return cursor.rowcount > 0

    def list_memories(self, category: Optional[str] = None) -> List[MemoryEntry]:
        """List stored memories, optionally filtered by category.

        Args:
            category: Optional category filter string (case-insensitive).
                      If None, returns all stored memories.

        Returns:
            List[MemoryEntry]: List of matching MemoryEntry instances ordered by ID ascending.
        """
        with self._lock:
            self._ensure_open()
            cursor = self._conn.cursor()
            if category is not None:
                normalized_cat = category.strip().lower()
                cursor.execute(
                    """
                    SELECT id, category, key, value, confidence, created_at, updated_at, metadata
                    FROM memories
                    WHERE category = ?
                    ORDER BY id ASC;
                    """,
                    (normalized_cat,),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, category, key, value, confidence, created_at, updated_at, metadata
                    FROM memories
                    ORDER BY id ASC;
                    """
                )
            rows = cursor.fetchall()
            results: List[MemoryEntry] = []
            for r in rows:
                try:
                    meta = json.loads(r[7]) if r[7] else {}
                except Exception:
                    meta = {}
                results.append(
                    MemoryEntry(
                        id=r[0],
                        category=r[1],
                        key=r[2],
                        value=r[3],
                        confidence=r[4],
                        created_at=r[5],
                        updated_at=r[6],
                        metadata=meta,
                    )
                )
            return results

    def clear_memories(self, category: Optional[str] = None) -> int:
        """Remove long-term memories. Must NOT affect conversation history.

        Args:
            category: Optional category to clear. If None, clears all long-term memories.

        Returns:
            int: The number of memory entries removed.
        """
        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                if category is not None:
                    normalized_cat = category.strip().lower()
                    cursor.execute("DELETE FROM memories WHERE category = ?;", (normalized_cat,))
                else:
                    cursor.execute("DELETE FROM memories;")
                return cursor.rowcount

    # =========================================================================
    # SHORT-TERM CONVERSATION HISTORY METHODS
    # =========================================================================

    def save_conversation_turn(self, turn: ConversationTurn) -> int:
        """Append a complete user <-> assistant conversation turn.

        Args:
            turn: ConversationTurn instance.

        Returns:
            int: Assigned unique integer turn ID.
        """
        if not isinstance(turn, ConversationTurn):
            raise TypeError(f"Expected ConversationTurn instance, got {type(turn).__name__}")

        with self._lock:
            self._ensure_open()
            meta_str = json.dumps(turn.metadata) if turn.metadata else "{}"
            with self._conn:
                cursor = self._conn.cursor()
                if turn.id is None:
                    cursor.execute(
                        """
                        INSERT INTO conversations (user_message, assistant_message, timestamp, metadata)
                        VALUES (?, ?, ?, ?);
                        """,
                        (turn.user_message, turn.assistant_message, float(turn.timestamp), meta_str),
                    )
                    return int(cursor.lastrowid)
                else:
                    cursor.execute(
                        """
                        INSERT INTO conversations (id, user_message, assistant_message, timestamp, metadata)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            user_message = excluded.user_message,
                            assistant_message = excluded.assistant_message,
                            timestamp = excluded.timestamp,
                            metadata = excluded.metadata;
                        """,
                        (turn.id, turn.user_message, turn.assistant_message, float(turn.timestamp), meta_str),
                    )
                    return turn.id

    def get_recent_conversation(self, limit: int = 10) -> List[ConversationTurn]:
        """Retrieve up to limit most recent conversation turns in chronological order.

        Args:
            limit: Maximum number of recent turns to retrieve (default 10).
                   If limit <= 0, returns an empty list.

        Returns:
            List[ConversationTurn]: Chronologically ordered list (oldest to newest
            within the retrieved window).
        """
        with self._lock:
            self._ensure_open()
            if limit <= 0:
                return []

            cursor = self._conn.cursor()
            cursor.execute(
                """
                SELECT id, user_message, assistant_message, timestamp, metadata
                FROM conversations
                ORDER BY id DESC
                LIMIT ?;
                """,
                (limit,),
            )
            rows = cursor.fetchall()
            # Reverse descending rows to restore chronological order (oldest to newest)
            rows.reverse()

            results: List[ConversationTurn] = []
            for r in rows:
                try:
                    meta = json.loads(r[4]) if r[4] else {}
                except Exception:
                    meta = {}
                results.append(
                    ConversationTurn(
                        id=r[0],
                        user_message=r[1],
                        assistant_message=r[2],
                        timestamp=r[3],
                        metadata=meta,
                    )
                )
            return results

    def clear_conversation(self) -> int:
        """Clear all conversation history turns. Must NOT affect long-term memories.

        Returns:
            int: Number of conversation turns removed.
        """
        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute("DELETE FROM conversations;")
                return cursor.rowcount

    # =========================================================================
    # RESOURCE MANAGEMENT
    # =========================================================================

    def close(self) -> None:
        """Close the SQLite database connection safely."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                finally:
                    self._conn = None

    def __enter__(self) -> "SQLiteMemoryStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
