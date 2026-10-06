# ARIS Phase 9.1: Memory System Architecture Audit Report

**Status:** PASS  
**Date:** 2026-10-05  
**Audit Purpose:** Comprehensive pre-implementation architectural audit for Phase 9 (Memory System), analyzing current conversation state lifecycles, persistence mechanisms, storage backends, retrieval strategies, intent integration, privacy/deletion controls, and Raspberry Pi 5 hardware compatibility.  
**Constraint Verification:** Audit and inspection only. Zero production code modified. Zero new dependencies installed. Phase 6 (Audio Agent) and Phase 8 (Media Agent) remain strictly frozen and untouched.

---

## 1. Executive Summary

ARIS has successfully achieved voice-driven multimodal autonomy across Phase 6 (Audio Agent with Faster-Whisper, Piper TTS, and OpenWakeWord), Phase 7 (Vision Agent with camera capture, Moondream, and OCR), and Phase 8 (Media Agent with YouTube search, stream resolution, and native LibVLC playback). All 30 regression suites pass consistently, and audio/media subsystems are signed off and frozen.

However, an inspection of the current codebase reveals that ARIS is fundamentally **amnesic**:
1. **Zero State Survives Process Restarts:** Conversation history exists purely in transient Python heap memory (`self.session_memory = []`). Closing the application completely wipes all context.
2. **Asymmetric In-Memory Recording:** Within a single running session, `core/orchestrator.py` only records assistant responses to `self.session_memory`. The user's queries are injected into LLM calls on-the-fly but are never appended to session memory. Consequently, multi-turn follow-ups lack user prompt history.
3. **Orphaned Legacy Persistence:** A legacy file `memory.json` exists in the project root containing a pre-Phase 2 prompt and a single canned assistant greeting. The save logic in `agent.py` (`save_chat_history()`) is only called on GUI window destruction and attempts to save `agent.py`'s unused, empty `session_memory`.
4. **Unhandled Memory Commands:** While `Intent.MEMORY_REQUEST` exists in `core/intent_router.py`, `core/orchestrator.py` only implements a wipe stub (`"forget/reset/wipe/clear"` resets the in-memory array). Declarative commands like *"Remember that my name is Aditya"* or queries like *"What is my name?"* either fall through to generic web search or return conversational fallbacks without storing or retrieving structured facts.
5. **No Structured Knowledge Base:** User preferences, facts, nicknames, locations, and previous task outcomes cannot be recorded or leveraged in future turns.

Phase 9 establishes the **ARIS Memory System**: a local, offline-first, dual-tier memory architecture combining a **Short-Term Conversation Buffer** (bounded sliding window of recent dialogue turns) and a **Structured Long-Term Memory Store** (declarative user facts, preferences, and entity knowledge) powered by embedded **SQLite**. This design introduces zero external dependencies, maintains an ultra-low memory/CPU footprint for Raspberry Pi 5, ensures strict user privacy, and cleanly prepares ARIS for Phase 10 Task Planning.

---

## 2. Current Architecture

ARIS currently operates via the following modular layers:

```
Voice / GUI Input
       ↓
AudioAgent (sounddevice / PortAudio + Faster-Whisper) [FROZEN]
       ↓
IntentRouter (Deterministic regex + Local LLM fallback)
       ↓
Orchestrator (Central dispatch & context assembly)
 ├── LLMManager (Ollama abstraction: gemma3:1b / moondream)
 ├── InternetAgent (Tavily / Brave / DDGS)
 ├── VisionAgent (Camera + Moondream + OCR)
 ├── MediaAgent (YouTube search + resolver + LibVLC) [FROZEN]
 └── StateManager (BotStates & SoundManager)
```

### Component State Audit:
- **`core/orchestrator.py`**: Holds `self.session_memory = []` and `self.permanent_memory = [{"role": "system", "content": self.system_prompt}]`. Constructs the prompt passed to `LLMManager`.
- **`core/llm_manager.py`**: Interacts with the local Ollama daemon. Exposes `chat()`, `chat_stream()`, and `query_vision()`. Accepts raw message lists: `[{"role": "system"|"user"|"assistant", "content": str}]`.
- **`core/intent_router.py`**: Defines `Intent.MEMORY_REQUEST` mapped to target handler `"memory_manager"`. Matches a limited set of regex patterns for forgetting/remembering.
- **`core/state_manager.py`**: Coordinates UI facial expressions and WAV sound feedback across states (`idle`, `listening`, `thinking`, `speaking`, `capturing`, `warmup`, `searching`, `offline`, `error`).
- **`agent.py`**: The application entrypoint. Initializes all subsystems. Defines legacy `load_chat_history()` and `save_chat_history()` reading/writing to `memory.json`.
- **`memory/` package**: Directory exists with only an empty `__init__.py`. No memory modules exist.

---

## 3. Current Conversation State Flow

### Step-by-Step Execution Trace:
1. **User Input:** Voice transcription arrives from `AudioAgent` (or text from GUI).
2. **Intent Classification:** `IntentRouter.classify(text)` is invoked:
   - If matching `MEMORY_PATTERNS`, classified as `Intent.MEMORY_REQUEST`.
   - In `orchestrator.py`:
     ```python
     if intent_result.intent == Intent.MEMORY_REQUEST:
         lower = text.lower()
         if any(k in lower for k in ("forget", "reset", "wipe", "clear")):
             self.reset_memory()
             self._speak_and_record("Okay, I have wiped our conversation memory.", img_path)
             return
     ```
   - If not matching the wipe keywords (e.g. *"Remember that I love classical music"*), execution falls through to the general LLM path.
3. **Context Construction (Orchestrator lines 265–278):**
   ```python
   if intent_result.intent == Intent.GENERAL_LOCAL_QUERY:
       messages = [{"role": "system", "content": local_prompt}] + self.session_memory + [{"role": "user", "content": text}]
   else:
       messages = self.permanent_memory + self.session_memory + [{"role": "user", "content": text}]
   ```
4. **LLM Generation:** `self.llm_manager.chat_stream(messages)` streams response tokens to screen and Piper TTS.
5. **Session Recording (Asymmetry Bug):**
   - At the completion of streaming (line 374):
     `self.session_memory.append({"role": "assistant", "content": full_response})`
   - In `_speak_and_record()` (line 507):
     `self.session_memory.append({"role": "assistant", "content": clean_text})`
   - **Crucial Finding:** The user message `{"role": "user", "content": text}` is **never appended** to `self.session_memory`. `self.session_memory` accumulates only assistant messages.
6. **Process Termination:**
   - When closing the GUI, `agent.py` executes:
     ```python
     def save_chat_history(self):
         full = self.permanent_memory + self.session_memory
         conv = full[1:]
         if len(conv) > 10: conv = conv[-10:]
         with open(MEMORY_FILE, "w") as f:
             json.dump([full[0]] + conv, f, indent=4)
     ```
   - Because `agent.py`'s own `self.session_memory` is never populated by `Orchestrator`, `memory.json` remains stale and is never updated with live conversation data.

---

## 4. Memory Requirements

ARIS must distinguish between distinct memory scopes to maintain high conversational relevance without bloating the local context window or degrading response latency:

| Memory Scope | Description | Persistence | Example |
|---|---|---|---|
| **Working Context** | Immediate back-and-forth turns in the current dialogue session. | Session-only (in-memory + session cache) | User: *"What's the weather in Paris?"*<br>User: *"How about tomorrow?"* |
| **User Profile / Facts** | Stable, explicit facts regarding the user. | Long-term (durable database) | *"My name is Aditya."*<br>*"I live in Bangalore."* |
| **User Preferences** | User behavioral preferences and defaults. | Long-term (durable database) | *"I prefer metric units."*<br>*"Always keep explanations brief."* |
| **Episodic Summaries** | Condensed recaps of past long conversation sessions. | Long-term (durable database) | *"Discussed quantum computing basics and suggested 3 books."* |
| **Temporary Tool State** | Ephemeral state during tool operations (active stream, camera image path). | Transient (lifetime of single command) | `current_source = "https://..."`<br>`last_captured_image = "temp.jpg"` |
| **Task State (Future)** | Intermediate multi-step plan progress for Phase 10. | Task lifetime | `completed_steps = [1, 2]`, `next_step = 3` |

---

## 5. Short-Term vs Long-Term Memory

A dual-tier memory system provides the optimal balance of conversational fluency and persistent personalization:

```
┌────────────────────────────────────────────────────────┐
│                   ARIS MEMORY SYSTEM                   │
├───────────────────────────┬────────────────────────────┤
│    SHORT-TERM MEMORY      │      LONG-TERM MEMORY      │
│   (Conversation Buffer)   │       (Knowledge Base)     │
├───────────────────────────┼────────────────────────────┤
│ • Recent dialogue turns   │ • Explicit facts & profile │
│ • User + Assistant pairs  │ • User preferences         │
│ • Bounded sliding window  │ • Entity relations         │
│ • FIFO eviction           │ • Keyword / category index │
│ • Cleared on reset / wipe │ • Persists across restarts │
│ • Low latency (<0.1ms)    │ • Controlled update/delete │
└───────────────────────────┴────────────────────────────┘
```

### Comparative Matrix:

| Dimension | Short-Term Memory (Conversation Buffer) | Long-Term Memory (Knowledge Base) |
|---|---|---|
| **Primary Purpose** | Conversational continuity, pronoun resolution, context follow-ups | Personalization, identity continuity, persistent preferences |
| **Data Structure** | Sequential list of `ConversationTurn` objects | Structured key-value / entity records in relational tables |
| **Capacity Policy** | Sliding window (configurable: default 8–10 turns / 4–5 rounds) | Scalable database records (hundreds to thousands of entries) |
| **Storage Location** | In-memory deque + SQLite session audit log | SQLite persistent database file (`aris_memory.db`) |
| **Eviction Policy** | First-In, First-Out (FIFO) when window exceeds turn limit | Explicit user deletion, key overwrite, or user wipe |
| **Inference Injection**| Appended sequentially into LLM message array | Injected into system prompt context as structured profile block |

---

## 6. Storage Options Evaluation

Storage technologies were evaluated against ARIS constraints: Windows development PC, future Raspberry Pi 5 deployment, local/offline operation, reliability on unexpected power cuts, zero bloat, and fast query execution.

| Technology | Dependency Burden | RAM Overhead | Query Latency | Reliability & ACID | Raspberry Pi 5 Suitability | Recommendation |
|---|---|---|---|---|---|---|
| **SQLite (`sqlite3`)** | **Zero** (Standard Library) | **< 3 MB** | **< 0.5 ms** | **ACID, WAL mode, atomic** | **Optimal** (native C, zero daemons) | **SELECTED (Primary)** |
| **JSON Files** | Zero (Standard Library) | ~5–10 MB (full parse) | 1–5 ms | Vulnerable to power-cut corruption | Acceptable for small exports, risky as DB | Fallback / Export Only |
| **JSONL Files** | Zero (Standard Library) | Low (append-only) | Slow for random query | Append-safe, poor relational indexing | Mediocre for complex lookup | Diagnostic logging only |
| **PostgreSQL / MySQL** | Extreme (external service) | > 150 MB | 2–10 ms | Enterprise grade, high overhead | Poor (unnecessary resource drain) | REJECTED |
| **Vector DB (Chroma/FAISS)**| High (PyTorch, ONNX, libs) | > 350–700 MB | 50–200 ms (CPU embedding) | Varies; high memory pressure | Poor (RAM contention with Ollama) | DEFERRED |

### Storage Decision: Embedded SQLite (`sqlite3`)
- **Zero New Dependencies:** Included in Python standard library (`sqlite3` v3.49.1 verified in `./venv`).
- **Data Safety:** Supports Write-Ahead Logging (`PRAGMA journal_mode=WAL`), ensuring atomic transactions and corruption resistance on sudden power loss (critical for Raspberry Pi SD cards).
- **Relational Integrity:** Allows indexed queries on categories (`profile`, `preference`, `fact`), timestamps, and keys.
- **Microsecond Speed:** Sub-millisecond lookups on indexed columns, adding negligible latency to the voice pipeline.

---

## 7. Retrieval Strategy

### How Memories Will Be Retrieved:

```
User Query
    │
    ├── 1. Short-Term Context Retrieval:
    │      Retrieve last N turns from Conversation Buffer (sliding window)
    │
    ├── 2. Core Profile Retrieval:
    │      Always inject active user profile (name, language, core preferences)
    │      into the System Prompt header (< 80 tokens)
    │
    └── 3. Query-Specific Entity Retrieval:
           If query mentions known entities or intent is MEMORY_REQUEST,
           lookup matching keys in SQLite (exact match, prefix, or SQLite FTS5)
```

### Vector Search Analysis: Is a Vector Database Needed for Phase 9?
- **Conclusion:** **NO. Vector database is NOT needed for Phase 9 and should be deferred.**
- **Technical Rationale:**
  1. **Scale Realism:** A personal assistant on a Raspberry Pi manages dozens to hundreds of user facts, not hundreds of thousands of documents. Scanning or indexing 200 rows in SQLite takes **0.2 milliseconds**.
  2. **Hardware Constraints:** Running an embedding model (like `all-MiniLM-L6-v2` or `nomic-embed-text`) requires 200–500MB of RAM and 100–300ms of CPU compute on Raspberry Pi 5 per turn. This directly competes with `gemma3:1b` (1.5GB) and `moondream` (1.8GB) in the 4GB/8GB RAM budget.
  3. **Deterministic Superiority:** When a user asks *"What is my dog's name?"*, an exact/keyword lookup for key=`dog_name` or entity=`dog` is 100% deterministic, whereas vector similarity can yield fuzzy, hallucinated, or irrelevant context.
  4. **Built-in Full-Text Search (FTS5):** SQLite includes the FTS5 extension natively, providing tokenized keyword search and ranking without any external vector libraries.

---

## 8. Privacy and Memory Controls

ARIS must provide transparent, user-controlled privacy safeguards:

1. **Explicit Memory Storage:**
   - Natural language triggers: *"Remember that [fact]"*, *"Don't forget that [preference]"*.
   - System confirms storage with clean TTS speech: *"I've remembered that your favorite drink is coffee."*
2. **Explicit Memory Inspection:**
   - Commands: *"What do you know about me?"*, *"What do you remember?"*.
   - ARIS summarizes stored knowledge cleanly without exposing database IDs or technical schema.
3. **Targeted Forgetting:**
   - Commands: *"Forget my location"*, *"Delete my preferences"*.
   - Deletes matching keys and confirms removal.
4. **Complete Wipe:**
   - Commands: *"Forget everything"*, *"Reset all memory"*, *"Clear conversation"*.
   - Wipes conversation history and long-term memory store upon explicit confirmation.
5. **Sensitive Information Redaction:**
   - Automatically detects patterns like credit cards, API keys, passwords, and tokens via regex and refuses to store them in persistent memory, responding: *"For your security, I do not store passwords or financial information."*
6. **Test Isolation:**
   - All tests use in-memory SQLite (`:memory:`) or isolated test database fixtures in `scratch/`, guaranteeing zero pollution of production memory.

---

## 9. Proposed Architecture

Phase 9 introduces the `memory/` package structured as follows:

```
memory/
├── __init__.py               # Package exports
├── memory_interface.py       # Data models (MemoryEntry, ConversationTurn) & BaseMemoryStore
├── sqlite_store.py           # SQLite implementation (WAL mode, thread-safe, atomic)
├── mock_memory.py            # Fast, deterministic in-memory mock for unit tests
└── memory_manager.py         # Domain controller: manages buffer, extraction, retrieval, context
```

### Core Data Models:

```python
@dataclass
class ConversationTurn:
    id: Optional[int]
    role: str                  # "user" | "assistant" | "system"
    content: str
    timestamp: float           # time.time()
    intent: Optional[str] = None
    metadata: dict = field(default_factory=dict)

@dataclass
class MemoryEntry:
    id: Optional[int]
    category: str              # "profile" | "preference" | "fact" | "custom"
    key: str                   # e.g., "user_name", "user_city", "favorite_music"
    value: str                 # e.g., "Aditya", "Bangalore", "Queen"
    confidence: float = 1.0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    access_count: int = 0
```

### Class Responsibilities:
- **`BaseMemoryStore`**: Abstract interface defining CRUD contracts for conversation turns and structured memory entries.
- **`SQLiteMemoryStore`**: Production engine implementing `BaseMemoryStore` with SQLite (`conversation_history` and `user_memories` tables), thread synchronization via locks, and WAL journal mode.
- **`MockMemoryStore`**: In-memory dictionary/list store for 0-latency unit testing without touching disk.
- **`MemoryManager`**: Central coordinator. Manages:
  1. Recording user and assistant turns into conversation buffer.
  2. Maintaining bounded sliding window (e.g. 10 turns max).
  3. Extracting and storing declarative facts from user statements.
  4. Retrieving relevant memory entries for prompt assembly.
  5. Generating clean context strings for LLM injection.
  6. Executing wipe, forget, and delete commands.

---

## 10. Integration Points

```
Voice / User Input
       ↓
AudioAgent (sounddevice) [FROZEN]
       ↓
IntentRouter (Classify intent; detect MEMORY_REQUEST)
       ↓
Orchestrator.handle_request(text)
 ├── 1. MemoryManager.record_turn(role="user", text=text)
 ├── 2. If Intent == MEMORY_REQUEST:
 │       └── MemoryManager.handle_memory_command(text) → Speech confirmation
 ├── 3. If standard query:
 │       ├── MemoryManager.get_llm_context(current_query=text)
 │       │    ├── Profile & Stored Facts Context String
 │       │    └── Sliding Window of Recent Conversation Turns
 │       ├── LLMManager.chat_stream(messages)
 │       └── MemoryManager.record_turn(role="assistant", text=response)
 └── 4. TTS Spoken Output
```

### Strict Freezing Verification:
- **`AudioAgent`**: Stays completely untouched. Operates as pure audio I/O.
- **`MediaAgent`**: Stays completely untouched. MediaAgent methods (`play`, `pause`, `resume`, `stop`) remain isolated.
- **`VisionAgent`**: Vision queries can optionally record the resulting visual summary into conversation turns via Orchestrator without altering `VisionAgent` itself.

---

## 11. Phase 10 Compatibility (Task Planner)

When the Phase 10 Task Planner is implemented, multi-step execution requires:
1. **Procedural Task State**: What steps were planned, which succeeded, and what intermediate data was generated.
2. **Context Persistence across Steps**: A multi-step task like *"Look at this receipt, calculate the tax, and save the total"* spans Vision, Local Math, and Memory.
3. **Clean Decoupling**:
   - `MemoryManager` will provide a dedicated ephemeral `task_context` partition or metadata field in `ConversationTurn` so that procedural step details do not contaminate permanent declarative user facts.
   - Long-term memory entries remain clean user facts (e.g. `"tax_rate": "18%"`), while temporary sub-goal execution state lives in the task context.

---

## 12. Raspberry Pi 5 Considerations

The proposed SQLite + In-Memory sliding buffer design is tailored for Raspberry Pi 5:
- **Memory Footprint**: SQLite engine overhead is `< 3 MB`. In-memory conversation buffer of 10 turns consumes `< 10 KB`.
- **CPU & Thermal Overhead**: SQLite operations execute in `< 1 ms` on Cortex-A76 cores. Zero background vector indexing threads ensure no CPU throttling.
- **SD Card Protection**: SQLite configured with `PRAGMA synchronous = NORMAL; PRAGMA journal_mode = WAL;` batches writes and prevents fragmentation, avoiding SD card write wear.
- **Zero Network Dependency**: 100% offline, matching ARIS's core philosophy: *Local by Default, Internet When Necessary*.

---

## 13. Testing Strategy

Following the rigorous standards of Phase 7 and Phase 8, Phase 9 will implement dedicated, independent test suites:

1. **`test_memory_interface.py`**: Validate dataclasses (`MemoryEntry`, `ConversationTurn`), serialization/deserialization, and abstract interface contracts.
2. **`test_mock_memory.py`**: Verify all CRUD operations on `MockMemoryStore` deterministically without filesystem dependencies.
3. **`test_sqlite_memory_store.py`**: Verify real SQLite store: table creation, inserts, updates, queries, deletions, WAL mode, transaction rollback, and file corruption recovery.
4. **`test_memory_manager.py`**: Verify `MemoryManager` turn recording, sliding window truncation, context prompt generation, and memory extraction rules.
5. **`test_orchestrator_memory_integration.py`**: Verify Orchestrator multi-turn conversation flow, prompt assembly with memory, user prompt inclusion, and `"forget everything"` wipe commands.
6. **`test_explicit_memory_commands.py`**: Verify explicit fact commands (*"Remember that my name is..."*, *"What is my name?"*, *"Forget my name"*), rejection of sensitive tokens, and TTS purity.
7. **`test_voice_memory_e2e.py`**: End-to-end voice test verifying speech transcription -> intent classification -> memory storage/retrieval -> TTS verification.
8. **`test_memory_performance_and_stability.py`**: Measure latency (< 2ms for memory ops), memory leak checks (100 consecutive turns with zero unbounded RSS growth), thread concurrency, and process restart persistence.
9. **Full Regression Suite**: Run all 30 existing Phase 8 regression suites (`scratch/run_phase_8_13_regression.py`) to confirm zero regressions in Audio, Vision, or Media subsystems.

---

## 14. Risks and Open Questions

1. **Context Window Saturation on Gemma 3 1B:**
   - *Risk:* Passing excessive past conversation turns can cause Gemma 3 1B inference on CPU to slow down significantly.
   - *Mitigation:* Enforce a strict sliding window limit (configurable: default 8–10 turns max) and truncate turns older than the window.
2. **Fact Extraction Precision (Regex vs LLM):**
   - *Risk:* Parsing user statements like *"My brother's dog's name is Max"* using regex alone can be brittle.
   - *Mitigation:* Two-stage extraction: deterministic regex fast-path for common patterns (*"my name is X"*, *"I live in Y"*, *"remember that X is Y"*), with optional LLM JSON extraction fallback when uncertain.
3. **Contradictory Memories:**
   - *Risk:* User says *"I live in Bangalore"*, and weeks later says *"I moved to London"*.
   - *Mitigation:* Key-based deduplication (`key="user_city"`). New statements update the existing key and timestamp, archiving or overwriting the previous value.
4. **Power Loss During Write:**
   - *Risk:* Sudden power loss on Raspberry Pi corrupting an open database.
   - *Mitigation:* SQLite WAL mode + atomic transactions ensure database rollback and consistency on startup.

---

## 15. Recommended Phase 9 Implementation Plan

To ensure clean validation, zero regression, and iterative sign-off, Phase 9 is structured into 10 focused sub-phases:

- **Phase 9.1: Memory Architecture & Design Audit** *(Current Phase — Complete)*
- **Phase 9.2: Memory Abstractions & Mock Memory Store** (`memory/memory_interface.py`, `memory/mock_memory.py`, unit test suite)
- **Phase 9.3: SQLite Persistent Memory Backend** (`memory/sqlite_store.py`, WAL mode, CRUD, persistence tests)
- **Phase 9.4: MemoryManager Coordinator & Context Builder** (`memory/memory_manager.py`, sliding window, context assembly)
- **Phase 9.5: Orchestrator Conversation Turn Integration** (`core/orchestrator.py` turn recording, symmetric user/assistant storage)
- **Phase 9.6: IntentRouter & Explicit Memory Commands** (`core/intent_router.py` store/query/reset patterns, entity extraction)
- **Phase 9.7: Long-Term Fact Extraction & Retrieval** (Declarative memory lookup, system prompt profile injection)
- **Phase 9.8: Privacy, Sensitive Data Guards & Memory Wipe** (Targeted deletion, complete wipe, security filters)
- **Phase 9.9: Memory Performance, Concurrency & Restart Persistence Validation** (Stress testing, restart reload, thread safety)
- **Phase 9.10: Final Memory Agent Sign-Off & Freeze** (Full regression against Phase 6, 7, 8, formal report, freeze)

---

## 16. Files Targeted for Phase 9 Implementation

### New Files to Create:
- `memory/memory_interface.py` — Dataclasses (`ConversationTurn`, `MemoryEntry`) and abstract `BaseMemoryStore`.
- `memory/sqlite_store.py` — Production SQLite storage backend with WAL mode.
- `memory/mock_memory.py` — In-memory mock store for testing.
- `memory/memory_manager.py` — Domain manager coordinating conversation buffer, fact storage, and context injection.
- `scratch/test_memory_interface.py` — Unit tests for data structures.
- `scratch/test_sqlite_memory_store.py` — Tests for SQLite persistence and transactions.
- `scratch/test_memory_manager.py` — Tests for buffer management and sliding window.
- `scratch/test_orchestrator_memory.py` — Integration tests for Orchestrator turn handling.
- `scratch/test_memory_e2e.py` — End-to-end voice and command memory verification.

### Existing Production Files to Update in Subsequent Phases:
- `core/orchestrator.py` — Connect `MemoryManager`, record user + assistant turns, inject memory context into LLM prompts.
- `core/intent_router.py` — Enhance `MEMORY_PATTERNS` to route store, query, and delete commands.
- `agent.py` — Initialize `MemoryManager` in application lifecycle and decommission legacy `memory.json` handling.
- `config.json` — Add memory configuration keys (`memory_db_path`, `max_history_turns`).
- `TRACKER.md` — Track sub-phase progress.

### Frozen Files (STRICTLY PRESERVED / NO MODIFICATIONS):
- `agents/audio_agent.py` — Frozen (Phase 6).
- `agents/media_agent.py` — Frozen (Phase 8).
- `tools/media_player.py` — Frozen (Phase 8).
- `tools/media_search.py` — Frozen (Phase 8).
- `tools/media_resolver.py` — Frozen (Phase 8).
- `agents/vision_agent.py` — Complete (Phase 7).
- `tools/camera.py` — Complete (Phase 7).
