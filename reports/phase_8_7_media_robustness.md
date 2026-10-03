# Phase 8.7 — Media Robustness & Concurrency

## Objective

Harden the ARIS Media Agent subsystem against invalid media requests, missing catalog results, unhandled search and playback exceptions, repeated and out-of-order control commands, rapid state transitions, concurrent multi-threaded requests, and resource cleanup leaks. Ensure that failures in media resolution or playback fail gracefully without crashing the main ARIS process, corrupting player state, or destabilizing the frozen Audio, Vision, or LLM subsystems.

---

## Architecture Reviewed

The media pipeline and its boundaries were inspected across the following components:

- **Validation Boundaries**:
  - `MediaAgent.play_query()` enforces query type (`isinstance(query, str)`), non-empty/non-whitespace validation, and bounds query length to <= 500 characters.
  - `MockMediaSearch` enforces query strings <= 500 characters and clamps limits >= 1.
  - `MockMediaPlayer` and `SystemMediaPlayer` enforce non-empty source strings and local file existence checks prior to native engine calls.
- **Error Handling & State Machine**:
  - `MockMediaPlayer` and `SystemMediaPlayer` maintain isolated state (`IDLE`, `PLAYING`, `PAUSED`, `STOPPED`, `ERROR`) protected by internal thread locks (`threading.Lock()`).
  - `MediaAgent` synchronizes active track assignment and playback commands using an internal re-entrant lock (`threading.RLock()`), ensuring track metadata never falls out of sync with backend playback state.
  - `SystemMediaPlayer` synchronizes with LibVLC's engine state while maintaining explicit overrides for `ERROR` and `IDLE`.
- **Resource Lifecycle**:
  - `SystemMediaPlayer.release()` stops the player, releases native LibVLC player and instance handles, and resets internal state to `STOPPED` and source to `None`.
  - Added a destructor (`__del__`) ensuring unmanaged garbage collection of player instances triggers clean release.
  - Post-release calls to `play`, `pause`, `resume`, `stop`, and `is_playing` fail gracefully without process crashes.
- **Orchestrator Boundary**:
  - `Orchestrator._handle_media_request()` wraps media control and query dispatches in `try/except` blocks, routing user-friendly spoken confirmations to Piper TTS while suppressing raw tracebacks, internal Python exceptions, and JSON structures.

---

## Edge Case Tests

All edge cases were tested in [`scratch/test_media_robustness.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_robustness.py):

| Test | Expected | Actual | Result |
|---|---|---|---|
| **1. Empty Query (`""`)** | Controlled rejection: "Please specify a song or artist to play." | "Please specify a song or artist to play." | **PASS** |
| **2. Whitespace Query (`"   \t\n "`)** | Controlled rejection: "Please specify a song or artist to play." | "Please specify a song or artist to play." | **PASS** |
| **3. Non-string Query (`None, 123, [], {}, True`)** | Controlled rejection for all non-string inputs | Handled cleanly; zero tracebacks | **PASS** |
| **4. Very Long Query (10,000 chars)** | Capped query rejection; clean message < 200 chars | "The media search query is too long..." | **PASS** |
| **5. Search Returns No Results** | Clean "No results found for '...'" message | "No results found for 'ZzNonExistentTrack99999zZ'." | **PASS** |
| **6. Search With Empty `source_url`** | Rejection: "none had a playable audio stream" | "Found results for 'Ghost Track', but none had a playable audio stream." | **PASS** |
| **7. Search Raises Exception** | Clean error message: "Media search is currently unavailable." | "Media search is currently unavailable." | **PASS** |
| **8. `Player.play()` Raises Exception** | Clean error message: "Unable to play '...'." | "Unable to play 'Starboy'." | **PASS** |
| **9. `Player.pause()` Raises Exception** | Returns `False`; structured msg: "Unable to pause music..." | Handled cleanly; no crash | **PASS** |
| **10. `Player.resume()` Raises Exception** | Returns `False`; structured msg: "Unable to resume music..." | Handled cleanly; no crash | **PASS** |
| **11. `Player.stop()` Raises Exception** | Returns `False`; structured msg: "Unable to stop music..." | Handled cleanly; no crash | **PASS** |
| **12. Post-Failure Usability** | Agent immediately able to play valid song | Successfully recovered and played "Starboy" | **PASS** |
| **13. Track/State Consistency** | Rejection does not clear or corrupt active track | Active track retained accurately | **PASS** |
| **14. Invalid Control Sequences** | Rejections return `False` without state corruption | All invalid transitions safely rejected | **PASS** |
| **15. Repeated Stop** | Strictly idempotent; remains `STOPPED` | Successive stops return `True`; state `STOPPED` | **PASS** |
| **16. Repeated Pause** | Subsequent pauses return `False`; state remains `PAUSED` | Returns `False`; state remains `PAUSED` | **PASS** |
| **17. Repeated Resume** | Subsequent resumes return `False`; state remains `PLAYING` | Returns `False`; state remains `PLAYING` | **PASS** |

---

## Concurrency Tests

Tested in [`scratch/test_media_concurrency.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_concurrency.py):

- **Thread Count**: 10 concurrent worker threads
- **Operation Count**: 1,200 operations executed (120 control operations per thread)
- **Result**: Zero deadlocks, zero thread timeouts (synchronized startup via `threading.Barrier`)
- **Exceptions**: 0 exceptions caught across all threads
- **Deadlocks**: 0 deadlocks detected
- **Post-Stress Validation**: State strictly belongs to `MediaState`; `MediaAgent` remains responsive and executed normal playback post-test.

---

## Rapid State Tests

Tested sequential transition cascades:
- `PLAY -> STOP -> PLAY`: Clean recovery to new track.
- `PLAY -> PAUSE -> RESUME -> STOP`: Full standard lifecycle completed without issue.
- `PLAY -> PAUSE -> STOP -> PLAY`: Reset from paused state permits new playback immediately.
- `PLAY -> PLAY -> PLAY`: Rapid successive track switches replace previous streams without resource contention.
- `STOP -> STOP -> STOP`: Idempotency preserved.
- `PAUSE -> PAUSE`: Safe rejection on redundant pauses.
- `RESUME -> RESUME`: Safe rejection on redundant resumes.

---

## Real LibVLC Tests

Tested in [`scratch/test_real_media_robustness.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_real_media_robustness.py) using the local audio fixture [`scratch/test_long_song.wav`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_long_song.wav):

1. **Play**: Initiated local WAV playback (`PLAYING`).
2. **Stop**: Stopped active playback (`STOPPED`).
3. **Play Again**: Replayed audio after stop (`PLAYING`).
4. **Pause**: Paused active playback (`PAUSED`).
5. **Resume**: Resumed paused playback (`PLAYING`).
6. **Stop**: Stopped resumed playback (`STOPPED`).
7. **Repeated Play/Stop**: Executed 3 consecutive rapid play/stop cycles without state corruption.
8. **Full Sequence**: Executed `play -> pause -> resume -> stop` with accurate intermediate states.
9. **Release**: Explicit `release()` successfully freed native LibVLC handles.
10. **Operations After Release**: Post-release calls to `play()`, `pause()`, `resume()`, `stop()`, and `is_playing()` were rejected safely without crashing the Python process.

---

## Failure Recovery

Verified across both mock and native player configurations:
1. **Search Failure**: Agent handles network/index failure gracefully, responds cleanly, and recovers on the next valid query.
2. **Empty Search Result**: Zero-result queries return a user-friendly message without clearing previously playing track or state.
3. **Invalid Source URL**: Nonexistent local file or unparseable URI transitions player to `ERROR` and recovers on next valid file.
4. **Player Exception**: Native or mock player crashes are trapped at the `MediaAgent` and `Orchestrator` boundaries, returning a clean spoken message.
5. **Release/Cleanup Condition**: Releasing the player resets references; a new instance or re-instantiated agent recovers cleanly.

---

## Orchestrator Error Handling

Tested in [`scratch/test_media_orchestrator_robustness.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_orchestrator_robustness.py):

- Search failure returns `"Media search is currently unavailable."` to TTS.
- Playback failure returns `"Unable to play 'Starboy'."` to TTS.
- Missing `MediaAgent` returns `"My media system is not currently configured."` to TTS.
- Malformed inputs (`play`, `play    `, `play !@#$%^&*()_+`, `stream`) do not crash Orchestrator.
- Zero raw tracebacks, internal exceptions, or JSON metadata leak into `tts_enqueue_callback` or `stream_text_callback`.
- **Subsystem Isolation**:
  - `VisionAgent` call count remained 0 during media failures; resumed normal vision operations immediately when a vision query was issued.
  - `InternetAgent` call count remained 0 during media failures.
  - Zero `sounddevice` imports or calls exist in `media_agent.py`.

---

## Resource / Cleanup Audit

1. **LibVLC Instance & Player Count**: Single `Instance` and single `MediaPlayer` created per `SystemMediaPlayer` lifecycle; reused across tracks.
2. **Handle Release**: `release()` explicitly stops playback, releases native LibVLC C pointers, and clears Python references.
3. **Idempotent Cleanup**: Calling `release()` multiple times is safe and a no-op after initial release.
4. **Destructor Safety**: Added `__del__` invoking `release()` safely.
5. **Audio Stream Isolation**: No PortAudio or `sounddevice` streams are opened by media playback; media playback outputs via LibVLC's native output pipeline.

---

## Regression Results

All previous test suites were executed and verified passing:

| Suite | Scope | Result |
|---|---|---|
| `scratch/test_vision_agent.py` | Phase 7.5 Vision Agent | **PASS** (7/7 tests) |
| `scratch/test_media_player.py` | Phase 8.1 MediaPlayer Interface & Mock | **PASS** (13/13 tests) |
| `scratch/test_media_search.py` | Phase 8.2 MediaSearch Interface & Catalog | **PASS** (13/13 tests) |
| `scratch/test_system_media_player.py` | Phase 8.3 Real LibVLC Backend | **PASS** (16/16 tests) |
| `scratch/test_media_agent.py` | Phase 8.4 MediaAgent Unit Tests | **PASS** (19/19 tests) |
| `scratch/test_real_media_agent.py` | Phase 8.4 Real MediaAgent Integration | **PASS** (All steps) |
| `scratch/test_media_orchestrator.py` | Phase 8.5 Orchestrator Integration | **PASS** (12/12 tests) |
| `scratch/test_real_media_orchestrator.py` | Phase 8.5 Real Orchestrator Integration | **PASS** (All steps) |
| `scratch/test_voice_media_commands.py` | Phase 8.6 Voice Media Commands | **PASS** (6/6 tests) |
| `scratch/test_media_robustness.py` | Phase 8.7 Edge Case Tests | **PASS** (17/17 tests) |
| `scratch/test_media_concurrency.py` | Phase 8.7 Rapid Transitions & Concurrency | **PASS** (1,200 ops across 10 threads) |
| `scratch/test_real_media_robustness.py` | Phase 8.7 Real LibVLC Robustness | **PASS** (10/10 tests) |
| `scratch/test_media_orchestrator_robustness.py` | Phase 8.7 Orchestrator Boundary & Recovery | **PASS** (7/7 tests) |

---

## Files Changed

1. [`agents/media_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/media_agent.py):
   - Added `threading.RLock()` for synchronization across concurrent requests and state queries.
   - Added query length boundary (<= 500 characters) to prevent runaway TTS messages.
   - Synchronized track assignment and player delegation.
   - Added structured response helpers: `pause_playback()`, `resume_playback()`, and `stop_playback()`.
2. [`tools/media_player.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_player.py):
   - Added safe destructor (`__del__`) to `SystemMediaPlayer` invoking `release()`.
3. [`core/orchestrator.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py):
   - Wrapped pause, resume, and stop controls in `_handle_media_request()` with `try/except` boundaries.
   - Safe access to `vision_agent.camera` using nested `getattr()`.

---

## Files Created

1. [`scratch/test_media_robustness.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_robustness.py) — 17 edge cases testing query validation, empty/missing URLs, player/search exceptions, and invalid control sequences.
2. [`scratch/test_media_concurrency.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_concurrency.py) — Rapid sequential transitions and 10-thread concurrency stress test (1,200 operations).
3. [`scratch/test_real_media_robustness.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_real_media_robustness.py) — Real LibVLC play/stop/replay, pause/resume, rapid transitions, release, and post-release safety.
4. [`scratch/test_media_orchestrator_robustness.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_orchestrator_robustness.py) — Orchestrator error boundary, TTS message cleanliness, failure recovery, and agent isolation.
5. [`reports/phase_8_7_media_robustness.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_8_7_media_robustness.md) — Comprehensive Phase 8.7 report.

---

## Issues Found

1. **Issue: Concurrent Track and Source Race Condition**
   - *Root Cause*: `MediaAgent` previously delegated to `MediaPlayerInterface` without its own lock; concurrent calls to `play_query` could interleave setting `self._current_track` while the player switched tracks.
   - *Fix*: Added `self._lock = threading.RLock()` to `MediaAgent` protecting `play_query`, `play`, `pause`, `resume`, `stop`, and `get_current_track`.
   - *Affected Files*: [`agents/media_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/media_agent.py).
   - *Regression Impact*: None; backwards-compatible and thread-safe.

2. **Issue: Unbounded Long Search Queries Leaking into TTS**
   - *Root Cause*: Absurdly long queries (e.g. 10,000 characters) resulted in lengthy "No results found for '<query>'" messages passed directly to TTS.
   - *Fix*: Added query length validation in `MediaAgent.play_query()` rejecting queries > 500 characters upfront with a concise message.
   - *Affected Files*: [`agents/media_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/media_agent.py).
   - *Regression Impact*: None.

3. **Issue: Unhandled Exceptions in Custom Media Agent Control Methods Reaching Orchestrator**
   - *Root Cause*: In `core/orchestrator.py`, `_handle_media_request()` lacked `try/except` wrapping around `self.media_agent.pause()`, `self.media_agent.resume()`, and `self.media_agent.stop()`.
   - *Fix*: Added `try/except` blocks around control calls, guaranteeing natural language spoken responses even if a broken agent implementation raises.
   - *Affected Files*: [`core/orchestrator.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py).
   - *Regression Impact*: None; improves overall voice loop resilience.

4. **Issue: Native LibVLC Handle Leak on Unclean Termination**
   - *Root Cause*: `SystemMediaPlayer` lacked a `__del__` destructor, relying solely on explicit `release()` calls.
   - *Fix*: Added a safe `__del__` destructor calling `self.release()` in `SystemMediaPlayer`.
   - *Affected Files*: [`tools/media_player.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_player.py).
   - *Regression Impact*: None.

---

## Known Limitations

- YouTube / network media stream extraction (`yt-dlp`) is not implemented in this phase.
- Raspberry Pi hardware is not tested (testing conducted on local Windows environment).
- AudioAgent remains completely frozen.
- VisionAgent remains completely frozen.

---

## Final Status

**PASS** — All acceptance criteria are satisfied, all edge case and concurrency tests passed with 0 errors/deadlocks, real LibVLC lifecycle and rapid state transitions validated, and all existing Phase 7 and Phase 8.1–8.6 regressions remain 100% passing.
