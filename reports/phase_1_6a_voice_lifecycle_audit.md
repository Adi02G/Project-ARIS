# Stage 1.6A: End-to-End Voice Interaction Lifecycle Audit (READ-ONLY)

**Date:** 2026-10-21  
**Author:** ARIS Architecture & AI Engineering  
**Status:** Completed (READ-ONLY AUDIT)  
**Scope:** Comprehensive architectural and runtime audit of the end-to-end voice lifecycle across `agent.py`, `agents/audio_agent.py`, `core/orchestrator.py`, and `core/state_manager.py`.  

---

## 1. Executive Summary

Stage 1.6A conducts a deep, read-only audit of ARIS's complete voice interaction lifecycle following the successful Stage 1.5 STT vocabulary hinting, VAD threshold tuning, and configuration safety validation.

The audit traced the complete execution path:
$$\text{Wake-Word/PTT} \longrightarrow \text{Microphone Capture} \longrightarrow \text{Whisper STT} \longrightarrow \text{Intent Routing} \longrightarrow \text{LLM/Tool Dispatch} \longrightarrow \text{Piper TTS} \longrightarrow \text{Idle Return}$$

### Key Audit Findings:
1. **Critical Defect in TTS Stall Timeout:** In [`agents/audio_agent.py:L380-384`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L380-L384), `wait_for_tts()` contains a logic error where `last_progress` is continuously refreshed whenever `tts_active` is set. If the Piper subprocess freezes or sounddevice `stream.write()` hangs, the 10.0s stall timeout will **never trigger**, causing an indefinite thread hang.
2. **Audio Decimation Aliasing in Wake-Word Detection:** In [`agents/audio_agent.py:L749-753`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L749-L753), input audio on standard 44.1kHz or 48kHz hardware is downsampled to OpenWakeWord's required 16kHz via raw integer index slicing (`indices = np.arange(...)[:target_chunk_size].astype(int)`) rather than low-pass decimation, causing spectral aliasing and reduced wake sensitivity.
3. **Missing Cancellation Hook in Adaptive Recording:** While Push-to-Talk (PTT) and TTS playback support external interruption via `interrupted.is_set`, [`record_voice_adaptive()`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L411-L506) does not check `self.interrupted.is_set()` inside its PortAudio callback loop. If a user triggers an interrupt or presses PTT during adaptive silence detection, the recording thread cannot abort early and must wait for trailing silence or timeout.
4. **PortAudio Stream Contention & SoundManager Playback:** Sound effects (`SoundManager.play_sound()`) and background thinking loops use synchronous `sd.play()` / `sd.wait()` on the output device. If Piper TTS begins playing while a thinking sound is finishing, PortAudio device contention or sample rate mismatch (`48000Hz` vs `22050Hz`) can trigger output stream initialization failures.
5. **Robust State Recovery on Empty Transcription:** When Faster-Whisper returns empty text (`""`), the pipeline cleanly transitions to `BotStates.IDLE` ("Transcription empty.") at [`agent.py:L489-491`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L489-L491), bypassing orchestrator and TTS without state corruption.

---

## 2. End-to-End Voice Lifecycle & State Transition Diagram

```mermaid
stateDiagram-v2
    [*] --> WARMUP: Application Launch (agent.py)
    WARMUP --> IDLE: Models Loaded, Greeting Played

    state "Phase 1: Detection & Trigger" as P1 {
        IDLE --> DETECTING: wait_for_wake_word()
        DETECTING --> WAKE_TRIGGERED: OpenWakeWord Score > 0.5
        DETECTING --> PTT_TRIGGERED: PTT Event Set (HotKey)
    }

    state "Phase 2: Audio Acquisition" as P2 {
        WAKE_TRIGGERED --> RECORDING_ADAPTIVE: record_voice_adaptive()
        PTT_TRIGGERED --> RECORDING_PTT: record_voice_ptt()
        RECORDING_ADAPTIVE --> AUDIO_SAVED: Silence Detected / Pre-speech Timeout
        RECORDING_PTT --> AUDIO_SAVED: PTT Key Released
        AUDIO_SAVED --> NORMALIZATION: save_audio_buffer() (Gain Boost & Clip)
    }

    state "Phase 3: Transcription (STT)" as P3 {
        NORMALIZATION --> TRANSCRIBING: audio_agent.transcribe(input.wav)
        TRANSCRIBING --> EMPTY_TEXT: VAD Filter Drops All Chunks
        TRANSCRIBING --> VALID_TEXT: Faster-Whisper Decodes Tokens
    }

    EMPTY_TEXT --> IDLE: set_state(IDLE, "Transcription empty.")

    state "Phase 4: Reasoning & Orchestration" as P4 {
        VALID_TEXT --> INTENT_ROUTING: IntentRouter.classify()
        INTENT_ROUTING --> TOOL_EXECUTION: LIVE_INFO / WEB_SEARCH / MEDIA
        INTENT_ROUTING --> LOCAL_LLM: GENERAL_LOCAL_QUERY / MEMORY
        TOOL_EXECUTION --> RESPONSE_SYNTHESIS: LLM Chat Evidence Synthesis
        LOCAL_LLM --> RESPONSE_SYNTHESIS: Direct LLM Chat Generation
    }

    state "Phase 5: Speech Playback (TTS)" as P5 {
        RESPONSE_SYNTHESIS --> TTS_ENQUEUE: _speak_and_record() -> enqueue_tts()
        TTS_ENQUEUE --> PIPER_STREAMING: _tts_worker_loop() -> speak()
        PIPER_STREAMING --> SOUNDDEVICE_OUTPUT: sd.RawOutputStream.write()
        SOUNDDEVICE_OUTPUT --> TTS_WAIT: agent.wait_for_tts()
    }

    TTS_WAIT --> IDLE: Playback Complete -> set_state(IDLE, "ARIS ready")
```

---

## 3. Detailed Audit by Subsystem & File/Line Citations

### 3.1 Wake-Word Detection & Listening Transition
- **Implementation:** [`agents/audio_agent.py:L669-761`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L669-L761) (`wait_for_wake_word` and `_listen_loop`).
- **Mechanism:**
  - Resets OpenWakeWord state buffer (`self.oww_model.reset()`).
  - Checks `self.is_tts_busy()` and blocks until pending speech completes.
  - Queries input device sample rate via `get_input_samplerate()`.
  - Opens `sd.InputStream` with chunk size of 1280 samples (at 16kHz) or scaled chunk size.
  - Loops on `stream.read(read_size)`, decodes 16-bit PCM, runs `oww_model.predict()`, checks scores.
  - When score exceeds `wake_word_threshold` (0.5), resets model and returns `"WAKE"`.
- **Identified Defect (Confirmed from Code):**
  - **Decimation Aliasing:** Lines 749–753:
    ```python
    if use_resampling:
        step = len(audio_data) / target_chunk_size
        indices = np.arange(0, len(audio_data), step)[:target_chunk_size].astype(int)
        audio_data = audio_data[indices]
    ```
    On 48kHz or 44.1kHz audio hardware, this performs nearest-neighbor sub-sampling with zero anti-aliasing low-pass filtering. High-frequency acoustic energy folds into the 0–8kHz speech band, reducing wake word recognition accuracy.
  - **PortAudio Ring Buffer Overflow:** Lines 739–742:
    `data, overflow = stream.read(read_size)`. If the OS audio callback thread or ONNX inference blocks for >80ms, PortAudio flags an input overflow (`!`).

### 3.2 Push-to-Talk (PTT) Synchronization
- **Implementation:** [`agent.py:L327-348`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L327-L348) (`handle_ptt_toggle`) and [`agents/audio_agent.py:L507-545`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L507-L545) (`record_voice_ptt`).
- **Mechanism:**
  - PTT toggle is triggered by hotkey or UI button. Debounced with a 300ms threshold (`current_time - self.last_ptt_time < 0.3`).
  - Sets `self.recording_active` and `self.ptt_event`.
  - If speech is active, immediately halts TTS via `self.audio_agent.interrupt_tts()`.
  - In `wait_for_wake_word`, `ptt_event.is_set()` raises `StopIteration("PTT")` to break the wake listener.
  - `record_voice_ptt` records into memory until `recording_active.is_set()` becomes `False`.
- **Identified Risks:**
  - **Rapid Click Glitch (Demonstrated Edge Case):** If the user taps PTT twice within <300ms, the second click is discarded by debounce logic, leaving `recording_active` set indefinitely until a third click. If released immediately after 300ms before speech occurs, an empty buffer is saved, cleanly falling back to "Heard nothing." at [`agent.py:L477`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py#L477).

### 3.3 Microphone Capture & Audio-Buffer Ownership
- **Implementation:** [`agents/audio_agent.py:L411-506`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L411-L506) (`record_voice_adaptive`) and [`L546-573`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L546-L573) (`save_audio_buffer`).
- **Mechanism:**
  - Calibrates dynamic noise floor over the first 300ms (chunks 1–6).
  - Two-stage state machine: (1) Waiting for onset (`pre_speech_timeout = 6.0s`), (2) Recording speech and monitoring for trailing silence (`silence_duration = 1.8s`, `min_speech_duration = 0.4s`).
  - In `save_audio_buffer`: Concatenates chunks, applies `np.nan_to_num`, normalizes gain if peak < 0.35 (`boost = min(0.70 / peak, 8.0)`), and writes to `"input.wav"`.
- **Identified Defect (Confirmed from Code):**
  - **Uninterruptible Recording State:** `record_voice_adaptive` has no parameter or callback checking `interrupted.is_set()`. If a user speaks and then changes their mind or taps an interrupt button during silence trailing (1.8s), the recording cannot be cancelled early; it must run until the trailing silence timer expires.
  - **Gain Amplification of Room Noise Floor:** Confirmed in Stage 1.5F audit: For silent audio buffers with peak < 0.35, the 8.0x gain boost elevates background hiss into audible noise, previously provoking hallucinations prior to Stage 1.5G's VAD hardening.

### 3.4 Faster-Whisper Transcription Integration
- **Implementation:** [`agents/audio_agent.py:L578-630`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L578-L630).
- **Mechanism:**
  - Uses `tiny.en` on CPU (`int8`), cached in `self._whisper_model`.
  - Explicit transcription parameters:
    - `condition_on_previous_text=False` (prevents cross-turn token looping).
    - `vad_filter=True` with `vad_parameters={"threshold": self.vad_threshold}` (default 0.70).
    - `initial_prompt=self.initial_prompt` (Stage 1.5D domain vocabulary hint).
  - Segment joining: `" ".join(seg.text for seg in segments).strip()`.
- **Identified Risk (Hypothesis / Edge Case):**
  - **Long Utterance Boundary:** While single sentences decode in 0.25–0.30s, utterances exceeding 30 seconds rely on Faster-Whisper's internal windowing. If `max_record_time = 45.0s` is reached, CPU decoding latency will scale linearly (~1.5–2.0s on desktop; ~5–8s on Raspberry Pi 5).

### 3.5 Intent Classification & Orchestrator Handoff
- **Implementation:** [`core/orchestrator.py:L890-1050`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py#L890-L1050) (`handle_request`).
- **Mechanism:**
  - Intent classification via `IntentRouter.classify()`.
  - Deterministic fast-path routing for `LIVE_INFORMATION`, `WEB_SEARCH`, `MEMORY_REQUEST`, `SYSTEM_COMMAND`.
  - Search results are validated through the Stage 1.2 `check_search_relevance()` gate before LLM evidence synthesis.
  - Spoken text is cleaned by `_clean_for_speech()` before TTS handoff.
- **Identified Safety & Stability:**
  - Zero raw JSON, URLs, or markdown syntax reach Piper TTS.
  - Irrelevant or unverified search results trigger deterministic fallback ("I searched, but I could not verify that information from the results.") rather than hallucinated responses.

### 3.6 Piper TTS Playback, Completion, and Resource Release
- **Implementation:** [`agents/audio_agent.py:L225-329`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L225-L329) (`speak`), [`L341-406`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L341-L406) (worker thread and queue), and [`L365-387`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L365-L387) (`wait_for_tts`).
- **Mechanism:**
  - Sentences are enqueued to `self.tts_queue` protected by `self.tts_queue_lock`.
  - Consumer thread pops sentences, sets `self.tts_active`, calls `speak()`.
  - `speak()` pipes clean text to `./piper/piper.exe` raw PCM output, streaming chunks into `sd.RawOutputStream(latency='low', blocksize=2048)`.
  - `agent.py:L564` calls `wait_for_tts()` which blocks until `tts_queue` is empty and `tts_active` is cleared.
- **Identified Defect (Confirmed from Code):**
  - **Infinite Wait on TTS Worker Freeze:** Lines 380–384:
    ```python
    # If TTS is actively speaking, refresh progress timer
    if self.tts_active.is_set():
        last_progress = time.time()
    elif time.time() - last_progress > stall_timeout:
        print("[AUDIO_AGENT WARNING] TTS wait stalled (inactivity timeout).", flush=True)
        break
    ```
    If `self.speak()` hangs inside `stdout.read()` or sounddevice `stream.write()` (e.g., audio endpoint locked by Windows or Piper process hung), `tts_active.is_set()` remains `True`. `last_progress` is continuously reset to `time.time()`, and the `elif` branch is **never evaluated**. The stall timeout fails to protect the main thread from deadlocking.

### 3.7 Sound Feedback & Audio-Device Reopening
- **Implementation:** [`core/state_manager.py:L30-123`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py#L30-L123) (`SoundManager`).
- **Mechanism:**
  - Plays short sound effects (`greeting`, `ack`, `thinking`, `error`).
  - Uses `sd.play(audio, playback_rate)` and `sd.wait()`.
- **Identified Defect (Confirmed from Code / Race Condition):**
  - **Audio Device Contention:** When thinking sound loop is active, it invokes `sd.play()` and `sd.wait()`.
  - While `_speak_and_record` calls `self.state_manager.sound_manager.stop_thinking_sound_loop()` at [`orchestrator.py:L1340`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py#L1340), `stop_thinking_sound_loop()` only clears an event flag.
  - If a 1-second thinking sound is actively in `sd.wait()`, the sound loop thread continues holding the output device.
  - Simultaneously, the TTS worker pops the text from the queue and opens `sd.RawOutputStream(...)`. On certain PortAudio host APIs (e.g. MME or exclusive WASAPI), two concurrent streams fail with `PortAudioError: Device unavailable`.

---

## 4. Defect Classification: Confirmed vs. Demonstrated vs. Hypotheses

| Defect / Reliability Risk | Source Location | Classification | Evidence / Rationale |
| :--- | :--- | :--- | :--- |
| **TTS Stall Timeout Bypass** | [`audio_agent.py:L380-384`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L380-L384) | **Confirmed from Code** | `elif` logic prevents stall timeout from ever triggering while `tts_active` is set. |
| **Wake-Word Aliasing Resampling** | [`audio_agent.py:L749-753`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L749-L753) | **Confirmed from Code** | Sub-sampling using raw slice indices without anti-aliasing filter causes spectral foldover on 44.1k/48k devices. |
| **PortAudio Callback Heap Allocations** | [`audio_agent.py:L451-453`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L451-L453) | **Confirmed from Code** | Allocating memory (`buffer.append(chunk.copy())`) in real-time callback risks PortAudio stream overflow under GC pause. |
| **PortAudio Input Buffer Overflow (`!`)** | [`audio_agent.py:L740-741`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L740-L741) | **Demonstrated by Logs** | Historical logs show `!` printed during wake listening when ONNX inference latency exceeded 80ms chunk interval. |
| **Uninterruptible Adaptive Recording** | [`audio_agent.py:L485-503`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L485-L503) | **Confirmed from Code** | Main recording loop does not monitor `interrupted.is_set()`; cannot abort during trailing silence. |
| **Concurrent Audio Device Collision** | [`state_manager.py:L75-76`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py#L75-L76) vs [`audio_agent.py:L267`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L267) | **Hypothesis (Requires Runtime Test)** | Synchronous `sd.play()` in thinking thread overlapping with Piper `sd.RawOutputStream` opening. |
| **Acoustic Self-Activation (TTS Echo)** | Wake listener vs Microphone | **Hypothesis (Requires Runtime Test)** | If physical speaker output bleeds into mic before stream closes, wake-word model could self-trigger. |

---

## 5. Test Coverage Assessment & Gap Analysis

Review of existing test suites across the 7 required evaluation dimensions:

| Dimension # | Test Scenario / Requirement | Current Codebase Coverage | Gap Status | Human Mic Required? |
| :--- | :--- | :--- | :--- | :--- |
| **1** | At least five consecutive voice turns | `test_stage_1_5j_smoke.py` ran 2 consecutive cycles. `test_live_voice_media_cycles.py` ran 4 cycles. | **Partial Gap:** No continuous automated test runs 5 full cycles through the live listening loop. | **Yes** (or synthetic virtual audio injection). |
| **2** | Wake-word detection after TTS finishes | `wait_for_wake_word` guards on `is_tts_busy()`. | **Gap:** No automated test asserts wake word sensitivity immediately upon TTS completion. | **Yes** (to test acoustic echo rejection). |
| **3** | TTS failure or timeout recovery | `speak()` returns `False` on exception; stall timeout exists. | **Defect & Gap:** Stall timeout is broken in code; mid-stream Piper crash has no mock test. | **No** (Mock unit test sufficient). |
| **4** | Transcription returning empty text | Fully covered in `test_whisper_vocabulary_hint.py` and Stage 1.5J offline results (`cat1_cm_2`, `cat4`). | **Complete:** Returns `""`, cleanly transitions to IDLE with zero crash. | **No**. |
| **5** | Microphone buffer overflow / device error | `_listen_loop` catches `overflow` flag; `record_voice_adaptive` catches PortAudio exceptions. | **Gap:** No automated test simulates PortAudio device disconnection mid-recording. | **No** (Mock device test sufficient). |
| **6** | Interruption / PTT cancellation | `handle_speaking_interrupt` cancels active TTS. | **Partial Gap:** Adaptive recording loop does not check interruption. | **Yes** (to test live user interrupt timing). |
| **7** | Repeated turns without stale audio | `condition_on_previous_text=False` and `oww_model.reset()` prevent state bleed. Verified in 1.5J. | **Complete:** Clean state reset across turns verified. | **No**. |

---

## 6. Prioritized Remediation Plan

### Priority 1: Fix TTS Inactivity Stall Timeout Logic
- **Target File:** [`agents/audio_agent.py:L365-387`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L365-L387)
- **Action:** Decouple `last_progress` from `tts_active.is_set()`. Update `last_progress` inside `speak()` whenever a chunk of audio is *actually written* to `sd.RawOutputStream`. If no chunk is written for > `stall_timeout`, trigger timeout, terminate Piper, clear queue, and break.

### Priority 2: Anti-Aliasing Resampling for OpenWakeWord
- **Target File:** [`agents/audio_agent.py:L749-753`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L749-L753)
- **Action:** Replace integer index sub-sampling with `scipy.signal.resample_poly` or standard decimation filtering to eliminate spectral foldover distortion on 44.1k/48k devices.

### Priority 3: Add Interruption Check to Adaptive Recording Loop
- **Target File:** [`agents/audio_agent.py:L485-503`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L485-L503)
- **Action:** Pass an `interrupt_check` callable to `record_voice_adaptive()` and check it inside `while not recording_done`. If interrupted, stop PortAudio stream immediately and return `None`.

### Priority 4: Thinking Sound & TTS Device Mutex
- **Target File:** [`core/state_manager.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py) & [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py)
- **Action:** Explicitly wait for `thinking_thread` to join before opening `sd.RawOutputStream` in `speak()`, preventing concurrent PortAudio output stream collisions.

---

## 7. Acceptance Criteria for Stage 1.6B Implementation

1. **Stall Timeout Unit Test:** Mock a hung `speak()` call and verify `wait_for_tts(stall_timeout=1.0)` breaks cleanly within 1.2s and terminates the subprocess.
2. **Resampling Quality Test:** Verify that 48kHz audio fed into `wait_for_wake_word` preserves signal spectral integrity without aliasing artifacts.
3. **Adaptive Interruption Test:** Verify that setting `interrupted.set()` during `record_voice_adaptive()` halts recording within 100ms.
4. **5-Turn Automated Regression:** Execute an automated script completing 5 consecutive voice cycles with zero memory leakage, zero leftover processes, and clean returns to IDLE.

---

No production changes made. Awaiting operator review and explicit approval.
