# Phase 1.6D: Interruption Recovery and TTS Cleanup Report

**Date:** 2026-10-21  
**Status:** COMPLETE (Awaiting Operator Review)  
**Target:** Interruption Recovery and TTS Cleanup Remediation  
**Authority:** `reports/phase_1_6c_concurrency_recovery_review.md`  

---

## 1. Executive Summary

Stage 1.6D successfully resolved the confirmed interruption-state recovery defect in `agent.py` and hardened the TTS timeout and subprocess cleanup paths in `agents/audio_agent.py`:
1. **Interruption-State Recovery (`agent.py`):** Fixed the bug where cancelling microphone recording via external interrupt left `self.interrupted` set. When recording returns `None`, `self.interrupted` is now explicitly checked and cleared before continuing to the wake-word listener, preventing the subsequent wake-word from being swallowed as an unexpected reset cycle.
2. **Monotonic Progress Tracking (`agents/audio_agent.py`):** Replaced `time.time()` with `time.monotonic()` for `_last_tts_progress_time` tracking and stall timeout calculation in `wait_for_tts()`, eliminating vulnerability to system wall-clock adjustments and NTP corrections. Synchronized progress updates and reads cleanly under `self.tts_queue_lock`.
3. **Bounded Subprocess Reaping (`agents/audio_agent.py`):** Replaced unmonitored termination with a robust static helper `_reap_process(proc, timeout=0.5)`. The helper closes stdout, calls `terminate()`, waits boundedly for process exit, escalates to `kill()` if termination times out, and reports any unreapable process table entry. Integrated this helper across `speak()`, `interrupt_tts()`, and `cleanup()`.

All 24 focused tests in `scratch/test_voice_lifecycle_fixes.py` passed in 0.983s. All 130 existing regression tests across 5 test suites passed with 0 failures and 0 regressions. No full ARIS session or physical microphone test was executed.

---

## 2. Confirmed Root Causes

### 2.1 Stale Interruption Flag Swallowing Next Wake Word (`agent.py`)
- **Root Cause:** When `AudioAgent.record_voice_adaptive()` detected `is_interrupted()`, it aborted early and returned `None`. In `agent.py:safe_main_execution`:
  ```python
  audio_file = self.record_voice_adaptive()
  if not audio_file:
      self.set_state(BotStates.IDLE, "Heard nothing.")
      continue
  ```
  `self.interrupted` was never cleared on this path. Consequently, the flag remained set while `detect_wake_word_or_ptt()` blocked for the next wake word. When the user spoke "Hey ARIS", the detection returned `"WAKE"`, but lines 458–461 executed:
  ```python
  if self.interrupted.is_set():
      self.interrupted.clear()
      self.set_state(BotStates.IDLE, "Resetting...")
      continue
  ```
  The valid wake word was swallowed, resetting the bot to IDLE and requiring the user to speak the wake word a second time.

### 2.2 Wall-Clock Slew & Dangling Subprocess Handles (`agents/audio_agent.py`)
- **Root Cause A (Clock Skew):** `time.time()` was used to measure elapsed progress. Slew adjustments backwards could cause negative elapsed calculations, delaying stall recovery.
- **Root Cause B (Dangling Subprocess Handles):** In `interrupt_tts()`, `self.current_audio_process.terminate()` was called without `wait()`, and `self.current_audio_process` was set to `None` immediately. When `speak()` reached its `finally:` block, it saw `self.current_audio_process == None`, skipping the `wait(timeout=0.2)` call and leaving the terminated Piper process un-reaped until garbage collection.

---

## 3. Minimal Production Fixes

### 3.1 `agent.py` (Interruption-State Recovery)
- In [`agent.py:L476-483`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L476-L483), updated the `if not audio_file:` block:
  ```python
  if not audio_file: 
      was_interrupted = self.interrupted.is_set()
      if was_interrupted:
          self.interrupted.clear()
          self.set_state(BotStates.IDLE, "Recording interrupted.")
      else:
          self.set_state(BotStates.IDLE, "Heard nothing.")
      continue
  ```
- **Guarantees:**
  - If the recording aborted due to an interruption, `self.interrupted` is consumed and cleared before the next wake listener loop begins.
  - Normal silence timeouts ("Heard nothing.") are preserved.
  - A genuinely new interruption arriving while waiting for the next wake word is still caught by line 458.

### 3.2 `agents/audio_agent.py` (Monotonic Progress & Bounded Subprocess Reaping)
- Added `_reap_process(proc, timeout=0.5)` static method ([`L237-259`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L237-L259)):
  - Closes `proc.stdout` to release any blocked reader threads.
  - If `proc.poll() is None`, calls `proc.terminate()` and `proc.wait(timeout=timeout)`.
  - On `subprocess.TimeoutExpired`, escalates to `proc.kill()` and bounded `proc.wait(timeout=timeout)`.
  - Logs actionable errors if reaping fails.
- Switched `_last_tts_progress_time` to `time.monotonic()` and synchronized updates:
  - In `speak()` ([`L346-347`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L346-L347)): updated under `with self.tts_queue_lock: self._last_tts_progress_time = time.monotonic()`.
  - In `_tts_worker_loop()` ([`L441`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L441)): updated to `time.monotonic()`.
  - In `wait_for_tts()` ([`L412, L419, L425`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L412-L425)): read `last_progress` under `tts_queue_lock` and calculated `time.monotonic() - last_progress`.
- Integrated `_reap_process()` in:
  - `speak()` `finally:` ([`L363-366`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L363-L366))
  - `interrupt_tts()` ([`L399-402`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L399-L402))
  - `cleanup()` ([`L870-873`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L870-L873))

---

## 4. Test Cases and Actual Results

### 4.1 Substage 1: Interruption-State Recovery (`TestStage16DInterruptionStateRecovery`)
Command: `.\venv\Scripts\python.exe -m unittest scratch/test_voice_lifecycle_fixes.py`
- `test_interrupted_recording_clears_flag_and_allows_next_wake_word`: PASS
  - Verifies that when recording is interrupted, `self.interrupted` is cleared, and the following wake-word detection transitions to `BotStates.LISTENING` and executes `chat_and_respond` rather than resetting.
- `test_genuinely_new_interruption_during_recovery_is_not_lost`: PASS
  - Verifies that an interruption occurring while waiting for the next wake word is caught by line 458 and resets to `BotStates.IDLE` ("Resetting..."), without launching recording.
- `test_normal_recording_not_affected`: PASS
  - Verifies that successful recordings proceed directly to transcription and response.
- `test_silence_timeout_handled_normally`: PASS
  - Verifies that silence timeouts (returning `None` without `interrupted` flag) transition to "Heard nothing." without altering the flag.

### 4.2 Substage 2: Monotonic TTS Progress & Process Reaping (`TestStage16DTTSCleanupAndMonotonic`)
- `test_monotonic_progress_tracking`: PASS
  - Verifies monotonic progression of `_last_tts_progress_time` under `tts_queue_lock`.
- `test_reap_process_normal_termination`: PASS
  - Verifies `stdout.close()`, `terminate()`, and `wait(timeout=0.2)` are invoked for active subprocess.
- `test_reap_process_escalates_to_kill_on_timeout`: PASS
  - Verifies escalation to `kill()` when `terminate()` wait raises `TimeoutExpired`.
- `test_interrupt_tts_reaps_process_completely`: PASS
  - Verifies `interrupt_tts()` reaps the active process and clears `self.current_audio_process`.

**Focused Suite Total:** 24 tests run, 24 passed in 0.983s.

---

## 5. Full Regression Suite Results

| Test Suite | Command | Tests Run | Result | Duration |
| :--- | :--- | :---: | :---: | :---: |
| Voice Lifecycle & 1.6D Suite | `.\venv\Scripts\python.exe -m unittest scratch/test_voice_lifecycle_fixes.py` | 24 | **24 PASS** | 0.983s |
| Whisper Vocabulary Hint | `.\venv\Scripts\python.exe -m unittest scratch/test_whisper_vocabulary_hint.py` | 23 | **23 PASS** | 0.669s |
| Search Relevance Gate | `.\venv\Scripts\python.exe -m unittest scratch/test_search_relevance_gate.py` | 25 | **25 PASS** | 0.114s |
| Live Information Grounding | `.\venv\Scripts\python.exe -m unittest scratch/test_live_information_grounding.py` | 22 | **22 PASS** | 0.081s |
| Memory Commands | `.\venv\Scripts\python.exe -m unittest scratch/test_memory_commands.py` | 17 | **17 PASS** | 0.111s |
| Fact Extraction | `.\venv\Scripts\python.exe -m unittest scratch/test_fact_extraction.py` | 43 | **43 PASS** | 1.164s |
| **Combined Total** | — | **154** | **154 PASS** (0 failures, 0 regressions) | **3.122s** |

---

## 6. Diff Review

- **Production Code Changes:**
  - `agent.py`: 8 lines modified in `safe_main_execution` (`if not audio_file:` block).
  - `agents/audio_agent.py`:
    - 23 lines added for `_reap_process` static helper.
    - 2 lines updated in `speak()` for `time.monotonic()` progress update under `tts_queue_lock`.
    - 6 lines updated in `speak()` `finally:` calling `_reap_process()`.
    - 4 lines updated in `interrupt_tts()` calling `_reap_process()`.
    - 4 lines updated in `wait_for_tts()` for `time.monotonic()` and synchronized `last_progress` read.
    - 1 line updated in `_tts_worker_loop()` for `time.monotonic()`.
    - 4 lines updated in `cleanup()` calling `_reap_process()`.
- **Test Code Changes:**
  - `scratch/test_voice_lifecycle_fixes.py`: 8 new unit tests added covering Stage 1.6D interruption-state recovery and process cleanup.

---

## 7. Remaining Risks

1. **Hardware-Specific Audio Driver Latency:** All verification was automated using isolated mocks, loopback fixtures, and synthetic PCM streams. Physical microphone and soundcard latencies (e.g. Windows Realtek WASAPI buffer renegotiation) can add small hardware-level delays (~50ms) during stream teardown.
2. **Keyboard Spacebar Interruption Binding:** `handle_speaking_interrupt` is currently restricted to `(BotStates.SPEAKING, BotStates.THINKING)`. Spacebar presses during `BotStates.LISTENING` do not trigger an interruption. This is by design (PTT toggle is the primary microphone control), but should be kept in mind for user interaction expectations.

---

## 8. Confirmation of System Preservation

- `TRACKER.md` was preserved strictly unmodified.
- No git operations (staging, stashing, resets, commits, or pushes) were performed.
- Pre-existing reports, fixtures, experiment results, and memory remain untouched.
- Default VAD threshold remains `0.70`, configuration safety validation remains active, and vocabulary hint remains unchanged.
- Zero dependencies were added or upgraded.

---

Stage 1.6D complete. Automated results and diff await operator review. No live ARIS verification performed.
