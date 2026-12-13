# Phase 1.6B: Voice Lifecycle Reliability Fixes Report

**Date:** 2026-10-21  
**Status:** COMPLETE (Awaiting Operator Review)  
**Target:** Voice Lifecycle Reliability Remediation  
**Authority:** `reports/phase_1_6a_voice_lifecycle_audit.md`  

---

## 1. Executive Summary

Stage 1.6B resolved the four approved voice interaction lifecycle reliability defects identified during the Stage 1.6A audit:
1. **TTS Inactivity Stall Timeout:** Replaced the broken `elif` branch in `AudioAgent.wait_for_tts()` with active timestamp progress tracking inside the audio streaming loop, ensuring hung or blocked Piper subprocesses terminate cleanly within bounded time.
2. **OpenWakeWord Anti-Aliasing Resampling:** Replaced raw integer index decimation with band-limited Fourier resampling (`scipy.signal.resample`) with amplitude range preservation and int16 casting, eliminating spectral aliasing on non-16kHz audio hardware (44.1kHz / 48kHz).
3. **Adaptive Recording Cancellation:** Added cooperative cancellation checks to `AudioAgent.record_voice_adaptive()` across the silence detection and frame collection loop, ensuring prompt exit (<=50ms) and complete PortAudio stream cleanup when interrupted.
4. **Audio Output Serialization Mutex:** Introduced a shared `audio_output_lock` between `SoundManager.play_sound()` and `AudioAgent.speak()`, preventing concurrent PortAudio output stream collisions and stopping background thinking sounds prior to speech synthesis.

All 16 focused unit tests passed deterministically. All 130 existing regression tests across 5 test suites passed with zero failures or regressions. No live hardware microphone tests or Full ARIS sessions were run.

---

## 2. Root Cause Analysis (Confirmed For Each Defect)

### Substage 1: TTS Stall Inactivity Timeout
- **Audited Location:** `agents/audio_agent.py:L380-384` (historical line numbers)
- **Confirmed Root Cause:** The previous implementation evaluated `elif (time.time() - last_progress) > stall_timeout:`. Because the preceding `if bool(self.tts_queue) or self.tts_active.is_set():` branch was always true whenever TTS was active or queued, the stall timeout branch was mathematically unreachable while TTS was active. If a Piper subprocess hung or PortAudio blocked, ARIS remained permanently frozen in `wait_for_tts()`.

### Substage 2: OpenWakeWord Aliasing Resampling
- **Audited Location:** `agents/audio_agent.py:L749-753` (historical line numbers)
- **Confirmed Root Cause:** The wake listener converted non-16kHz input frames to 1280-sample chunks via raw index slicing (`audio_data[::step]`). Without low-pass filtering, frequencies above the 8kHz Nyquist cutoff folded over into the speech band, causing harmonic distortion and false wake triggers or missed detections on standard 44.1kHz/48kHz USB microphones.

### Substage 3: Uninterruptible Adaptive Recording
- **Audited Location:** `agents/audio_agent.py:L485-503` (historical line numbers)
- **Confirmed Root Cause:** `record_voice_adaptive()` lacked any cancellation parameter or `interrupted.is_set()` check within its stream loop (`while not recording_done and recorded_chunks < max_chunks:`). If a user pressed PTT, triggered an escape, or changed their mind during the 1.8-second trailing silence phase, the recording thread could not abort early and was forced to run to completion.

### Substage 4: Concurrent Audio Device Collision
- **Audited Location:** `core/state_manager.py:L75-76` vs `agents/audio_agent.py:L268`
- **Confirmed Root Cause:** `SoundManager.play_sound()` uses synchronous `sd.play()` / `sd.wait()` on the default output device, while `AudioAgent.speak()` opens `sd.RawOutputStream(latency='low')`. When thinking sound loops overlapped with early TTS streaming, both threads concurrently opened the PortAudio output device. On Windows WASAPI and MME hosts, concurrent device access causes `PortAudioError: Device unavailable` or corrupt audio buffers.

---

## 3. Implementation Details & Changed Files List

### Changed Files
1. [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py)
   - Initialized `self._last_tts_progress_time: float = 0.0`.
   - Updated `_last_tts_progress_time = time.time()` on every written audio chunk in `speak()` and upon queue popping in `_tts_worker_loop()`.
   - Rewrote `wait_for_tts()` to measure true elapsed inactivity (`time.time() - self._last_tts_progress_time > stall_timeout`) and call `self.interrupt_tts()` to terminate the process and clear the queue on timeout.
   - Reaped terminated Piper subprocess in `speak()` `finally:` block with bounded `wait(timeout=0.2)` to eliminate dangling process handles.
   - Added static method `_resample_for_wakeword(audio_data, target_chunk_size=1280)` using `scipy.signal.resample` with amplitude clipping `[-32768, 32767]` and int16 casting. Kept 16kHz native rate as direct passthrough with zero resampling overhead.
   - Updated `record_voice_adaptive()` with `interrupt_check: Optional[Callable[[], bool]] = None` (falling back to `self._external_interrupt_check`). Added loop-level and callback-level interruption detection, returning `None` immediately and guaranteeing stream cleanup in `finally:`.
   - Added `audio_output_lock: Optional[threading.Lock] = None` to `AudioAgent.__init__`, resolving to `sound_manager.audio_lock` or `core.state_manager.AUDIO_OUTPUT_LOCK`.
   - Wrapped `AudioAgent.speak()` output stream in `with self.audio_output_lock:` and invoked `self.sound_manager.stop_thinking_sound_loop()`.

2. [`core/state_manager.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py)
   - Created module-level `AUDIO_OUTPUT_LOCK = threading.Lock()`.
   - Added `audio_lock` parameter to `SoundManager.__init__` defaulting to `AUDIO_OUTPUT_LOCK`.
   - Wrapped `sd.play(audio, playback_rate)` and `sd.wait()` in `SoundManager.play_sound()` with `with self.audio_lock:`.
   - Enhanced `SoundManager.stop_thinking_sound_loop()` to accept `timeout=0.5` and join the background thread safely without deadlocking.

3. [`agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py)
   - Updated `ARISVoiceAssistant.record_voice_adaptive()` wrapper to accept `interrupt_check=None` and forward `check = interrupt_check or self.interrupted.is_set`.

4. [`scratch/test_voice_lifecycle_fixes.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_voice_lifecycle_fixes.py)
   - Created comprehensive, hermetic unit tests covering all four substages with zero hardware dependency.

---

## 4. Substage Automated Test Results

Test execution command:
```powershell
.\venv\Scripts\python.exe -m unittest scratch/test_voice_lifecycle_fixes.py
```

### Substage 1: TTS Stall Timeout (`TestSubstage1TTSStallTimeout`)
- `test_wait_for_tts_returns_immediately_when_idle`: PASS
- `test_normal_tts_completion_succeeds`: PASS
- `test_stalled_tts_aborts_within_timeout`: PASS (aborted in 0.16s under stall timeout 0.15s, called `interrupt_tts()`)
- `test_cleanup_after_timeout_leaves_recoverable_state`: PASS (queue cleared, subsequent TTS succeeds)

### Substage 2: OpenWakeWord Resampling (`TestSubstage2WakeWordResampling`)
- `test_resample_16khz_native_passthrough`: PASS (1280 samples preserved with exact equality)
- `test_resample_48khz_to_16khz`: PASS (3840 -> 1280 samples, correct frequency tone preserved)
- `test_resample_44_1khz_to_16khz`: PASS (3528 -> 1280 samples, int16 dtype preserved)
- `test_resample_empty_and_none_input`: PASS (safe empty int16 ndarray returned, zero crash)

### Substage 3: Adaptive Recording Interruption (`TestSubstage3AdaptiveRecordingInterruption`)
- `test_normal_speech_and_trailing_silence`: PASS (completes normally after speech and trailing silence)
- `test_cancellation_during_trailing_silence`: PASS (returns `None` immediately, stops and closes stream)
- `test_cancellation_pre_speech`: PASS (returns `None` immediately before speech onset)
- `test_stream_exception_cleanup`: PASS (catches stream failure safely, releases stream, returns `None`)

### Substage 4: Audio Output Coordination (`TestSubstage4AudioOutputCoordination`)
- `test_serialized_concurrency_sound_and_tts`: PASS (concurrent threads running `play_sound` and `speak` achieve `max_concurrent_playback_sections = 1`, zero overlap)
- `test_lock_release_on_play_sound_exception`: PASS (device error in `play_sound` leaves lock unlocked)
- `test_lock_release_on_tts_exception`: PASS (stream error in `speak` leaves lock unlocked)
- `test_thinking_sound_loop_stopped_before_tts`: PASS (`stop_thinking_sound_loop()` invoked prior to speech stream)

**Substage Suite Total:** 16 tests run, 16 passed, 0 failures, 0 errors in 0.990s.

---

## 5. Full Regression Suite Results

All five required existing test suites were executed without modification:

| Test Suite | Command | Tests Run | Passed | Failed | Errors | Skipped | Time |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Whisper Vocabulary Hint | `.\venv\Scripts\python.exe -m unittest scratch/test_whisper_vocabulary_hint.py` | 23 | 23 | 0 | 0 | 0 | 1.538s |
| Search Relevance Gate | `.\venv\Scripts\python.exe -m unittest scratch/test_search_relevance_gate.py` | 25 | 25 | 0 | 0 | 0 | 0.215s |
| Live Information Grounding | `.\venv\Scripts\python.exe -m unittest scratch/test_live_information_grounding.py` | 22 | 22 | 0 | 0 | 0 | 0.092s |
| Memory Commands | `.\venv\Scripts\python.exe -m unittest scratch/test_memory_commands.py` | 17 | 17 | 0 | 0 | 0 | 0.418s |
| Fact Extraction | `.\venv\Scripts\python.exe -m unittest scratch/test_fact_extraction.py` | 43 | 43 | 0 | 0 | 0 | 1.254s |
| **Combined Regression Total** | — | **130** | **130** | **0** | **0** | **0** | **3.517s** |

---

## 6. Diff Review & Verification

- `git diff --check`: Clean (no whitespace issues or trailing spaces).
- Changes in `agents/audio_agent.py`:
  - 14 lines added in constructor/attributes for `_last_tts_progress_time` and `audio_output_lock`.
  - 12 lines updated in `speak()` and `_tts_worker_loop()` for timestamp tracking and subprocess handle reaping.
  - 28 lines modified in `wait_for_tts()` for genuine progress stall detection and cleanup.
  - 16 lines added in static method `_resample_for_wakeword()`.
  - 4 lines in `_listen_loop()` replacing index slicing with `_resample_for_wakeword()`.
  - 32 lines in `record_voice_adaptive()` for cooperative interruption check and safe stream cleanup.
- Changes in `core/state_manager.py`:
  - 7 lines added for `AUDIO_OUTPUT_LOCK` and `SoundManager.audio_lock`.
  - 15 lines in `SoundManager.play_sound()` wrapped in `with self.audio_lock:`.
  - 5 lines in `SoundManager.stop_thinking_sound_loop()` for thread joining with timeout.
- Changes in `agent.py`:
  - 3 lines in `ARISVoiceAssistant.record_voice_adaptive()` forwarding `interrupt_check`.

---

## 7. Unresolved Risks & Known Constraints

1. **Physical Soundcard Hardware Driver Scheduling:** Automated tests verify PortAudio serialization via deterministic mock contexts. On physical Windows machines with multi-channel audio cards or aggressive OEM driver enhancements (e.g. Realtek Audio Console / Waves MaxxAudio), rapid audio device open/close operations require ~50ms hardware settling time.
2. **Acoustic Speaker-to-Mic Echo:** If speaker volume is high and the physical microphone is in close proximity, wake-word self-activation remains possible immediately following TTS playback until acoustic echo cancellation (AEC) or software post-TTS quiet guards are implemented.
3. **No Full ARIS or Physical Mic Tests Performed:** In strict compliance with instructions, automated tests were executed using isolated mocks and synthetic buffers. Live microphone interactions were not performed.

---

## 8. Confirmation of System Preservation

- `TRACKER.md` was preserved strictly unmodified.
- No git staging, stash, reset, restore, commit, or push operations were conducted.
- Pre-existing reports, fixtures, experiment outputs, and persistent memory remain untouched.
- Default VAD threshold remains `0.70` and configuration validation remains active.
- Vocabulary hint remains unchanged.
- Zero external dependencies were added or upgraded.

---

Stage 1.6B complete. Automated results and diff await operator review. No live ARIS verification performed.
