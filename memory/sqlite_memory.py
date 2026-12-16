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
    DEFAULT_CLIENT_ID,
    DEFAULT_SESSION_ID,
    MemoryEntry,
    SensorEvent,
    SessionOwnershipError,
    SessionRecord,
)

DEFAULT_DB_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_DB_PATH = DEFAULT_DB_DIR / "aris_memory.db"
CURRENT_SCHEMA_VERSION = 3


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

                if current_version < 2:
                    self._apply_schema_v2(cursor)
                    cursor.execute(
                        "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (2, ?);",
                        (time.time(),),
                    )

                if current_version < 3:
                    self._apply_schema_v3(cursor)
                    cursor.execute(
                        "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (3, ?);",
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

    def _apply_schema_v2(self, cursor: sqlite3.Cursor) -> None:
        """Apply Version 2 schema: session isolation, session registry, and sensor events."""
        cursor.execute("PRAGMA table_info(conversations);")
        existing_cols = {row[1] for row in cursor.fetchall()}

        if "session_id" not in existing_cols:
            cursor.execute(
                "ALTER TABLE conversations ADD COLUMN session_id TEXT NOT NULL DEFAULT 'legacy_default';"
            )
        if "client_id" not in existing_cols:
            cursor.execute(
                "ALTER TABLE conversations ADD COLUMN client_id TEXT NOT NULL DEFAULT 'legacy';"
            )

        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_conversations_session_id ON conversations(session_id, id);"
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL,
                client_type TEXT NOT NULL,
                created_at REAL NOT NULL,
                last_active_at REAL NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}'
            );
            """
        )
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sessions_client_id ON sessions(client_id);")

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sensor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id TEXT NOT NULL,
                sensor_type TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                timestamp REAL NOT NULL,
                acknowledged INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_sensor_events_client_ts ON sensor_events(client_id, timestamp DESC);"
        )

        cursor.execute(
            "SELECT COUNT(*) FROM conversations WHERE session_id = ?;",
            (DEFAULT_SESSION_ID,),
        )
        legacy_count = cursor.fetchone()[0]
        if legacy_count and legacy_count > 0:
            now = time.time()
            cursor.execute(
                """
                INSERT OR IGNORE INTO sessions (session_id, client_id, client_type, created_at, last_active_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    DEFAULT_SESSION_ID,
                    DEFAULT_CLIENT_ID,
                    "legacy",
                    now,
                    now,
                    json.dumps({"migrated_from_v1": True}),
                ),
            )

    def _apply_schema_v3(self, cursor: sqlite3.Cursor) -> None:
        """Apply Version 3 schema: per-owner memory isolation, orphan session backfill, and ownership indexes."""
        cursor.execute("PRAGMA table_info(memories);")
        mem_cols = {row[1] for row in cursor.fetchall()}
        if "client_id" not in mem_cols:
            cursor.execute(
                f"ALTER TABLE memories ADD COLUMN client_id TEXT NOT NULL DEFAULT '{DEFAULT_CLIENT_ID}';"
            )

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_memories_client_cat ON memories(client_id, category);")
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_conversations_client_session ON conversations(client_id, session_id, id);"
        )

        # Safely register any historical conversation sessions without exposing legacy data to real clients
        cursor.execute(
            """
            SELECT c.session_id, COALESCE(NULLIF(TRIM(c.client_id), ''), ?), MIN(c.timestamp), MAX(c.timestamp)
            FROM conversations c
            LEFT JOIN sessions s ON c.session_id = s.session_id
            WHERE s.session_id IS NULL
            GROUP BY c.session_id, COALESCE(NULLIF(TRIM(c.client_id), ''), ?);
            """,
            (DEFAULT_CLIENT_ID, DEFAULT_CLIENT_ID),
        )
        now = time.time()
        for sid, owner_cid, first_ts, last_ts in cursor.fetchall():
            clean_sid = (sid or "").strip() or DEFAULT_SESSION_ID
            clean_cid = (owner_cid or "").strip() or DEFAULT_CLIENT_ID
            cursor.execute(
                """
                INSERT OR IGNORE INTO sessions (session_id, client_id, client_type, created_at, last_active_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    clean_sid,
                    clean_cid,
                    "legacy" if clean_cid == DEFAULT_CLIENT_ID else "migrated",
                    float(first_ts or now),
                    float(last_ts or now),
                    json.dumps({"migrated_from_v2": True, "legacy_locked": clean_cid == DEFAULT_CLIENT_ID}),
                ),
            )

    def rollback_schema_v3_to_v2(self) -> int:
        """Reversible rollback helper downgrading schema metadata from v3 to v2 without deleting data."""
        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute("DROP INDEX IF EXISTS idx_memories_client_cat;")
                cursor.execute("DROP INDEX IF EXISTS idx_conversations_client_session;")
                cursor.execute("DELETE FROM schema_version WHERE version >= 3;")
                cursor.execute(
                    "INSERT OR IGNORE INTO schema_version (version, applied_at) VALUES (2, ?);",
                    (time.time(),),
                )
                cursor.execute("SELECT MAX(version) FROM schema_version;")
                row = cursor.fetchone()
                return int(row[0]) if row and row[0] is not None else 2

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
                        INSERT INTO memories (category, key, value, confidence, created_at, updated_at, metadata, client_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            entry.category.strip().lower(),
                            entry.key.strip(),
                            entry.value.strip(),
                            float(entry.confidence),
                            created_at,
                            updated_at,
                            meta_str,
                            entry.client_id,
                        ),
                    )
                    return int(cursor.lastrowid)
                else:
                    cursor.execute(
                        """
                        INSERT INTO memories (id, category, key, value, confidence, created_at, updated_at, metadata, client_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            category = excluded.category,
                            key = excluded.key,
                            value = excluded.value,
                            confidence = excluded.confidence,
                            created_at = excluded.created_at,
                            updated_at = excluded.updated_at,
                            metadata = excluded.metadata,
                            client_id = excluded.client_id;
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
                            entry.client_id,
                        ),
                    )
                    return entry.id

    def get_memory(self, memory_id: int, client_id: Optional[str] = None) -> Optional[MemoryEntry]:
        """Retrieve a stored memory entry by its unique ID, optionally scoped by client_id."""
        if not isinstance(memory_id, int) or memory_id <= 0:
            return None

        with self._lock:
            self._ensure_open()
            cursor = self._conn.cursor()
            if client_id is not None:
                cursor.execute(
                    """
                    SELECT id, category, key, value, confidence, created_at, updated_at, metadata, client_id
                    FROM memories
                    WHERE id = ? AND client_id = ?;
                    """,
                    (memory_id, client_id.strip()),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, category, key, value, confidence, created_at, updated_at, metadata, client_id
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
                client_id=row[8] or DEFAULT_CLIENT_ID,
            )

    def update_memory(self, entry: MemoryEntry, client_id: Optional[str] = None) -> bool:
        """Update an existing memory entry matching entry.id (and optional owner client_id)."""
        if not isinstance(entry, MemoryEntry):
            raise TypeError(f"Expected MemoryEntry instance, got {type(entry).__name__}")
        if entry.id is None or not isinstance(entry.id, int) or entry.id <= 0:
            raise ValueError("Cannot update MemoryEntry without a valid positive integer id.")

        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                if client_id is not None:
                    cursor.execute(
                        "SELECT created_at FROM memories WHERE id = ? AND client_id = ?;",
                        (entry.id, client_id.strip()),
                    )
                else:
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

    def delete_memory(self, memory_id: int, client_id: Optional[str] = None) -> bool:
        """Delete a stored memory entry by ID, optionally scoped to owner client_id."""
        if not isinstance(memory_id, int) or memory_id <= 0:
            return False

        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                if client_id is not None:
                    cursor.execute(
                        "DELETE FROM memories WHERE id = ? AND client_id = ?;",
                        (memory_id, client_id.strip()),
                    )
                else:
                    cursor.execute("DELETE FROM memories WHERE id = ?;", (memory_id,))
                return cursor.rowcount > 0

    def list_memories(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> List[MemoryEntry]:
        """List stored memories, optionally filtered by category and/or owner client_id."""
        with self._lock:
            self._ensure_open()
            cursor = self._conn.cursor()
            clauses: List[str] = []
            params: List[Any] = []
            if category is not None:
                clauses.append("category = ?")
                params.append(category.strip().lower())
            if client_id is not None:
                clauses.append("client_id = ?")
                params.append(client_id.strip())
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            cursor.execute(
                f"""
                SELECT id, category, key, value, confidence, created_at, updated_at, metadata, client_id
                FROM memories
                {where_sql}
                ORDER BY id ASC;
                """,
                tuple(params),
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
                        client_id=r[8] or DEFAULT_CLIENT_ID,
                    )
                )
            return results

    def clear_memories(
        self,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Remove long-term memories, optionally scoped by category and/or client_id."""
        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                clauses: List[str] = []
                params: List[Any] = []
                if category is not None:
                    clauses.append("category = ?")
                    params.append(category.strip().lower())
                if client_id is not None:
                    clauses.append("client_id = ?")
                    params.append(client_id.strip())
                where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                cursor.execute(f"DELETE FROM memories {where_sql};", tuple(params))
                return cursor.rowcount

    # =========================================================================
    # SHORT-TERM CONVERSATION HISTORY METHODS
    # =========================================================================

    def save_conversation_turn(self, turn: ConversationTurn) -> int:
        """Append a complete user <-> assistant conversation turn, enforcing session ownership."""
        if not isinstance(turn, ConversationTurn):
            raise TypeError(f"Expected ConversationTurn instance, got {type(turn).__name__}")

        with self._lock:
            self._ensure_open()
            meta_str = json.dumps(turn.metadata) if turn.metadata else "{}"
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute("SELECT client_id FROM sessions WHERE session_id = ?;", (turn.session_id,))
                owner_row = cursor.fetchone()
                if owner_row is not None:
                    if owner_row[0] != turn.client_id:
                        raise SessionOwnershipError(
                            f"Access denied: session '{turn.session_id}' belongs to another client."
                        )
                    cursor.execute(
                        "UPDATE sessions SET last_active_at = ? WHERE session_id = ?;",
                        (time.time(), turn.session_id),
                    )
                else:
                    now = time.time()
                    cursor.execute(
                        """
                        INSERT INTO sessions (session_id, client_id, client_type, created_at, last_active_at, metadata)
                        VALUES (?, ?, ?, ?, ?, ?);
                        """,
                        (
                            turn.session_id,
                            turn.client_id,
                            "legacy" if turn.client_id == DEFAULT_CLIENT_ID else "api_client",
                            now,
                            now,
                            "{}",
                        ),
                    )

                if turn.id is None:
                    cursor.execute(
                        """
                        INSERT INTO conversations (user_message, assistant_message, timestamp, metadata, session_id, client_id)
                        VALUES (?, ?, ?, ?, ?, ?);
                        """,
                        (
                            turn.user_message,
                            turn.assistant_message,
                            float(turn.timestamp),
                            meta_str,
                            turn.session_id,
                            turn.client_id,
                        ),
                    )
                    return int(cursor.lastrowid)
                else:
                    cursor.execute(
                        """
                        INSERT INTO conversations (id, user_message, assistant_message, timestamp, metadata, session_id, client_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            user_message = excluded.user_message,
                            assistant_message = excluded.assistant_message,
                            timestamp = excluded.timestamp,
                            metadata = excluded.metadata,
                            session_id = excluded.session_id,
                            client_id = excluded.client_id;
                        """,
                        (
                            turn.id,
                            turn.user_message,
                            turn.assistant_message,
                            float(turn.timestamp),
                            meta_str,
                            turn.session_id,
                            turn.client_id,
                        ),
                    )
                    return turn.id

    def get_recent_conversation(
        self,
        limit: int = 10,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> List[ConversationTurn]:
        """Retrieve up to limit most recent conversation turns for a session, enforcing ownership when client_id is set."""
        with self._lock:
            self._ensure_open()
            if limit <= 0:
                return []

            target_session = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
            cursor = self._conn.cursor()
            if client_id is not None:
                clean_client = client_id.strip()
                cursor.execute("SELECT client_id FROM sessions WHERE session_id = ?;", (target_session,))
                owner_row = cursor.fetchone()
                if owner_row is not None and owner_row[0] != clean_client:
                    raise SessionOwnershipError(
                        f"Access denied: session '{target_session}' belongs to another client."
                    )
                cursor.execute(
                    """
                    SELECT id, user_message, assistant_message, timestamp, metadata, session_id, client_id
                    FROM conversations
                    WHERE session_id = ? AND client_id = ?
                    ORDER BY id DESC
                    LIMIT ?;
                    """,
                    (target_session, clean_client, limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, user_message, assistant_message, timestamp, metadata, session_id, client_id
                    FROM conversations
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT ?;
                    """,
                    (target_session, limit),
                )
            rows = cursor.fetchall()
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
                        session_id=r[5] or DEFAULT_SESSION_ID,
                        client_id=r[6] or DEFAULT_CLIENT_ID,
                    )
                )
            return results

    def clear_conversation(
        self,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> int:
        """Clear conversation turns for the specified session, enforcing ownership when client_id is set."""
        with self._lock:
            self._ensure_open()
            target_session = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
            with self._conn:
                cursor = self._conn.cursor()
                if client_id is not None:
                    clean_client = client_id.strip()
                    cursor.execute("SELECT client_id FROM sessions WHERE session_id = ?;", (target_session,))
                    owner_row = cursor.fetchone()
                    if owner_row is not None and owner_row[0] != clean_client:
                        raise SessionOwnershipError(
                            f"Access denied: session '{target_session}' belongs to another client."
                        )
                    cursor.execute(
                        "DELETE FROM conversations WHERE session_id = ? AND client_id = ?;",
                        (target_session, clean_client),
                    )
                else:
                    cursor.execute("DELETE FROM conversations WHERE session_id = ?;", (target_session,))
                return cursor.rowcount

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
        """Register a session or touch last_active_at for its verified owner; reject conflicting owners."""
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id cannot be empty.")
        if not isinstance(client_id, str) or not client_id.strip():
            raise ValueError("client_id cannot be empty.")
        if not isinstance(client_type, str) or not client_type.strip():
            raise ValueError("client_type cannot be empty.")

        sid = session_id.strip()
        cid = client_id.strip()
        ctype = client_type.strip()
        now = time.time()

        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute(
                    "SELECT session_id, client_id, client_type, created_at, last_active_at, metadata FROM sessions WHERE session_id = ?;",
                    (sid,),
                )
                row = cursor.fetchone()
                if row is not None:
                    if row[1] != cid:
                        raise SessionOwnershipError(
                            f"Access denied: session '{sid}' belongs to another client."
                        )
                    try:
                        existing_meta = json.loads(row[5]) if row[5] else {}
                    except Exception:
                        existing_meta = {}
                    if metadata:
                        existing_meta.update(metadata)
                    meta_str = json.dumps(existing_meta)
                    cursor.execute(
                        "UPDATE sessions SET last_active_at = ?, metadata = ? WHERE session_id = ? AND client_id = ?;",
                        (now, meta_str, sid, cid),
                    )
                    return SessionRecord(
                        session_id=row[0],
                        client_id=row[1],
                        client_type=row[2],
                        created_at=row[3],
                        last_active_at=now,
                        metadata=existing_meta,
                    )

                meta_dict = dict(metadata) if metadata else {}
                cursor.execute(
                    """
                    INSERT INTO sessions (session_id, client_id, client_type, created_at, last_active_at, metadata)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (sid, cid, ctype, now, now, json.dumps(meta_dict)),
                )
                return SessionRecord(
                    session_id=sid,
                    client_id=cid,
                    client_type=ctype,
                    created_at=now,
                    last_active_at=now,
                    metadata=meta_dict,
                )

    def get_session(self, session_id: str) -> Optional[SessionRecord]:
        """Look up a registered session by session_id."""
        if not isinstance(session_id, str) or not session_id.strip():
            return None
        with self._lock:
            self._ensure_open()
            cursor = self._conn.cursor()
            cursor.execute(
                "SELECT session_id, client_id, client_type, created_at, last_active_at, metadata FROM sessions WHERE session_id = ?;",
                (session_id.strip(),),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            try:
                meta = json.loads(row[5]) if row[5] else {}
            except Exception:
                meta = {}
            return SessionRecord(
                session_id=row[0],
                client_id=row[1],
                client_type=row[2],
                created_at=row[3],
                last_active_at=row[4],
                metadata=meta,
            )

    def save_sensor_event(self, event: SensorEvent) -> int:
        """Persist an IoT/hardware sensor event isolated from conversations."""
        if not isinstance(event, SensorEvent):
            raise TypeError(f"Expected SensorEvent instance, got {type(event).__name__}")
        with self._lock:
            self._ensure_open()
            payload_str = json.dumps(event.payload) if event.payload else "{}"
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO sensor_events (client_id, sensor_type, payload, timestamp, acknowledged)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (
                        event.client_id,
                        event.sensor_type,
                        payload_str,
                        float(event.timestamp),
                        1 if event.acknowledged else 0,
                    ),
                )
                return int(cursor.lastrowid)

    def get_sensor_events(
        self,
        client_id: Optional[str] = None,
        limit: int = 50,
        unacknowledged_only: bool = False,
    ) -> List[SensorEvent]:
        """Retrieve sensor events ordered newest-first."""
        with self._lock:
            self._ensure_open()
            if limit <= 0:
                return []
            clauses = []
            params: List[Any] = []
            if client_id is not None:
                clauses.append("client_id = ?")
                params.append(client_id.strip())
            if unacknowledged_only:
                clauses.append("acknowledged = 0")
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            cursor = self._conn.cursor()
            cursor.execute(
                f"""
                SELECT id, client_id, sensor_type, payload, timestamp, acknowledged
                FROM sensor_events
                {where_sql}
                ORDER BY timestamp DESC, id DESC
                LIMIT ?;
                """,
                tuple(params),
            )
            results: List[SensorEvent] = []
            for r in cursor.fetchall():
                try:
                    payload = json.loads(r[3]) if r[3] else {}
                except Exception:
                    payload = {}
                results.append(
                    SensorEvent(
                        id=r[0],
                        client_id=r[1],
                        sensor_type=r[2],
                        payload=payload,
                        timestamp=r[4],
                        acknowledged=bool(r[5]),
                    )
                )
            return results

    def acknowledge_sensor_event(self, event_id: int) -> bool:
        """Mark a persisted sensor event as acknowledged."""
        if not isinstance(event_id, int) or event_id <= 0:
            return False
        with self._lock:
            self._ensure_open()
            with self._conn:
                cursor = self._conn.cursor()
                cursor.execute(
                    "UPDATE sensor_events SET acknowledged = 1 WHERE id = ?;",
                    (event_id,),
                )
                return cursor.rowcount > 0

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
