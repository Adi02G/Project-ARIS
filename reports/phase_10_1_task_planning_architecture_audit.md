# ARIS Phase 10.1: Task Planning Architecture Audit Report

**Status:** COMPLETE (AUDIT & DESIGN ONLY)  
**Date:** 2026-10-06  
**Auditor:** Antigravity (Google DeepMind Advanced Agentic Coding)  
**Target Milestone:** ARIS Phase 10 (Task Planning)  
**Production Code Changes:** ZERO (0)  

---

## 1. Executive Summary

This report documents the architectural audit and design foundation for **ARIS Phase 10: Task Planning**.

Prior phases have established robust, frozen subsystems:
- **Phase 6 Audio Agent:** Faster-Whisper STT, Piper TTS, OpenWakeWord (FROZEN).
- **Phase 7 Vision Agent:** Camera capture, Moondream visual question answering, OCR (FROZEN).
- **Phase 8 Media Agent:** YouTube audio search, stream resolution, LibVLC playback (FROZEN).
- **Phase 9 Memory System:** SQLite persistent storage, bounded sliding window, explicit commands, automatic fact extraction, centralized privacy firewall (FROZEN).

Currently, ARIS operates on an **atomic, single-intent dispatch paradigm**. Each user utterance is mapped to exactly one handler (`local_llm`, `internet_agent`, `vision_agent`, `media_agent`, or `memory_manager`). While a limited heuristic exists for compound information retrieval (e.g. combining math, weather, and time queries), ARIS possesses **no generalized capability to decompose, sequence, track, or execute multi-step or multi-agent workflows** (e.g. *"Find a restaurant, remember it, and play music"*).

This audit defines the boundaries, interfaces, execution model, and safeguards for the future Task Planner. The proposed architecture introduces a decoupled, lightweight, deterministic-first **Task Planning Engine** that coordinates existing agents without modifying frozen subsystems or competing with the central Orchestrator.

---

## 2. Current ARIS Architecture

```text
Voice / GUI Input
       ↓
AudioAgent (sounddevice / PortAudio + Faster-Whisper) [FROZEN]
       ↓
IntentRouter (Deterministic regex + Local LLM fallback)
       ↓
Orchestrator (Central conversational dispatch & context assembler)
 ├── LLMManager (Ollama abstraction: gemma3:1b / moondream)
 ├── StateManager (BotStates & SoundManager)
 ├── InternetAgent (Tavily AI Search / Brave / DDGS)
 ├── VisionAgent (Camera + Moondream + OCR) [FROZEN]
 ├── MediaAgent (YouTube search + stream resolver + LibVLC) [FROZEN]
 ├── MemoryManager (Dual-tier SQLite store + PrivacyGuard) [FROZEN]
 └── FactExtractor (Background declarative fact extraction) [FROZEN]
```

### Component Roles & Boundaries:
1. **`core/orchestrator.py`**: The authoritative conversational coordinator. Receives user queries, interacts with `IntentRouter`, calls specialized handlers, prompts the LLM, synthesizes speech for Piper TTS, and logs conversation history.
2. **`core/intent_router.py`**: Classifies inputs into `Intent` enums. Possesses an existing `Intent.COMPLEX_MULTI_STEP_TASK` enum pointing to target handler `"task_planner"`, but lacks generalized decomposition.
3. **`tools/` and `agents/`**: Provide domain capabilities (camera, web search, media playback, memory persistence).

---

## 3. Current Request Flow & Traces

To identify architectural gaps, representative user requests were traced through the existing codebase:

### Request A: "What is the weather today?"
- **Classification:** `IntentRouter` matches `LIVE_PATTERNS` -> `Intent.LIVE_INFORMATION`.
- **Dispatch:** `Orchestrator` invokes `InternetAgent.search("weather today")` via Tavily.
- **Synthesis:** Search summary passed to `LLMManager.chat()` with speech purity prompt.
- **Speech:** Piper TTS synthesizes the response; turn recorded in `MemoryManager`.
- **Verdict:** Clean, optimal single-step flow.

### Request B: "Play some music."
- **Classification:** `IntentRouter` matches `MEDIA_PATTERNS` -> `Intent.MEDIA_REQUEST`.
- **Dispatch:** `Orchestrator` calls `MediaAgent.play_query("music")`.
- **Execution:** Decoupled YouTube search -> stream resolution -> native LibVLC playback.
- **Verdict:** Clean, optimal single-step flow.

### Request C: "Look at this image and tell me what you see."
- **Classification:** `IntentRouter` matches `VISION_PATTERNS` -> `Intent.VISION_REQUEST`.
- **Dispatch:** `Orchestrator` invokes `VisionAgent.capture_and_analyze(prompt)`.
- **Execution:** Camera frame captured -> Moondream local VQA model -> description spoken.
- **Verdict:** Clean, optimal single-step flow.

### Request D: "Remember that my favorite color is blue."
- **Classification:** `IntentRouter` matches explicit memory directives -> `Intent.MEMORY_REQUEST`.
- **Dispatch:** `Orchestrator` parses `preference / favorite_color / blue`.
- **Persistence:** `MemoryPrivacyGuard.validate()` passes -> `MemoryManager.upsert_memory()`.
- **Verdict:** Clean, optimal single-step flow.

### Request E: "Find a good restaurant nearby, remember it, and play some music."
- **Current Behavior:**
  1. `_detect_compound_query()` in `IntentRouter` searches for conjunctions, but only recognizes hardcoded math/time/weather/crypto patterns.
  2. The query matches media keyword `"play some music"`, causing `IntentRouter` to classify the *entire* request as `Intent.MEDIA_REQUEST` (entity: `"music"`).
  3. `Orchestrator` plays music via `MediaAgent`.
  4. **The restaurant search is completely dropped.**
  5. **The memory retention is completely dropped.**
- **Verdict:** **FAILURE.** Current architecture cannot decompose mixed-agent or sequential multi-step requests.

### Request F: "Every morning, remind me to check my email."
- **Current Behavior:** Falls through to `GENERAL_LOCAL_QUERY`. The LLM provides a conversational reply, but no reminder or task is scheduled.
- **Architectural Boundary:**
  - *"Every morning"* is a **Scheduling / Cron / Timer** concern.
  - *"Remind me to check my email"* is the **Task payload**.
  - A Task Planner defines *how* to execute a multi-step workflow; a Scheduler defines *when* to trigger it.

---

## 4. Existing Multi-Step Capability Audit

ARIS currently contains an early prototype of compound query handling:
- **`IntentRouter._detect_compound_query()`**: Checks for conjunctions (`"and"`, `"with"`, `"also"`) combined with specific regex markers:
  - Local arithmetic (`"2 + 2"`)
  - System time (`"what time is it"`)
  - Weather lookup (`"weather in Bangalore"`)
  - Political leaders (`"chief minister of Karnataka"`)
  - Cryptocurrency / Financial rates (`"bitcoin price"`)
- **`Orchestrator.handle_request()` (lines 470–504)**:
  - Gathers string results sequentially: `execute_action(act)`.
  - Stitches results into `Live Context:\n{context_str}\n\nUser Question: {text}`.
  - Passes aggregated text to LLM to formulate a unified voice answer.

### Deficiencies of Current Implementation:
1. **Zero Chaining / Dependencies:** Step 2 cannot use the result of Step 1 (e.g. searching for a restaurant, then saving that specific name to memory).
2. **Hardcoded Pattern Narrowness:** Only recognizes 4 hardcoded information-gathering intents. Actions involving Media, Vision, or Memory cannot be chained.
3. **No State Model:** No representation of task progress, step status, or failure modes.
4. **No Error Recovery:** If one action fails, the pipeline has no fallback or retry logic.
5. **No General Decomposition:** Cannot leverage the local LLM to decompose arbitrary multi-step user queries.

---

## 5. Task Planner Responsibility Boundary

To maintain architectural purity and prevent feature bloat, responsibilities are classified:

| Responsibility | Classification | Rationale |
| :--- | :---: | :--- |
| **Request Decomposition** | **YES** | Core planner job: breaking compound requests into discrete atomic steps. |
| **Step Ordering & DAG** | **YES** | Determining execution sequence and prerequisite dependencies. |
| **Action / Tool Mapping** | **YES** | Mapping step actions to registered ARIS capability handlers. |
| **Task State Tracking** | **YES** | Tracking step states (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`). |
| **Inter-Step Context Flow** | **YES** | Passing output of Step $N$ into parameters of Step $N+1$. |
| **Cooperative Cancellation** | **YES** | Halting execution gracefully if interrupted by user voice/PTT. |
| **Result Aggregation** | **YES** | Compiling intermediate results into a structured task summary. |
| **Tool Execution Implementation** | **NO** | Handlers reside in existing agents (`InternetAgent`, `MediaAgent`, etc.). |
| **Conversational Dialogue** | **NO** | Clarifications and voice interaction remain strictly with `Orchestrator`. |
| **Final Speech Generation** | **NO** | `Orchestrator` formats final speech and invokes Piper TTS. |
| **Memory Persistence Model** | **NO** | Long-term storage remains exclusively with `MemoryManager`. |
| **Scheduled / Cron Execution** | **FUTURE** | Defer to dedicated Scheduler subsystem. |
| **Autonomous Web Browsing** | **FUTURE / OUT** | Out of scope for ARIS edge architecture. |

---

## 6. Orchestrator vs. Task Planner Boundary

```text
User Request
     ↓
Orchestrator.handle_request()
     ↓
IntentRouter.classify()
  ├── Simple Intent (MEDIA, VISION, MEMORY, SEARCH, LOCAL)
  │        ↓
  │   Direct Specialized Agent Dispatch (Bypasses Task Planner)
  │
  └── Intent.COMPLEX_MULTI_STEP_TASK
           ↓
      TaskPlanner.plan_and_execute()
        ├── 1. Decompose query -> TaskPlan (ordered TaskSteps)
        ├── 2. Resolve dependencies & map tools
        ├── 3. Execute steps sequentially through registered agent adapters
        └── 4. Aggregate results -> TaskExecutionResult
           ↓
      Orchestrator.synthesize_and_respond()
        ├── LLM synthesis (if needed)
        ├── Piper TTS speech purity
        └── MemoryManager.record_turn()
```

### Key Principles:
- **Orchestrator remains the Master:** The Task Planner is a specialized subsystem invoked by the Orchestrator when `Intent.COMPLEX_MULTI_STEP_TASK` is detected. It does not replace or compete with the Orchestrator.
- **Fast Path Preservation:** Single-intent queries (weather, time, single songs, camera capture, explicit memories) continue on their direct zero-overhead fast paths without touching the Task Planner.

---

## 7. Task & Step Conceptual Model

The model must be lightweight, relying entirely on standard-library Python dataclasses:

### A. State Enumeration (`TaskState`)
```python
class TaskState(str, Enum):
    PENDING = "pending"      # Created, waiting execution
    RUNNING = "running"      # Currently executing
    COMPLETED = "completed"  # Succeeded
    FAILED = "failed"        # Errored, execution halted or handled
    CANCELLED = "cancelled"  # Interrupted by user
```

### B. Atomic Step (`TaskStep`)
```python
@dataclass
class TaskStep:
    step_id: int                            # 1-indexed sequential ID
    action: str                             # Target tool action (e.g. 'search_web', 'remember')
    description: str                        # Human-readable label
    params: Dict[str, Any]                  # Input arguments or template bindings ($step1.result)
    depends_on: List[int] = field(...)      # Prerequisite step IDs
    state: TaskState = TaskState.PENDING
    result: Optional[Any] = None
    error: Optional[str] = None
    required: bool = True                   # If True, failure aborts the plan
```

### C. Task Plan (`TaskPlan`)
```python
@dataclass
class TaskPlan:
    task_id: str                            # Unique identifier
    user_query: str                         # Original utterance
    steps: List[TaskStep]
    state: TaskState = TaskState.PENDING
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    context: Dict[str, Any] = field(...)    # Blackboard for step outputs
    final_summary: Optional[str] = None
```

---

## 8. Tool Abstraction Analysis

### Existing Tool Inventory:
- `WebSearchTool` (`tools/web_search.py`): Returns `{"status": str, "summary": str, "results": list}`.
- `SystemCamera` / `MockCamera` (`tools/camera.py`): Returns frame or saves JPEG.
- `SystemMediaPlayer` / `MockMediaPlayer` (`tools/media_player.py`): State machine, play/pause/resume/stop.
- `YouTubeMediaSearch` / `MockMediaSearch` (`tools/media_search.py`): Returns `List[MediaResult]`.
- `YouTubeMediaResolver` / `MockMediaResolver` (`tools/media_resolver.py`): Returns HTTPS audio stream URL.

### Tool Interface Recommendation:
- **Avoid Heavy Frameworks:** Do NOT introduce complex LangChain-style `BaseTool` classes with full JSON-schema metaclasses.
- **Lightweight Registry Adapter:** Use a clean dictionary registry in `TaskPlanner`:
  ```python
  self._handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
  ```
- Handlers are registered via dependency injection during Orchestrator initialization:
  - `"search_web"` -> `lambda params: self.internet_agent.search(params["query"])`
  - `"play_media"` -> `lambda params: self.media_agent.play_query(params["query"])`
  - `"capture_vision"` -> `lambda params: self.vision_agent.capture_and_analyze(params["prompt"])`
  - `"remember"` -> `lambda params: self.memory_manager.upsert_memory(...)`
  - `"recall_memory"` -> `lambda params: self.memory_manager.get_memory_by_key(...)`
  - `"get_time"` -> `lambda params: datetime.datetime.now().strftime("%I:%M %p")`

---

## 9. LLM Role in Planning

To prevent hallucinations, unbounded execution, and latency spikes on Raspberry Pi 5:

### Two-Tier Hybrid Planning:
1. **Tier 1 — Deterministic Pattern Decomposer (Primary):**
   - Covers high-frequency compound idioms:
     - Sequential: *"First [action A], then [action B]"*
     - Conjunction: *"[action A] and [action B]"*
     - Information + Memory: *"Find [X] and remember it"*
     - Information + Media: *"What is [X] and play [Y]"*
   - Execution time: **<0.1 ms**, 0 tokens, 100% deterministic.
2. **Tier 2 — Local LLM Fallback (Secondary):**
   - Invoked only when deterministic decomposer does not match.
   - Uses `LLMManager` with a compact, structured JSON prompt.
   - **Mandatory Schema & Action Whitelist:** The JSON plan from the LLM must be strictly validated. Actions not present in the registered whitelist are rejected immediately.
   - **Step Count Bounds:** Hard ceiling: `MAX_STEPS = 4`.

---

## 10. Memory Integration

Phase 9 Memory System is **complete and frozen**. Task Planning will consume Memory strictly via existing public contracts:
1. **Reading Profile & Preferences:** Planner can query `MemoryManager` to personalize tasks (e.g. resolving *"play my favorite music"* by checking `preference/favorite_music`).
2. **Executing Memory Steps:** If a plan step requires saving information, it invokes `MemoryManager.upsert_memory()`. Centralized `MemoryPrivacyGuard` automatically blocks credentials or sensitive data without modifying Memory code.
3. **Turn Recording:** Orchestrator records the entire completed multi-step transaction as a single `ConversationTurn`.
4. **No Task Database in Memory:** Task state is transient in RAM during execution. Memory is not polluted with temporary task progress.

---

## 11. Media, Vision, and Internet Integration

All frozen agent boundaries are strictly maintained:
- **Media Agent:** `MediaAgent.play_query()` is typically a terminal step in a plan (e.g. *"Tell me the news, then play jazz"* executes search first, speaks news, then starts playback).
- **Vision Agent:** `VisionAgent.capture_and_analyze()` can serve as an initial step whose textual description feeds into subsequent web search or memory storage.
- **Internet Agent:** Feeds real-time information to subsequent reasoning or memory steps.

---

## 12. Error & Retry Strategy

1. **Step Failure Handling:**
   - If a step marked `required=True` fails, execution halts, subsequent dependent steps are cancelled, and the task transitions to `FAILED`.
   - If `required=False`, the planner logs the failure and proceeds with independent steps.
2. **Retry Policy:**
   - Transient network errors (search timeout): Maximum 1 automatic retry.
   - Deterministic errors (malformed query, empty key): Zero retries.
3. **User Voice Interruption:**
   - Execution checks `is_interrupted_func()` before each step.
   - If interrupted, task immediately transitions to `CANCELLED` and resources release.

---

## 13. Task State & Persistence Recommendation

- **Initial Implementation: In-Memory Only.**
- **Rationale:**
  - Conversational multi-step tasks in ARIS complete in 1–5 seconds.
  - Persisting sub-second step transitions to SQLite on an SD card increases write wear and introduces disk I/O overhead with zero recovery benefit.
  - If the application crashes during a 3-second task, it is preferable to return to IDLE rather than resurrecting stale voice tasks.
  - Persistent state should be reserved for future long-duration background jobs (Phase 11 / Scheduler).

---

## 14. Scheduling & Reminders Boundary

- **Task Planning:** Answers *"HOW to execute a compound sequence of actions right now."*
- **Task Scheduling:** Answers *"WHEN to trigger an action in the future."*
- Future queries like *"Remind me at 9 AM"* or *"Check news every morning"* require:
  - An event/timer scheduler (future subphase/milestone).
  - A stored schedule entry.
- The Task Planner should be designed so that when the future scheduler fires, it can hand the stored task description directly to `TaskPlanner.plan_and_execute()`.

---

## 15. Raspberry Pi 5 Hardware Considerations

- **Sequential Step Execution:** Steps must execute sequentially on edge hardware to avoid CPU contention between Ollama inference, Moondream vision, and LibVLC audio decoding.
- **Memory Footprint:** Python dataclasses add negligible overhead (<50KB for typical plans).
- **Offline-First Resilience:** If internet connectivity drops mid-plan, the planner gracefully fails online steps while completing offline local steps (e.g. time, local memories).

---

## 16. Security & Safety Safeguards

1. **Strict Action Whitelist:** Only pre-registered actions (`"search_web"`, `"play_media"`, `"capture_vision"`, `"remember"`, `"recall_memory"`, `"get_time"`) can be executed. Arbitrary shell commands or arbitrary Python execution are blocked.
2. **Max Step Ceiling:** Plans are bounded to at most 4 steps to prevent runaway loops.
3. **Execution Timeout:** Hard timeout of 15 seconds per task plan.
4. **Privacy Firewall:** Memory mutations pass through `MemoryPrivacyGuard`.

---

## 17. Testing Strategy for Phase 10

The following test suites will validate Phase 10 implementation:
1. `scratch/test_task_model.py`: Dataclass creation, serialization, state transitions, dependency ordering.
2. `scratch/test_task_planner_deterministic.py`: Pattern-based decomposition of compound queries.
3. `scratch/test_task_planner_llm.py`: Schema validation, action whitelist enforcement, fallback parsing.
4. `scratch/test_task_executor.py`: Sequential step execution, context variable substitution, error handling, cancellation.
5. `scratch/test_orchestrator_task_integration.py`: End-to-end multi-step voice request flows, TTS purity, turn recording.
6. `scratch/test_task_stress.py`: Concurrency and resource stability.

---

## 18. Recommended Phase 10 Subphases

- **Phase 10.1: Task Planning Architecture Audit** *(CURRENT — COMPLETE)*
- **Phase 10.2: Task & Step Data Models, State Machine & Mock Handlers**
- **Phase 10.3: Deterministic Compound Decomposer & Tool Whitelist Registry**
- **Phase 10.4: LLM-Assisted Planning & Strict Schema Validation**
- **Phase 10.5: Task Execution Engine & Dependency Pipeline**
- **Phase 10.6: Orchestrator Integration & Multi-Agent Dispatch (Web, Memory, Media, Vision)**
- **Phase 10.7: Error Recovery, Timeouts & Cooperative Interruption**
- **Phase 10.8: Performance, Concurrency & Edge Profiling**
- **Phase 10.9: Final Task Planning Sign-Off & Freeze**

---

## 19. Deferred Features

1. **Persistent Task Scheduling / Cron Reminders:** Deferred to Phase 10.X / Phase 11.
2. **Dynamic Tool Creation / Custom Plugin Scripting:** Deferred.
3. **Multi-Agent Voting / Consensus Planning:** Unnecessary for edge assistant.

---

## 20. Risks & Open Questions

- **Local LLM JSON Consistency:** Small quantized models (`gemma3:1b`) occasionally output markdown fences around JSON. The planner must employ robust JSON extraction (leveraging `extract_json_payload`).
- **Voice UX During Multi-Step Execution:** For a 3-step task taking 4 seconds, ARIS should emit appropriate audio cues (e.g. thinking sound or periodic progress feedback) so the user knows execution is active.

---

## 21. Final Architecture Recommendation

Proceed with Phase 10 implementation following the decoupled, deterministic-first architecture designed in this audit. 

**Zero production code changes have been made in Phase 10.1.** Phase 10.1 is complete.
