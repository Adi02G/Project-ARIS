# ARIS Stage 1.6C — Audio Concurrency and Recovery Review (READ-ONLY)

**Date:** 2026-10-21  
**Status:** COMPLETE (READ-ONLY Review)  
**Target:** Stage 1.6B Voice Lifecycle Reliability Implementation  
**Review Scope:** `agents/audio_agent.py`, `core/state_manager.py`, `agent.py`, `scratch/test_voice_lifecycle_fixes.py`  

---

## 1. Executive Summary

This review independently audits the four voice lifecycle reliability fixes implemented in Stage 1.6B. The audit focused on concurrency safety, deadlock potential, clock skew vulnerability, resource leaks, edge-case behavior, and integration across the voice pipeline.

### High-Level Verdict
- **Concurrency & Deadlock Safety:** Verified. The shared audio output synchronization mechanism (`AUDIO_OUTPUT_LOCK`) has a strict lock hierarchy depth of 1, completely preventing lock-order inversion and PortAudio device contention between `SoundManager` and `AudioAgent`.
- **Resource Cleanup:** Verified for normal completion and exceptions across both PortAudio streams (`sd.InputStream`, `sd.RawOutputStream`) and sound playback.
- **Identified Integration Defect:** A concrete behavioral defect was discovered in `agent.py:L476-478`: when adaptive recording is cancelled by an external interrupt event (`self.interrupted`), the flag is not cleared upon returning `None`. Consequently, the *next* wake-word detection is swallowed and discarded by `agent.py:L458-461` as an unhandled reset, requiring the user to speak the wake-word twice.
- **Clock & Timing Enhancements:** Identified minor risks with `time.time()` wall-clock skew in `wait_for_tts()`, and identified opportunity for `time.monotonic()`.

---

## 2. Review A — TTS Timeout & Worker Synchronization

### 2.1 Code Trace & Line References
- **Target File:** [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py)
  - Initialization: `self._last_tts_progress_time: float = 0.0` ([`L64`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L64))
  - Output Stream Progress: `self._last_tts_progress_time = time.time()` inside `speak()` ([`L321`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L321))
  - Worker Pop Progress: `self._last_tts_progress_time = time.time()` inside `_tts_worker_loop()` ([`L428`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L428))
  - Inactivity Timeout Check: `elapsed_since_progress = time.time() - self._last_tts_progress_time` in `wait_for_tts()` ([`L409-410`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L409-L410))
  - Timeout Reset & Abort: `self.interrupt_tts()` in `wait_for_tts()` ([`L415`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L415)) and reset to `0.0` in `interrupt_tts()` ([`L381`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L381))

### 2.2 Synchronization Strategy for `_last_tts_progress_time`
- **Current Pattern:**
  - Written under `self.tts_queue_lock` in `_tts_worker_loop()` ([`L424-428`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L424-L428)) and `interrupt_tts()` ([`L378-381`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L378-L381)).
  - Written under `self.audio_output_lock` in `speak()` ([`L321`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L321)).
  - Read without locks in `wait_for_tts()` ([`L409`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L409)).
- **Safety Assessment:**
  - In CPython (under the Global Interpreter Lock), reading and updating a single 64-bit float reference is atomic at the bytecode level (`STORE_FAST` / `LOAD_FAST`).
  - However, because `speak()` writes without `tts_queue_lock`, reading `_last_tts_progress_time` outside a mutex violates strict multi-threaded lock discipline.
  - **Risk Classification:** *Potential Risk (Low).* No memory corruption or torn reads can occur in Python, but acquiring `tts_queue_lock` or using a dedicated atomic lock when reading/writing `_last_tts_progress_time` is formally cleaner.

### 2.3 Clock Safety: `time.time()` vs. `time.monotonic()`
- **Current Pattern:** `time.time()` is used for timestamping and elapsed calculation.
- **Safety Assessment:**
  - `time.time()` reports system wall-clock time. If NTP synchronizes the system clock backwards during TTS playback, `time.time() - self._last_tts_progress_time` becomes negative, artificially extending the timeout.
  - Conversely, if the clock steps forward (e.g., wake from sleep or daylight saving step), the timeout can trigger prematurely.
  - **Risk Classification:** *Potential Risk (Low to Medium in production environments).*
  - **Recommendation:** Replace `time.time()` with `time.monotonic()` in `_last_tts_progress_time` tracking and `wait_for_tts()`.

### 2.4 Interaction: `wait_for_tts()`, `interrupt_tts()`, Process Termination, and Reaping
- **Current Trace:**
  - When `wait_for_tts()` times out at [`L410`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L410), it calls `self.interrupt_tts()`.
  - `interrupt_tts()` ([`L382-387`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L382-L387)) executes:
    ```python
    if self.current_audio_process:
        try:
            self.current_audio_process.terminate()
        except Exception:
            pass
        self.current_audio_process = None
    ```
  - Meanwhile, in `speak()` ([`L302-305`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L302-L305)), `self.current_audio_process.stdout.read(4096)` either returns `b""` due to broken pipe/process termination, or raises an `AttributeError` if `self.current_audio_process` was set to `None`.
  - In `speak()`, the entire block is wrapped in `try ... except Exception`, which safely catches `AttributeError` and prints a warning without crashing.
  - In `speak()` `finally:` ([`L339-348`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L339-L348)), it checks `if self.current_audio_process:` before calling `wait(timeout=0.2)`.
  - **Nuance Identified:** Because `interrupt_tts()` sets `self.current_audio_process = None` immediately, `speak()`'s finally block skips the `wait(timeout=0.2)` call.
  - **Risk Classification:** *Potential Risk (Low).* On Windows, `interrupt_tts()` should call `wait(timeout=0.2)` *before* setting `self.current_audio_process = None` to ensure the OS process table entry is reaped immediately.

### 2.5 Worker Blocked in Audio Output / Lock Contention
- If `AudioAgent.speak()` is waiting to acquire `self.audio_output_lock` because `SoundManager.play_sound()` is playing an acknowledgment sound, `_last_tts_progress_time` does not advance.
- However, since sound effects are brief (0.3s - 1.5s) and `stall_timeout` defaults to 10.0s, normal sound playback will never inadvertently trigger the stall timeout.
- If audio hardware hangs completely in `sd.wait()`, timing out after 10.0s is the correct recovery behavior.

---

## 3. Review B — Wake-Word Resampling & Spectral Characteristics

### 3.1 OpenWakeWord Input Contract
- **Input Specifications:**
  - Sample rate: 16,000 Hz.
  - Channel count: 1 (mono).
  - Data type: `int16`.
  - Amplitude range: `[-32768, 32767]`.
  - Frame length: 1280 samples per step (80 ms window).

### 3.2 Native 16 kHz Path Verification
- In `wait_for_wake_word()` ([`L771-772`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L771-L772)):
  - `use_resampling = (input_rate != OWW_SAMPLE_RATE)` evaluates to `False` for 16 kHz.
  - In `_listen_loop()` ([`L835-836`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L835-L836)), `if use_resampling:` is skipped.
  - Native 16 kHz audio flows directly to `self.oww_model.predict(audio_data)` with zero compute overhead and zero numerical alterations.
  - Furthermore, `_resample_for_wakeword()` includes a fast-path guard (`if len(audio_data) == target_chunk_size: return audio_data.astype(np.int16)`).

### 3.3 44.1 kHz and 48 kHz Paths Verification
- **48,000 Hz:**
  - $48000 / 16000 = 3.0$ (exact integer ratio).
  - `input_chunk_size = int(1280 * 3.0) = 3840` samples ($3840 / 48000 = 0.080$ s).
  - Resampling 3840 to 1280 samples via `scipy.signal.resample` yields exactly 1280 samples at 16 kHz.
- **44,100 Hz:**
  - $44100 / 16000 = 2.75625$.
  - `input_chunk_size = int(1280 * 2.75625) = int(3528.0) = 3528` samples ($3528 / 44100 = 0.080$ s).
  - `3528` is an exact integer ($1280 \times 44100 / 16000 = 3528$).
  - Resampling 3528 to 1280 samples via `scipy.signal.resample` yields exactly 1280 samples at 16 kHz.
- **Timing & Amplitude Consistency:**
  - Buffer durations at 44.1k and 48k are strictly 80 ms, matching OpenWakeWord's internal frame step.
  - `np.clip(resampled, -32768.0, 32767.0).astype(np.int16)` ([`L736`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L736)) guarantees compliance with the 16-bit signed integer dynamic range.

### 3.4 Spectral Characteristics of `scipy.signal.resample`
- `scipy.signal.resample` uses Fourier transform (FFT -> frequency truncation -> IFFT). It acts as an ideal sinc / brick-wall low-pass filter, cutting off frequencies above 8 kHz (the 16 kHz Nyquist rate).
- **Comparison to Prior Code:**
  - The audited Phase 1.6A code used raw slice decimation (`audio_data[::step]`), which possessed zero anti-aliasing filtering. Energy between 8 kHz and 24 kHz folded directly back into the 0–8 kHz band, producing harmonic distortion.
  - The 1.6B Fourier resampling eliminates spectral foldover.
- **Potential Boundary Ripple:**
  - Because Fourier resampling assumes periodic boundary conditions, processing independent 80 ms chunks without overlap-add can produce minor Gibbs ringing at chunk boundaries (samples 0 and 1279).
  - OpenWakeWord operates on 80-frame Mel spectrograms with 50% window overlap; isolated edge samples have negligible impact on model accuracy compared to the previous broad-spectrum aliasing.
  - **Recommendation:** In a future optimization phase, `scipy.signal.resample_poly` (polyphase FIR filter) can be evaluated to eliminate the circular convolution assumption entirely.

---

## 4. Review C — Recording Interruption Lifecycle & Integration

### 4.1 Internal Lifecycle in `AudioAgent.record_voice_adaptive()`
- **Cancellation Check Points:**
  - Before reading frames, inside the PortAudio callback ([`L496-498`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L496-L498)).
  - Inside the main thread sleep loop ([`L552-555`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L552-L555)).
- **Response Latency:**
  - The loop sleeps in increments of `chunk_duration * 1000 = 50ms` ([`L556`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L556)).
  - Upon receiving an interrupt, the loop breaks within $\le 50$ ms.
- **Cleanup Guarantee:**
  - `stream = sd.InputStream(...)` is entered via `with stream:`.
  - The `finally:` block ([`L560-569`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L560-L569)) explicitly calls `stream.stop()` and `stream.close()`.
  - On cancellation, `interrupted or is_interrupted()` evaluates to `True`, prints diagnostic, and returns `None` ([`L571-573`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L571-L573)). No file is written.

### 4.2 Integration Defect in `agent.py` (Confirmed Defect)
- **Location:** [`agent.py:L456-478`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L456-L478)
- **Code Trace:**
  ```python
  456: while True:
  457:     trigger_source = self.detect_wake_word_or_ptt()
  458:     if self.interrupted.is_set():
  459:         self.interrupted.clear()
  460:         self.set_state(BotStates.IDLE, "Resetting...")
  461:         continue
  462:     self.set_state(BotStates.LISTENING, "I'm listening!")
  ...
  471:     audio_file = self.record_voice_adaptive()
  ...
  476:     if not audio_file:
  477:         self.set_state(BotStates.IDLE, "Heard nothing.")
  478:         continue
  ```
- **Defect Mechanism:**
  1. Suppose an external interruption occurs while ARIS is in `BotStates.LISTENING` (e.g., user interrupts during recording).
  2. `self.interrupted.set()` is called.
  3. `AudioAgent.record_voice_adaptive()` detects `self.interrupted.is_set()`, halts recording within 50ms, and returns `None`.
  4. In `agent.py:L476`, `if not audio_file:` triggers.
  5. In `agent.py:L477-478`, ARIS sets state to `IDLE` ("Heard nothing.") and executes `continue`.
  6. **Notice: `self.interrupted.clear()` was never called!** `self.interrupted` remains `set`.
  7. The loop returns to [`L457`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L457): `self.detect_wake_word_or_ptt()`. The wake listener blocks waiting for speech.
  8. The user speaks the wake word ("Hey ARIS").
  9. `detect_wake_word_or_ptt()` detects the wake word and returns `"WAKE"`.
  10. Execution advances to [`L458`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L458): `if self.interrupted.is_set():`.
  11. Because `self.interrupted` was left set from the previous interrupted recording, lines 459-461 execute:
      `self.interrupted.clear()`
      `self.set_state(BotStates.IDLE, "Resetting...")`
      `continue`
  12. **The valid wake-word detection is discarded.** The user is forced to say the wake word a second time.
- **Risk Classification:** *Confirmed Behavioral Defect.*
- **Remediation:** In `agent.py:L476-478`, explicitly clear `self.interrupted`:
  ```python
  if not audio_file:
      self.interrupted.clear()
      self.set_state(BotStates.IDLE, "Heard nothing.")
      continue
  ```

### 4.3 Trigger Mechanism for Spacebar / Keyboard Interrupt
- In [`agent.py:L349-354`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L349-L354):
  ```python
  def handle_speaking_interrupt(self, event=None):
      if self.current_state in (BotStates.SPEAKING, BotStates.THINKING):
          self.interrupted.set()
          self.thinking_sound_active.clear()
          self.audio_agent.interrupt_tts()
          self.set_state(BotStates.IDLE, "Interrupted.")
  ```
- **Observation:** `handle_speaking_interrupt` is bound to the spacebar (`master.bind('<space>', ...)`). It checks `self.current_state in (SPEAKING, THINKING)`.
- When ARIS is recording, `self.current_state` is `BotStates.LISTENING`. Pressing spacebar during recording does not set `self.interrupted`.
- **Recommendation:** Allow `handle_speaking_interrupt` to also accept `BotStates.LISTENING` if keyboard cancellation of microphone recording is desired.

---

## 5. Review D — Shared Audio Output Mutex & Concurrency

### 5.1 Mutex Enumeration & Scope
- **Module-Level Lock:** `AUDIO_OUTPUT_LOCK = threading.Lock()` in [`core/state_manager.py:L31`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py#L31).
- **SoundManager:** `self.audio_lock = audio_lock if audio_lock is not None else AUDIO_OUTPUT_LOCK` in [`core/state_manager.py:L44`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py#L44).
- **AudioAgent:** `self.audio_output_lock` resolves to `self.sound_manager.audio_lock` or `AUDIO_OUTPUT_LOCK` in [`agents/audio_agent.py:L58-67`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L58-L67).
- Both components reference the identical lock instance in memory.

### 5.2 Lock Acquisition Graph & Deadlock Freedom
```
[Thread A: SoundManager.play_sound()]
  acquire(self.audio_lock)
    sd.play(...)
    sd.wait(...)
  release(self.audio_lock)

[Thread B: AudioAgent._tts_worker_loop()]
  acquire(self.tts_queue_lock)
    text = self.tts_queue.pop(0)
  release(self.tts_queue_lock)   <-- RELEASED BEFORE ENTERING SPEAK()

  AudioAgent.speak(text)
    acquire(self.audio_output_lock)  (same instance as self.audio_lock)
      sd.RawOutputStream(...)
        stream.write(...)
    release(self.audio_output_lock)
```
- **Key Invariants:**
  1. `SoundManager.play_sound()` acquires zero nested locks while holding `self.audio_lock`.
  2. `AudioAgent.speak()` acquires zero nested locks while holding `self.audio_output_lock`.
  3. `_tts_worker_loop()` releases `tts_queue_lock` *before* invoking `speak()`.
  4. `StateManager.set_state()` releases `self._lock` before invoking listeners; it never calls `play_sound()` under `self._lock`.
- **Verdict:** Maximum lock depth is 1. Lock-order inversion and deadlock are impossible.

### 5.3 Behavior of `join(timeout=0.5)` in `stop_thinking_sound_loop()`
- Trace of the scenario where a thinking sound is actively playing when `speak()` starts:
  1. `speak()` calls `self.sound_manager.stop_thinking_sound_loop(timeout=0.5)` ([`agents/audio_agent.py:L250-251`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L250-L251)).
  2. `self.thinking_sound_active.clear()` is called ([`core/state_manager.py:L115`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py#L115)).
  3. `self._thinking_thread.join(timeout=0.5)` waits up to 0.5s for the sound to finish.
  4. Suppose the thinking WAV file has 1.0s remaining in `sd.wait()`.
  5. The 0.5s timeout expires, and `join()` returns to `speak()`.
  6. At this moment, `_thinking_thread` is still alive and still in `play_sound()`, holding `self.audio_lock`.
  7. Next, `speak()` executes: `with self.audio_output_lock:` ([`agents/audio_agent.py:L253`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L253)).
  8. Because `audio_output_lock` is the same lock as `self.audio_lock`, `speak()` **blocks safely** waiting for `_thinking_thread` to release `self.audio_lock`.
  9. `_thinking_thread` finishes `sd.wait()`, exits `with self.audio_lock:`, checks `while self.thinking_sound_active.is_set():` (now False), and terminates.
  10. `speak()` immediately unblocks, acquires `audio_output_lock`, and opens `sd.RawOutputStream`.
- **Verdict on Competing Playback:** Verified. Even if `join(timeout=0.5)` times out, `speak()` cannot enter its playback section while the background thread holds the device.
- **Latency Observation:** Speech output will be delayed by the remaining duration of the active thinking sound (up to ~1.0s). This is a latency trade-off that prioritizes audio stability over cutting off thinking sounds abruptly.

### 5.4 Lock Release on Exceptions & Early Returns
- Both `SoundManager.play_sound()` ([`core/state_manager.py:L60`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py#L60)) and `AudioAgent.speak()` ([`agents/audio_agent.py:L253`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L253)) use Python context managers (`with self.audio_lock:`).
- Python guarantees `__exit__` execution on normal return, early break, or unhandled exceptions.
- Verified in deterministic unit tests `test_lock_release_on_play_sound_exception` and `test_lock_release_on_tts_exception`.

---

## 6. Review E — Test Coverage Assessment

### 6.1 Production Calls Verification
- Inspection of `scratch/test_voice_lifecycle_fixes.py` confirms that unit tests invoke genuine production entry points:
  - `TestSubstage1TTSStallTimeout`: invokes `AudioAgent.wait_for_tts()`, `interrupt_tts()`.
  - `TestSubstage2WakeWordResampling`: invokes `AudioAgent._resample_for_wakeword()`.
  - `TestSubstage3AdaptiveRecordingInterruption`: invokes `AudioAgent.record_voice_adaptive()`.
  - `TestSubstage4AudioOutputCoordination`: invokes `SoundManager.play_sound()` and `AudioAgent.speak()`.

### 6.2 Missing Test Cases & Coverage Gaps
1. **End-to-End Resampling in `_listen_loop()`:**
   - `test_voice_lifecycle_fixes.py` tests `_resample_for_wakeword()` as a standalone function.
   - It does not test `_listen_loop()` with `use_resampling=True` to confirm that resampled frames are routed correctly to `oww_model.predict()`.
2. **`agent.py` Interruption State Reset Test:**
   - No unit test asserts that `agent.py:safe_main_execution` clears `self.interrupted` when `record_voice_adaptive()` returns `None`.
3. **Subprocess Handle Reaping on Stalled Timeout:**
   - `test_stalled_tts_aborts_within_timeout` verifies that `wait_for_tts()` aborts within 0.16s and clears the queue, but uses a mock process rather than testing real OS handle reclamation.

---

## 7. Prioritized Recommendations

### Priority 1: High (Fix Stale Interrupt in `agent.py`)
- **File:** `agent.py:L476-478`
- **Action:** Clear `self.interrupted` when `record_voice_adaptive()` returns `None`.
  ```python
  if not audio_file:
      self.interrupted.clear()
      self.set_state(BotStates.IDLE, "Heard nothing.")
      continue
  ```
- **Benefit:** Prevents discarding the user's next wake word after an interrupted recording.

### Priority 2: Medium (Monotonic Clock for Progress Tracking)
- **File:** `agents/audio_agent.py:L321, L396, L409, L428`
- **Action:** Replace `time.time()` with `time.monotonic()` for `_last_tts_progress_time` tracking and timeout evaluation.
- **Benefit:** Protects TTS inactivity timeout against system wall-clock adjustments and NTP corrections.

### Priority 3: Medium (Subprocess Reaping in `interrupt_tts()`)
- **File:** `agents/audio_agent.py:L382-387`
- **Action:** Call `self.current_audio_process.wait(timeout=0.2)` after `terminate()` before setting attribute to `None`.
- **Benefit:** Guarantees immediate OS process table reclamation even when interrupted asynchronously from the waiting thread.

### Priority 4: Low (FIR Polyphase Resampling)
- **File:** `agents/audio_agent.py:L735`
- **Action:** Investigate `scipy.signal.resample_poly` as an upgrade to FFT `scipy.signal.resample`.
- **Benefit:** Eliminates periodic circular convolution assumptions at chunk boundaries.

---

No production changes made. Awaiting operator review and explicit approval.
