# ARIS Phase 9.4 — MemoryManager Coordinator and Context Builder Report

**Date:** 2026-10-06  
**Project:** ARIS (Artificial Responsive Intelligence System)  
**Status:** COMPLETE (26/26 tests passed, 58/58 cumulative memory tests passed)  
**Author:** ARIS Development Agent  

---

## 1. Objective

The objective of Phase 9.4 is to create the high-level `MemoryManager` facade (`memory/memory_manager.py`) that coordinates both short-term conversation turns and long-term structured memories above the `BaseMemoryStore` interface.

`MemoryManager` acts as the single entry point for all conversation and memory handling in ARIS, managing bounded sliding-window conversation context, declarative memory recall, and deterministic prompt context construction for future LLM injection—while keeping the underlying storage engine completely decoupled and hidden.

---

## 2. MemoryManager Architecture

`MemoryManager` sits directly between future agent coordinators (such as `Orchestrator`) and the storage layer (`BaseMemoryStore`):

```
       Orchestrator / IntentRouter (Future Phase 9.5 / 9.6)
                               ↓
                        MemoryManager
             (Facade, Sliding Window, Context Builder)
                               ↓
                        BaseMemoryStore
                        ↗             ↖
           MockMemoryStore          SQLiteMemoryStore
           (In-Memory Unit Tests)   (Production Persistent DB)
```

- **Facade Pattern:** Hides all storage mechanics, table schemas, and lock coordination from callers. Callers interact with simple semantic operations (`record_conversation_turn`, `get_recent_conversation`, `remember`, `get_memory_by_key`, `build_context`).
- **Complete Turn Pairs:** Enforces creation and validation of complete `ConversationTurn` pairs (`user_message` + `assistant_message`), permanently resolving asymmetric conversation history tracking.
- **Deterministic Formatting:** Formats conversation history and long-term memory into structured, clean, passive text blocks suitable for LLM prompt context without accidental execution hazards.

---

## 3. Dependency Injection

`MemoryManager` requires a `BaseMemoryStore` injected at initialization:
```python
class MemoryManager:
    def __init__(
        self,
        store: BaseMemoryStore,
        default_context_turns: int = DEFAULT_CONTEXT_TURNS,
    ):
        ...
```
- **Engine Agnostic:** Can be instantiated with `MockMemoryStore()` for instant, offline unit tests without disk I/O, or `SQLiteMemoryStore(db_path)` for durable production operations.
- **Type Enforced:** Strictly verifies `isinstance(store, BaseMemoryStore)` upon initialization; raises `TypeError` on invalid stores.
- **Zero Coupling:** `MemoryManager` contains zero imports of SQLite, file system drivers, or database connection logic.

---

## 4. Conversation Management

Exposes high-level conversation handling methods:
- `record_conversation_turn(user_message, assistant_message, metadata=None, timestamp=None) -> int`:
  - Validates user and assistant messages via `ConversationTurn` post-init checks (rejects empty or whitespace-only messages).
  - Persists atomic pair to underlying store.
  - Returns positive integer turn ID.
- `get_recent_conversation(limit=None) -> List[ConversationTurn]`:
  - Defaults to `default_context_turns` (10 turns) if `limit` is unspecified.
  - Returns turns in strict chronological order (oldest to newest within the retrieved window).
- `clear_conversation() -> int`:
  - Clears short-term conversation turns and returns count.
  - Strictly preserves long-term memories intact.

---

## 5. Sliding Context Window

- **Bounded Window Configuration:** Configurable default window defined by `DEFAULT_CONTEXT_TURNS = 10` (customizable in constructor or per-call).
- **Chronological Preservation:** When more than 10 turns are recorded (e.g. 15 turns), `get_recent_conversation()` returns exactly the 10 newest turns, ordered from turn 6 to turn 15 (oldest first, newest last).
- **Prompt Safety:** Prevents unbounded context growth, ensuring predictable token consumption on edge hardware (Raspberry Pi 5 with `gemma3:1b`).

---

## 6. Long-Term Memory API

Provides intuitive declarative memory methods:
- `remember(category, key, value, confidence=1.0, metadata=None, entry_id=None) -> int`:
  - Constructs validated `MemoryEntry` and persists it. Returns assigned memory ID.
- `get_memory(memory_id: int) -> Optional[MemoryEntry]`:
  - Retrieves memory by integer ID.
- `get_memory_by_key(category: str, key: str) -> Optional[MemoryEntry]`:
  - Case-insensitive semantic key lookup within a category. Returns first matching `MemoryEntry` or `None`.
- `update_memory(entry: MemoryEntry) -> bool`:
  - Updates an existing memory while preserving `created_at` timestamp.
- `forget(memory_id: int) -> bool`:
  - Deletes memory by ID. Returns `True` if found and removed, `False` otherwise.
- `list_memories(category=None) -> List[MemoryEntry]`:
  - Lists all stored memories or filters by category.
- `clear_memories(category=None) -> int`:
  - Clears memories (or category subset) and returns count. Leaves conversation history intact.

---

## 7. Context Builder

`MemoryManager` provides three deterministic context formatting methods:

### 1. `format_conversation_context(limit=None) -> str`
```
[CONVERSATION HISTORY]
User: Hello ARIS
Assistant: Greetings! How can I help?

User: What is the capital of France?
Assistant: The capital of France is Paris.
```
- Returns `""` if no conversation history exists.
- Slices newest turns up to `limit` in strict chronological order.

### 2. `format_memory_context(category=None) -> str`
```
[LONG-TERM MEMORY]
- preference/favorite_genre: Rock
- profile/user_name: Aditya
```
- Returns `""` if no memories exist.
- Sorts entries deterministically by `(category.lower(), key.lower(), id)` ensuring 100% reproducible prompt generation.

### 3. `build_context(...) -> str`
```python
def build_context(
    self,
    include_conversation: bool = True,
    include_memories: bool = True,
    conversation_limit: Optional[int] = None,
    memory_category: Optional[str] = None,
) -> str
```
- Combines formatted conversation history and long-term memory blocks separated by clean double newlines.
- Supports individual toggles (`include_conversation`, `include_memories`).
- Returns `""` if both sections are disabled or empty.
- Completely side-effect free and idempotent.

---

## 8. Mock & SQLite Compatibility

Validated across both storage engines via `scratch/test_memory_manager.py`:
- **Parity Test:** Executed identical sequences of turns and memories on `MemoryManager(MockMemoryStore())` and `MemoryManager(SQLiteMemoryStore())`; verified 100% identical outputs for IDs, counts, and `build_context()` text.
- **Persistence & Restart Test:** Saved conversation turns and memories to SQLite via `MemoryManager`, executed `close()`, instantiated a brand new `MemoryManager(SQLiteMemoryStore(temp_db))`, and verified complete survival of all records and identical reconstructed context.

---

## 9. Test Results

### Suite: `scratch/test_memory_manager.py`
- **Total Tests:** 26
- **Passed:** 26
- **Failed:** 0
- **Duration:** 0.135s

Test Groups:
- **Construction & DI (4 tests):** Mock store injection, SQLite store injection, invalid store rejection, invalid limit validation.
- **Conversation Management (3 tests):** Validation on empty messages, metadata and timestamp retention, clearing conversation.
- **Bounded Context Window (2 tests):** 15-turn sliding window (turns 6–15 retained in order), explicit limit override.
- **Long-Term Memory Operations (5 tests):** Remember & get, get_memory_by_key, update memory, forget, list and clear.
- **Context Builder Formatting (5 tests):** Empty context, conversation-only, memory-only, combined context, deterministic repeated calls.
- **Domain Isolation (2 tests):** Clearing conversation leaves memories; clearing memory leaves conversation.
- **Backend Parity & Restart (2 tests):** Mock vs. SQLite parity, SQLite restart persistence.
- **Decoupling Audit (1 test):** AST import inspection verifying zero prohibited imports.
- **Performance Benchmark (1 test):** Latency profiling over 100 iterations.

### Cumulative Suite Status:
- `scratch/test_memory_manager.py`: **26/26 PASSED**
- `scratch/test_sqlite_memory.py`: **24/24 PASSED**
- `scratch/test_memory_interface.py`: **34/34 PASSED**
- Regression (`test_media_player.py`, `test_mock_camera.py`): **18/18 PASSED**

---

## 10. Performance Baseline

Benchmarked over 100 operations in `TestPerformanceBenchmark`:

| Operation | Latency (ms) | Latency (µs) |
| :--- | :---: | :---: |
| `get_memory()` | **0.006 ms** | **6.3 µs** |
| `remember()` | **0.010 ms** | **9.5 µs** |
| `record_conversation_turn()` | **0.017 ms** | **17.5 µs** |
| `get_recent_conversation(10)` | **0.062 ms** | **61.5 µs** |
| `build_context()` | **0.384 ms** | **383.9 µs** |

Total context building overhead is ~0.38 ms, which is virtually zero compared to local LLM inference (~300–800 ms).

---

## 11. Security & Context Integrity

- **Passive Data Formatting:** Memory facts and past conversation turns are framed under explicit markdown block headers (`[CONVERSATION HISTORY]` and `[LONG-TERM MEMORY]`).
- **No Executable Injections:** Context builder outputs plain natural language text with zero JSON action tools (`{"action": ...}`) or prompt escape sequences.
- **No Mutation on Retrieval:** `build_context()` and formatting methods are strictly read-only and side-effect free.

---

## 12. Files Changed

### Created
- `memory/memory_manager.py`: `MemoryManager` implementation and `DEFAULT_CONTEXT_TURNS`.
- `scratch/test_memory_manager.py`: 26 unit tests covering all features and AST decoupling.
- `reports/phase_9_4_memory_manager.md`: Full architectural report.

### Modified
- `memory/__init__.py`: Cleanly exported `MemoryManager` and `DEFAULT_CONTEXT_TURNS`.
- `TRACKER.md`: Marked Phase 9.4 COMPLETE, Phase 9.5 NEXT.

---

## 13. Known Limitations

- Automatic fact extraction from natural conversation is not implemented (Phase 9.7).
- Context injection into live Orchestrator requests is not active (Phase 9.5).
- IntentRouter explicit memory commands (`remember that...`, `what do you remember...`) are not wired (Phase 9.6).
- Sensitive information scrubbing (passwords, tokens) is not active (Phase 9.8).

---

## 14. Phase 9.5 Readiness

With `MemoryManager` complete and verified:
- Phase 9.5 will inject `MemoryManager` into `core/orchestrator.py`.
- `_speak_and_record` and user input processing will record complete `ConversationTurn`s into `MemoryManager`.
- The synthesized LLM prompt will pull recent conversation context dynamically from `MemoryManager.build_context()`.

---

## Architectural Boundary Confirmations
- **Orchestrator was NOT modified.**
- **IntentRouter was NOT modified.**
- **Automatic memory extraction was NOT implemented.**
- **Privacy filtering was NOT implemented.**
- **Vector search was NOT implemented.**
- **Embeddings were NOT implemented.**
- **Audio Agent remains FROZEN.**
- **Media Agent remains FROZEN.**
