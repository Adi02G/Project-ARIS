# ARIS Phase 10.6 — Orchestrator Integration & Multi-Agent Dispatch Audit

**Date:** 2026-10-11  
**Mode:** STRICTLY READ-ONLY AUDIT & CLOSURE DOCUMENTATION  
**Status:** AUDIT COMPLETE — PHASE 10 CLOSED AT PHASE 10.5 (NOT IMPLEMENTED)  
**Repository Baseline:** `6975e414491e593c606cef1b18c28fac0127f555`  
**Working Tree Status:** Clean  

---

## 1. Repository Gate Results

Commands executed on the live repository:

```powershell
git rev-parse HEAD
git status --short
```

**Verbatim Output:**

```
6975e414491e593c606cef1b18c28fac0127f555
```
*(Working tree status is completely empty)*

### Gate Verification Checklist
- **HEAD commit:** `6975e414491e593c606cef1b18c28fac0127f555`
- **Prefix match:** Begins with `6975e41` (exact match with approved Phase 8 Media Switch commit `6975e41`).
- **Working tree:** Clean (`git status --short` returned 0 lines).
- **Untracked / unexpected files:** Zero.

---

## 2. Verified Interface Inventory

The following public methods, signatures, input/output types, and behaviors were verified directly from source code:

| Subsystem / Class | File & Line | Method Signature | Input Type | Return Type | Actual Behavior / Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`MediaAgent`** | `agents/media_agent.py:87` | `play_query(self, query: str)` | `str` | `MediaAgentResponse` | Validates query, **always calls `self.media_search.search(clean_query)`**, selects first playable result, calls `self.media_resolver.resolve()`, initiates playback via `self.media_player.play()`, updates `self._current_track`, returns natural language message. |
| **`MediaAgent`** | `agents/media_agent.py:232` | `play(self, source: str)` | `str` | `bool` | **Strictly rejects canonical web URLs** (`youtube.com/watch`, etc.) via `_is_unresolved_web_url()`. Rejects insecure HTTP. Does **not** resolve. Calls `self.media_player.play()`. **Sets `self._current_track = None`**. Returns bare `bool`. |
| **`MediaAgent`** | `agents/media_agent.py:401` | `get_current_track(self)` | None | `Optional[MediaResult]` | Returns `self._current_track` if in `PLAYING` or `PAUSED` state; otherwise returns `None`. |
| **`MediaSearchInterface`** | `tools/media_search.py:56` | `search(self, query: str, limit: int = 5)` | `query: str`, `limit: int` | `List[MediaResult]` | Abstract search contract returning structured `MediaResult` list with `title`, `artist_or_channel`, `source_url`, `source_type`. |
| **`YouTubeMediaSearch`** | `tools/media_search.py:202` | `search(self, query: str, limit: int = 1)` | `query: str`, `limit: int` | `List[MediaResult]` | Uses `yt-dlp` flat extractor. Returns canonical webpage URL in `MediaResult.source_url` (e.g. `https://www.youtube.com/watch?v=...`). Does **not** extract audio streams. |
| **`MediaResolverInterface`** | `tools/media_resolver.py:66` | `resolve(self, media_result: MediaResult)` | `MediaResult` | `Optional[MediaResult]` | Resolves a canonical webpage URL into a temporary direct HTTPS audio stream URL suitable for `MediaPlayerInterface`. Original object is not mutated. |
| **`MediaPlayerInterface`** | `tools/media_player.py:35` | `play(self, source: str)` | `str` | `bool` | Backend-agnostic playback interface. Consumes resolved HTTPS stream URL or local audio file path. |
| **`CompoundDecomposer`** | `task/compound_decomposer.py:215` | `decompose(self, text: str, check_enabled: bool = False)` | `text: str`, `bool` | `Optional[TaskPlan]` | Deterministic 2-step decomposer. Strictly recognizes only `("web_search", "play_media")` and `("vision", "web_search")`. Step 2 parameters hardcode referential literals `"search result"` or `"identified object"`. |
| **`PlanExecutor`** | `task/plan_executor.py:87` | `execute(self, plan: TaskPlan)` | `TaskPlan` | `ExecutionResult` | Validates DAG, executes steps sequentially in topological order, deep-copies handler results into inter-step context blackboard `context[step_id]["result"]`. |
| **`InternetAgent`** | `agents/internet_agent.py:31` | `search(self, query: str)` | `str` | `dict` | Returns `{"status": str, "query": str, "title": str, "snippet": str, "results": list, "summary": str}` via Tavily/Brave/DDGS. Unstructured web page articles only. |

---

## 3. Critical Interface Question: Can Phase 8 Play an Already-Selected Track?

### 1. Does Phase 8 expose a public method that plays an already-selected track without performing another search?
**NO.**  
Inspecting all methods of `MediaAgent` (`agents/media_agent.py:87-408`) reveals that `MediaAgent` has **no method** such as `play_track(media_result: MediaResult)`. The only coordination playback method is `play_query(query: str)`, which unconditionally invokes `self.media_search.search(clean_query)` on line 116.

### 2. Does any existing public method accept a track object, track ID, source URL, resolved-media reference, or equivalent?
**PARTIALLY, BUT UNUSABLE FOR PLAYBACK.**  
- `MediaAgent.play(source: str)` (`agents/media_agent.py:232`) accepts a raw string `source`. However:
  - It explicitly **rejects** YouTube watch URLs (`youtube.com/watch`) via `_is_unresolved_web_url(clean_source)` on lines 245–247.
  - It does **not** invoke `MediaResolverInterface`.
  - It sets `self._current_track = None` on line 258, wiping out active track metadata.
  - It returns a bare `bool`, producing zero natural-language status message for TTS speech synthesis.
- No public method on `MediaAgent` accepts a `MediaResult` object.

### 3. Can a Task Planner `media_search` step pass its selected result directly to Phase 8 playback without searching again?
**NO.**  
Because `MediaAgent.play_query(query: str)` is the only public playback entry point that performs stream resolution, updates `self._current_track`, and returns a user-facing speech message, any string passed to `play_query` triggers a **second search**.

### 4. If no such method exists, can the gap be addressed using only new files and existing public interfaces, without modifying frozen files?
**NO.**  
A new adapter file outside frozen boundaries cannot resolve this cleanly:
- If the adapter calls `MediaAgent.play_query(title)`, it executes a second search.
- If the adapter bypasses `MediaAgent` and directly orchestrates `media_resolver.resolve(item)` and `media_player.play(stream)`, it breaks Phase 8 encapsulation: `MediaAgent._current_track` remains `None`, `MediaAgent.is_playing()` / `get_current_track()` are out of sync, and no `MediaAgentResponse` is generated.
- `MediaAgent` is frozen. Adding a `play_track(self, track: MediaResult) -> MediaAgentResponse` method to `MediaAgent` is a **frozen-file scope conflict**.

### 5. Would any proposed adapter perform a second search or allow the second search to select a different track from the one chosen by the plan?
**YES.**  
Passing a title string back into `MediaAgent.play_query(query)` forces `yt-dlp` / YouTube search to run a second time. On dynamic live search backends, a second search for a generic title frequently selects a different video ID, a cover version, a live performance, or an ad-track instead of the item chosen in the plan.

### 6. Does the existing media-search result contain enough verified information to identify and play the exact selected item?
**YES, IN THE DATA MODEL; NO, IN THE PLAYBACK INTERFACE.**  
`MediaResult` (`tools/media_search.py:15-34`) contains `title`, `artist_or_channel`, and canonical `source_url` (`https://www.youtube.com/watch?v=...`). This uniquely identifies the video. However, `MediaAgent` lacks any interface to accept this `MediaResult` and play it.

### 7. Are there existing public interfaces for playback by URL or resolved source, and are they actually usable without repeating search or resolution?
**NOT USABLE THROUGH THE COORDINATION LAYER.**  
While `MediaPlayerInterface.play(source: str)` exists at the lowest tool layer (`tools/media_player.py:35`), it requires an already-resolved raw stream URL. Canonical YouTube URLs passed to it fail or are blocked. Driving `MediaPlayerInterface` directly from a task adapter bypasses `MediaAgent`, corrupts playback state tracking, and fails to emit user-facing voice confirmations.

> **Primary Architecture Gate Finding:**  
> The only usable playback interface in the Phase 8 coordination layer (`MediaAgent.play_query`) accepts a text query and performs its own search internally. A separate search-then-play pipeline **cannot reliably preserve the selected result through that interface without performing a second search or breaking state tracking**.

---

## 4. Concrete Workflow Analysis & Value Assessment

### Evaluation of Compound Workflow 1: "Search for jazz and then play it"
1. **Exact Step Types:**
   - Step 1: `web_search` (`parameters={"query": "jazz"}`)
   - Step 2: `play_media` (`parameters={"query": "search result", "selection": "first"}`)
2. **Step 1 Execution:**
   - Calls `InternetAgent.search("jazz")` (`agents/internet_agent.py:31`).
   - Input: `query: str`
   - Output: `dict` containing Wikipedia/article text (e.g. `title="Jazz"`, `snippet="Jazz is a music genre..."`).
3. **Step 2 Execution:**
   - Target method: `MediaAgent.play_query(query: str)` (`agents/media_agent.py:87`).
   - Input: Requires a playable track/artist query string.
4. **Inter-Step Data Flow:**
   - How does Step 2 consume Step 1's result? There is **no deterministic mapping** from general web search text to a media entity.
   - If Step 2 extracts `"Jazz"` from the search title and passes it to `play_query("Jazz")`:
     `MediaAgent.play_query("Jazz")` executes YouTube search for "Jazz" and plays the first video.
5. **Value Assessment vs. Existing Phase 8 Single-Intent Path:**
   - In existing Phase 8, when a user says `"Play jazz"`:
     `IntentRouter` classifies `Intent.MEDIA_REQUEST` $\rightarrow$ `Orchestrator._handle_media_request()` passes `"jazz"` to `MediaAgent.play_query("jazz")`.
   - **Phase 10 contributes ZERO new capability here.**
   - Running `web_search` before `play_media` adds 2–4 seconds of network latency and Tavily API overhead, only to feed the exact same keyword `"jazz"` into `MediaAgent.play_query()`.
   - The web search output is completely ignored by playback.
   - Status: **UNSUPPORTED / REDUNDANT**.

### Evaluation of Compound Workflow 2: "Look at this and then search for it"
1. **Exact Step Types:**
   - Step 1: `vision` (`parameters={"prompt": "look at this"}`)
   - Step 2: `web_search` (`parameters={"query": "identified object", "selection": "first"}`)
2. **Step 1 Execution:**
   - Calls `VisionAgent.capture_and_analyze("look at this")` (`agents/vision_agent.py:48`).
   - Output: `str` — A descriptive narrative sentence (e.g., `"I see a ceramic mug on a table."`).
3. **Step 2 Execution:**
   - Target method: `InternetAgent.search(query: str)` (`agents/internet_agent.py:31`).
   - Input: `parameters={"query": "identified object"}`.
4. **Inter-Step Data Flow:**
   - Step 2 hardcodes the literal placeholder string `"identified object"` (`task/compound_decomposer.py:423`).
   - There is no object detection or entity extraction method in ARIS to extract `"ceramic mug"` from narrative text.
   - Calling `InternetAgent.search("identified object")` literally searches the web for the phrase "identified object", which is nonsensical.
5. **Value Assessment:**
   - Step 2 cannot execute without an unapproved LLM/NER entity extraction bridge.
   - Status: **UNSUPPORTED**.

### Summary of Workflow Executability
- `SUPPORTED_COMPOUND_PATTERNS` in `task/compound_decomposer.py:47-50` defines only those two shapes.
- Neither shape can execute end-to-end to deliver genuine user value under existing interfaces.
- **Zero useful compound workflows are currently executable within the approved scope.**

---

## 5. Media-Search Data Contract Assessment

To establish a reliable search-then-play pipeline, the data concepts must not be conflated:

1. **General Web-Search Result (Existing):**
   - Source: `InternetAgent.search()` / `WebSearchTool.search()`.
   - Output type: `dict` with `{"title": str, "snippet": str, "summary": str, "results": list}`.
   - Role: Informational web browsing. **Cannot be passed directly to media playback.**
2. **Structured Media-Search Result (Existing Data Model, but lacking planner step):**
   - Source: `tools/media_search.py:15-34` (`MediaResult`).
   - Fields: `title: str`, `artist_or_channel: str`, `source_url: str` (YouTube watch URL), `source_type: str`, `duration: Optional[float]`.
   - Role: Identifies a candidate audio track on YouTube or mock catalog.
3. **Resolved, Playable Media Reference (Existing in Phase 8 tools):**
   - Source: `tools/media_resolver.py:66` (`YouTubeMediaResolver.resolve()`).
   - Fields: `MediaResult` where `source_url` is a direct, playable HTTPS stream URL.

### Proposed Architecture for a Reliable Contract (PROPOSED ONLY)
If separate architectural approval is granted in a future phase:
- **Step 1 (Proposed):** `media_search` step in TaskPlan (calling `tools/media_search.py`).
  - Output: `List[MediaResult]`.
- **Step 2 (Proposed):** `play_media` step in TaskPlan.
  - Requires adding a new public method to `agents/media_agent.py`:
    ```python
    def play_track(self, track: MediaResult) -> MediaAgentResponse:
        """Play an already-selected MediaResult without performing a second search."""
    ```
  - This method resolves the stream via `self.media_resolver.resolve(track)`, passes the direct stream to `self.media_player.play()`, updates `self._current_track = track`, and returns `MediaAgentResponse(success=True, message=f"Now playing {track.title}...")`.
- **Scope Conflict Warning:** Adding `media_search` to `task/` and adding `play_track()` to `agents/media_agent.py` **requires modifying frozen files**.

---

## 6. Proposed File-Scope Assessment and Frozen-File Conflicts

| File Path | Status | Scope | Purpose | Evidence | Alternative | Scope Conflict? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `core/orchestrator.py` | Existing | Permitted | Inject planner, plan executor, planner_enabled flag; pre-validate and execute plans in `handle_request()`. | `core/orchestrator.py:110-135, 460-476` | None (Orchestrator coordinates subsystems). | NO (Permitted in scope) |
| `agent.py` | Existing | Permitted | Read `planner_enabled` config flag, wire decomposer and executor into Orchestrator. | `agent.py:185-226` | None (Bootstrapping layer). | NO (Permitted in scope) |
| `task/real_handlers.py` | New | Permitted | Provide explicit, allowlisted handler adapters mapping step types to agent methods. | New adapter file | Inlining into orchestrator (worse separation). | NO (Permitted new file) |
| `agents/media_agent.py` | Existing | **FROZEN** | Add `play_track(track: MediaResult)` to play an already-selected item without re-searching. | `agents/media_agent.py:87-230` | Call `play_query()` (causes duplicate search and identity loss). | **YES (SCOPE CONFLICT)** |
| `task/compound_decomposer.py` | Existing | **FROZEN** | Add `media_search` step type to decouple media search from web search. | `task/compound_decomposer.py:47-50` | Keep `web_search -> play_media` (causes data-contract failure). | **YES (SCOPE CONFLICT)** |
| `task/task_models.py` | Existing | **FROZEN** | Add support for passing object references across steps. | `task/task_models.py:38-70` | None. | **YES (SCOPE CONFLICT)** |

---

## 7. Safety Analysis

An eventual implementation proposal must maintain the following architectural guarantees:

1. **Whole-Plan Validation:** A pure validator function `_validate_plan(plan)` inspects all steps before calling `PlanExecutor.execute()`. If any step has an unknown step type, missing parameters, unresolvable dependencies, or unbridged inter-step data contracts, the plan is rejected upfront. **Zero handlers run.** Execution falls through to `IntentRouter.classify(text)`.
2. **Strict Execution Boundary (No Fallback After Execution Starts):** Once Step 1 handler executes, execution enters the fail-fast boundary. If Step 2 fails, execution records the failure, speaks an error message, and returns. **Control never returns to `IntentRouter`**, preventing duplicate searches or repeated commands.
3. **Duplicate Prevention:**
   - **Duplicate search prevented:** Because execution terminates on plan failure without falling back to IntentRouter, Step 1 is never re-run.
   - **Duplicate playback prevented:** A single playback invocation occurs only upon reaching Step 2.
4. **Planner Enablement:** `planner_enabled` defaults to `False` in `agent.py` and is injected into `Orchestrator.__init__`. The Orchestrator does not read `config.json` directly.
5. **Media Disabled:** When `media_enabled: false`, `self.media_agent` is `None`. Pre-execution validation verifies `self.media_agent is not None` for any plan containing `play_media`. If `media_agent` is `None`, the plan is rejected during pre-validation with zero handlers run.
6. **Conversation Recording & Fact Extraction:** `turn_recorded` boolean latch guarantees `_record_completed_turn()` runs exactly once. `_record_completed_turn(..., is_plan_failure=True)` suppresses `FactExtractor.process_turn_async()` on failed plans.
7. **Single-Intent Routing Preserved:** Single-intent commands (e.g. `"Play Starboy"`, `"What time is it"`) return `None` from `CompoundDecomposer.decompose()` and proceed immediately to `IntentRouter.classify()` without delay.

---

## 8. Read-Only Test and Acceptance Plan

| Test # | Test Name | Target Behavior | Failure Condition Detected |
| :---: | :--- | :--- | :--- |
| **T1** | Single-intent media passthrough | `"Play Shape of You"` bypasses planner directly to Phase 8 media path. | Planner erroneously intercepts single-intent playback. |
| **T2** | Compound workflow execution | Supported compound plan executes Step 1 then Step 2 in topological sequence. | Step sequence inverted or broken execution. |
| **T3** | Track identity preservation | Selected track from Step 1 is played in Step 2 without re-search. | Step 2 initiates a second search or plays a different track. |
| **T4** | Duplicate search prevention | Failure in Step 2 does not cause Step 1 search to re-execute via router fallback. | Second search executed after handler start. |
| **T5** | Duplicate playback prevention | Step 2 failure does not trigger alternate playback route. | Multiple tracks or streams started. |
| **T6** | Whole-plan validation gate | Unsupported step type rejects entire plan; zero handlers run. | Step 1 handler executed on an invalid plan. |
| **T7** | Post-execution boundary | Failed Step 2 halts plan and speaks error; never falls back to IntentRouter. | Request falls back to IntentRouter after Step 1 ran. |
| **T8** | Media-disabled safety | With `media_agent=None`, media plan rejected in pre-validation (0 handlers run). | `AttributeError: 'NoneType' object has no attribute 'play'` or handler leak. |
| **T9** | Planner-disabled safety | With `planner_enabled=False`, decomposer is never called. | Decomposer runs when flag is False. |
| **T10**| Exactly-once turn recording | Plan execution records exactly one turn in `MemoryManager`. | Turn recorded 0 times or >1 times. |
| **T11**| Fact extraction suppression | Failed plan does not trigger `FactExtractor.process_turn_async()`. | Fact extractor dispatched for failed plan. |
| **T12**| Full regression suite | All 209 baseline repository tests pass with zero regressions. | Any existing test breaks. |

---

## 9. Unresolved Questions and Risks

1. **Data Loss in Search $\rightarrow$ Play:** Passing a search result to `MediaAgent.play_query()` causes a second search on YouTube that cannot guarantee selecting the same item chosen in Step 1.
2. **Missing Playback Interface:** `MediaAgent` lacks a public `play_track(track: MediaResult)` method. Playing an already-selected track requires either modifying `agents/media_agent.py` (frozen file scope conflict) or bypassing `MediaAgent` (breaking Phase 8 state coordination).
3. **No Viable Compound Workflows in Scope:** Both supported patterns in `CompoundDecomposer` are currently unexecutable to deliver real user value (`Search -> Play` is redundant with single-intent playback, while `Vision -> Search` uses a placeholder query).
4. **No-Op Boilerplate Risk:** Implementing Orchestrator integration without resolving the underlying data contract results in boilerplate code that rejects 100% of candidate plans, providing no functional value.

---

## 10. Final Audit Verdict

### **C. BLOCKED BY EXISTING INTERFACES**

**Supporting Rationale:**
1. **Interface Blockage:** Phase 8's `MediaAgent` provides no public method to play an already-selected `MediaResult` without performing a second search. `MediaAgent.play_query()` unconditionally performs another search, while `MediaAgent.play()` strictly rejects canonical YouTube URLs and wipes track metadata.
2. **Frozen Subsystem Boundary:** Resolving this data-contract gap requires modifying frozen files (`agents/media_agent.py` to add `play_track()`, and `task/compound_decomposer.py` to emit structured media steps), which represents a formal scope conflict.
3. **Zero Executable User Value:** Under current approved interfaces and scope boundaries, no compound workflow can safely execute end-to-end to deliver genuine user value beyond existing single-intent routing. Implementing Phase 10.6 prior to resolving the Phase 8 playback interface would create an empty no-op integration.

---

## 11. Phase 10 Closure Note

Following the comprehensive audit findings above, **Phase 10 is officially closed at Phase 10.5 without implementing Phase 10.6**.

### Documented Closure Facts
1. **`MediaAgent.play_query(query)` Second-Search Hazard:** `MediaAgent.play_query(query)` unconditionally performs its own internal media search. Passing it a planner-selected result causes a second search on YouTube/yt-dlp, risking selection of a different video or track identity loss.
2. **Search $\rightarrow$ Play Interface Gap:** Search $\rightarrow$ Play has no verified end-to-end data contract through existing public interfaces (generic web search text is not structured media metadata).
3. **Vision $\rightarrow$ Search Placeholder Query:** Vision $\rightarrow$ Search uses the hardcoded literal placeholder query `"identified object"` without a verified query-transformation or entity-extraction capability.
4. **Zero Supported Executable Compound Workflows:** No compound workflow has been verified as safely executable end-to-end within the approved file scope to provide real user value beyond existing single-intent routes.
5. **Future Design Option Documented:** `play_track(track: MediaResult)` on `MediaAgent` is documented as a future architectural design option only. It should be reconsidered only when a concrete, useful multi-step user request justifies the required interface modifications.
6. **Frozen Subsystems Preserved:** Any changes to frozen files (`agents/`, `tools/`, `memory/`, `task/`, `core/intent_router.py`, `config.json`) require separate explicit architectural approval.
7. **No Phase 10.6 Code or Test Mutations:** No implementation, test runs, commits, or pushes were performed as part of the Phase 10.6 audit. Phases 10.1–10.5 remain the committed, verified, unwired foundation (209/209 tests PASS). Orchestrator remains 100% frozen.
