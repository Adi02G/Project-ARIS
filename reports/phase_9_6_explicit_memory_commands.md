# ARIS Phase 9.6 — IntentRouter & Explicit Memory Commands Report

**Date:** 2026-10-06  
**Status:** COMPLETE (All Tests Passed)  
**Author:** ARIS Engineering Team  

---

## 1. Executive Summary

Phase 9.6 delivers deterministic intent routing and orchestrator dispatching for **explicit user memory directives**. This enables ARIS to save, recall, update, forget, and clear persistent declarative memories without reliance on external or local LLM inference for classification.

Key accomplishments:
1. **Deterministic Command Model**: Implemented `MemoryAction` enum (`memory_save`, `memory_recall`, `memory_forget`, `memory_clear`) and structured parser methods in `core/intent_router.py`.
2. **Explicit-Only Boundary**: Ordinary statements ("My name is Aditya.", "I like rock music.", "My favorite color is blue.") are strictly preserved as conversational queries (`GENERAL_LOCAL_QUERY`) and do not pollute long-term storage.
3. **Robust False-Positive Guards**: Casual questions and conversational statements containing "remember" ("Do you remember this movie?", "Remember when we went to college?", "Can you remember how this works?", "Remember the song I asked you to play") are protected from triggering memory modifications.
4. **Deterministic Upsert Support**: Extended `MemoryManager` with `upsert_memory()`, preventing duplicate rows when updating existing keys while strictly preserving the initial `created_at` timestamp.
5. **Speech Purity & Natural Feedback**: Orchestrator produces clean, conversational natural language confirmations. Zero internal IDs, table rows, JSON, or SQL syntax reach Piper TTS.
6. **Sub-Millisecond Speed**: Deterministic classification executes in ~12 µs per query; end-to-end command dispatch executes in ~0.09 ms.

---

## 2. Existing Memory Intent Architecture Before Phase 9.6

Prior to Phase 9.6, memory command handling in ARIS was a rudimentary stub:
- `core/intent_router.py` used coarse regex matching:
  ```python
  MEMORY_PATTERNS = [
      r"\b(forget everything|reset memory|wipe memory|clear memory|clear conversation)\b",
      r"\b(remember that|don't forget that|save this to memory|what is my name)\b",
  ]
  ```
- `core/orchestrator.py` handled `Intent.MEMORY_REQUEST` via a basic check:
  ```python
  if any(k in lower for k in ("forget", "reset", "wipe", "clear")):
      self.reset_memory()
      self._speak_and_record("Okay, I have wiped our conversation memory.", img_path)
  ```
  Commands such as "Remember that my favorite color is blue" were ignored by the handler and fell through to the local LLM. Conversely, "Forget my name" wiped the short-term conversation list rather than forgetting a persistent fact.

---

## 3. New Memory Command Patterns

Phase 9.6 introduces the `MemoryAction` enum:

```python
class MemoryAction(str, Enum):
    SAVE = "memory_save"
    RECALL = "memory_recall"
    FORGET = "memory_forget"
    CLEAR = "memory_clear"
```

The `IntentRouter` processes requests through targeted parsers:
- `_parse_memory_clear(text)`
- `_parse_memory_recall(text)`
- `_parse_memory_forget(text)`
- `_parse_memory_save(text)`
- `_match_explicit_memory(text) -> Optional[IntentResult]`

---

## 4. Save Parsing (`memory_save`)

Save commands require explicit directives (e.g. `Remember that...`, `Remember my...`, `Please remember that...`, `Save to memory that...`, `Don't forget that...`).

The payload following the prefix is parsed into:
- `category`: Broad domain (`profile`, `preference`, `fact`, `custom`).
- `key`: Semantic identifier (e.g. `name`, `city`, `favorite_color`, `favorite_genre`, `wifi_password`).
- `value`: Declarative content.

### Supported Patterns
| Input Form | Category | Key | Value | Status |
| :--- | :--- | :--- | :--- | :---: |
| "Remember that my name is Aditya." | `profile` | `name` | `Aditya` | `valid` |
| "Please remember that my favorite color is blue." | `preference` | `favorite_color` | `blue` | `valid` |
| "Remember that I prefer rock music." | `preference` | `music_preference` | `rock music` | `valid` |
| "Remember that I live in Berlin." | `profile` | `city` | `Berlin` | `valid` |
| "Save to memory that my birthday is May 5th." | `profile` | `birthday` | `May 5th` | `valid` |
| "Remember that the wifi password is secret." | `fact` | `wifi_password` | `secret` | `valid` |
| "Remember that apple banana cherry." | `None` | `None` | `None` | `unparseable` |

**Unparseable Safety**: If an explicit save command cannot be structured with high confidence, ARIS returns conversational clarification without storing corrupt data or guessing keys.

---

## 5. Recall Behavior (`memory_recall`)

Recall handles queries querying stored knowledge:

1. **Key-Specific Recall**:
   - "What is my name?" -> `"Your name is Aditya."`
   - "What is my favorite color?" -> `"Your favorite color is blue."`
   - "Where do I live?" -> `"You live in Berlin."`
   - Missing Key: `"I don't have any saved memories about that yet."`
2. **Category-Specific Recall**:
   - "What do you remember about my preferences?" -> `"Here is what I remember about your preferences: your favorite color is blue, and your favorite genre is rock."`
3. **General Recall**:
   - "What do you remember about me?" / "What do you remember?" -> `"Here is what I remember: your name is Aditya, your favorite color is blue, and you live in Berlin."`
   - Empty Storage: `"I don't have any saved memories about you yet."`

---

## 6. Forget Behavior (`memory_forget`)

Deletes specific long-term memories:
- "Forget my favorite color." / "Forget that my favorite color is blue." -> Identifies `preference/favorite_color`, calls `memory_manager.forget(entry.id)`, and responds `"I have forgotten your favorite color."`
- "Forget that I live in Berlin." -> Identifies `profile/city`, deletes entry.
- Missing item: `"I don't have any saved memory about that."`
- Ambiguous item (multiple candidates share keyword): `"I found multiple memories matching that. Could you please specify which one you would like me to forget?"`

---

## 7. Clear Behavior (`memory_clear`)

Strict domain separation between long-term memories and conversation turns:
- **Clear All Memories**: "Clear all my memories.", "Forget everything you remember about me.", "Delete all saved memories."
  - Calls `memory_manager.clear_memories()`.
  - Responds: `"I have cleared all your saved long-term memories."`
  - Leaves short-term conversation turns intact.
- **Clear Conversation**: "Clear conversation.", "Reset memory.", "Wipe our conversation history."
  - Calls `orchestrator.reset_memory()`.
  - Responds: `"Okay, I have cleared our conversation history."`
  - Leaves long-term declarative memories intact.

---

## 8. Update & Upsert Behavior

Added `MemoryManager.upsert_memory(category, key, value, confidence, metadata) -> int`:
- Checks `get_memory_by_key(category, key)`.
- If entry exists:
  - Updates `value`, `confidence`, `metadata`, and sets `updated_at = time.time()`.
  - Preserves initial `created_at` timestamp.
  - Returns existing `id` without creating duplicate records.
- If entry does not exist:
  - Calls `remember(...)` creating a new entry.
- Orchestrator response acknowledges the update: `"I've updated your favorite color: it is now red."`

---

## 9. Intent Precedence

Deterministic routing order ensures specialized systems are never overridden:
1. `VISION_REQUEST` (Image present or vision trigger phrases)
2. `MEMORY_REQUEST` (Explicit memory directives)
3. `SYSTEM_COMMAND` (Device time, hardware status)
4. `WEB_SEARCH` (Explicit internet queries)
5. `LIVE_INFORMATION` (Weather, news, finance)
6. `MEDIA_REQUEST` (Music playback, pause/resume)
7. `COMPLEX_MULTI_STEP_TASK`
8. `GENERAL_LOCAL_QUERY` (Fallback default)

Queries such as "Play my favorite song" or "Play remember me" match `MEDIA_REQUEST` and are never intercepted by memory routing.

---

## 10. Orchestrator Integration

`core/orchestrator.py` dispatches explicit memory intents via `_handle_memory_request()`:
- No LLM generation needed for explicit commands.
- Results in zero latency and predictable output.
- Completing a memory command symmetrically records a normal `ConversationTurn` (e.g. `User: Remember my name is Aditya.` / `Assistant: I will remember that your name is Aditya.`).
- Memory entries are not duplicated in conversation memory.

---

## 11. False-Positive Tests

Phrases tested that must NOT trigger memory operations:
- `"Do you remember this movie?"` -> `GENERAL_LOCAL_QUERY`
- `"Remember when we went to college?"` -> `GENERAL_LOCAL_QUERY`
- `"Can you remember how this works?"` -> `GENERAL_LOCAL_QUERY`
- `"Remember the song I asked you to play"` -> `GENERAL_LOCAL_QUERY`
- `"Remember to buy groceries tomorrow"` -> `GENERAL_LOCAL_QUERY`
- `"My name is Aditya."` -> `GENERAL_LOCAL_QUERY`
- `"I like rock music."` -> `GENERAL_LOCAL_QUERY`
- `"My favorite color is blue."` -> `GENERAL_LOCAL_QUERY`

---

## 12. TTS Purity

Every memory response sent to `tts_enqueue_callback` was audited:
- Zero SQL statements (`SELECT`, `INSERT`, `UPDATE`).
- Zero curly braces or JSON objects.
- Zero internal database IDs (`id=123`).
- Zero Python object representations (`MemoryEntry(...)`, `None`).
- Strictly natural conversational English sentences.

---

## 13. Persistence Validation

Verified with SQLite (`test_sqlite_restart_persistence`):
1. User: "Remember that my name is Aditya." & "Remember that I live in Berlin." -> Stored in SQLite database file.
2. Complete teardown and process exit.
3. Fresh instances initialized pointing to the same file.
4. User: "What is my name?" -> Recalled: `"Your name is Aditya."`
5. User: "Forget my name." -> Deleted.
6. Process exit and reload.
7. User: "What is my name?" -> `"I don't have any saved memories about that yet."` (Deletion persisted).
8. Location "Berlin" remained intact.

---

## 14. Test Results

### Test Suite: `scratch/test_memory_commands.py` (15/15 PASS)
| Test Case | Description | Result |
| :--- | :--- | :---: |
| `test_explicit_save_routing` | Save profile, preferences, facts, and alternate phrasings | **PASS** |
| `test_unparseable_explicit_save` | Unparseable save returns clarification; no corrupt memory | **PASS** |
| `test_non_explicit_statements_route_to_local_query` | Declarative statements without directives route to local LLM | **PASS** |
| `test_recall_routing` | Recall all, category-specific, and key-specific queries | **PASS** |
| `test_forget_routing` | Forget by key, value, and topic phrases | **PASS** |
| `test_clear_routing` | Clear all memories vs conversation reset separation | **PASS** |
| `test_false_positive_prevention` | Non-memory phrases with "remember" route to local query | **PASS** |
| `test_intent_precedence` | Media and Vision commands take precedence over memory | **PASS** |
| `test_orchestrator_save_recall_forget_execution` | End-to-end memory lifecycle through Orchestrator | **PASS** |
| `test_orchestrator_unparseable_save_safety` | Friendly error feedback on unparseable save | **PASS** |
| `test_orchestrator_ambiguous_forget` | Clarification requested for ambiguous memory forget | **PASS** |
| `test_upsert_preserves_created_at_and_prevents_duplicates` | Upsert updates value, preserves created_at, no duplicates | **PASS** |
| `test_sqlite_restart_persistence` | Full restart persistence and deletion survival with SQLite | **PASS** |
| `test_tts_speech_purity` | Zero SQL, JSON, IDs, or raw objects sent to TTS | **PASS** |
| `test_classification_and_execution_performance` | Latency benchmarking | **PASS** |

### Regression Suites
- Cumulative Memory Tests (`test_memory_interface.py`, `test_sqlite_memory.py`, `test_memory_manager.py`, `test_orchestrator_memory_integration.py`): **78/78 PASS**
- Frozen Phase 8 Media Player (`test_media_player.py`): **16/16 PASS**
- Frozen Phase 7 Vision Camera (`test_mock_camera.py`): **2/2 PASS**
- **Total Tests Across Suite: 111/111 PASS (100% success)**

---

## 15. Performance Overhead

| Metric | Measured Value |
| :--- | :--- |
| **Intent Classification Latency** | **11.72 µs / query** (0.012 ms) |
| **End-to-End Memory Command Dispatch** | **0.088 ms / command** |
| **Overhead relative to Voice/LLM Pipeline** | < 0.01% (Effectively zero latency) |

---

## 16. Scope Boundary Confirmations

As mandated by ARIS Phase 9 specification:
- Automatic fact extraction from general dialogue is **NOT** implemented (Phase 9.7).
- Sensitive data filtering and memory wipe guards are **NOT** implemented (Phase 9.8).
- Vector databases, semantic search, and embeddings are **NOT** implemented.
- Task Planner is **NOT** implemented (Phase 10).
- Phase 6 Audio Agent remains **STRICTLY FROZEN**.
- Phase 8 Media Agent remains **STRICTLY FROZEN**.

---

## 17. Phase 9.7 Readiness

With Phase 9.6 complete:
- Explicit memory commands operate reliably and deterministically.
- Long-term memories can be saved, updated, retrieved, forgotten, and cleared across application restarts.
- System is prepared for Phase 9.7: **Long-Term Fact Extraction & Retrieval** (automatic background fact identification from normal conversation).
