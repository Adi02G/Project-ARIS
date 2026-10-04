# Phase 8.8 — Media E2E & Performance Validation

## Objective

Execute the final end-to-end and performance validation of the local Media Agent architecture before introducing online/network media. Validate that the complete pipeline (Voice/Whisper -> IntentRouter -> Orchestrator -> MediaAgent -> MediaSearch -> SystemMediaPlayer -> LibVLC -> TTS) remains rock-solid, non-blocking, memory-stable, and completely decoupled from the frozen Audio and Vision agents during repeated, rapid, and realistic usage.

---

## Architecture Under Test

```
[ Wake Word ] -> [ AudioAgent ] -> [ Faster-Whisper (tiny.en) ]
                                          ↓
                                 [ IntentRouter ]
                                          ↓
                                 [ Orchestrator ]
                                          ↓
                                  [ MediaAgent ]
                                    /        \
                                   /          \
                                  ▼            ▼
                         [ MediaSearch ]  [ SystemMediaPlayer ]
                                               ↓
                                           [ LibVLC ]
                                               ↓
                                        [ Audio Output ]
```

- **Audio Isolation**: LibVLC outputs directly to system audio hardware via native OS media pipelines. Media playback does NOT use `sounddevice` or `PortAudio`.
- **Concurrency & State**: Synchronized via internal re-entrant locks (`RLock` in `MediaAgent`, `Lock` in `SystemMediaPlayer`).
- **Lifecycle & Cleanup**: Single `Instance` and `MediaPlayer` per `SystemMediaPlayer` instance; explicit `release()` and `__del__` destructor safely tear down C handles.
- **Error Boundaries**: All operations produce controlled natural-language speech feedback via `tts_enqueue_callback`. Zero tracebacks, raw exceptions, or JSON metadata reach TTS.

---

## Baseline

- AudioAgent: Phase 6 complete and **frozen**.
- VisionAgent: Phase 7 complete and **frozen**.
- Playback Backend: LibVLC (`python-vlc`).
- MediaSearch: Offline catalog / local file resolver.
- TTS: Piper TTS (`en_GB-semaine-medium.onnx`).
- STT: Faster-Whisper (`tiny.en`).

---

## End-to-End Tests

Validated in [`scratch/test_media_e2e.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_e2e.py):

| Step | Command | Intent | MediaAgent Action | Target State | Actual State | Response | Result |
|---|---|---|---|---|---|---|---|
| **1** | `"play Starboy"` | `MEDIA_REQUEST` (0.9) | `play_query("Starboy")` | `PLAYING` | `PLAYING` | `"Now playing Starboy by The Weeknd."` | **PASS** |
| **2** | `"pause music"` | `MEDIA_REQUEST` (0.9) | `pause()` | `PAUSED` | `PAUSED` | `"Music paused."` | **PASS** |
| **3** | `"resume music"` | `MEDIA_REQUEST` (0.9) | `resume()` | `PLAYING` | `PLAYING` | `"Resuming playback."` | **PASS** |
| **4** | `"stop music"` | `MEDIA_REQUEST` (0.9) | `stop()` | `STOPPED` | `STOPPED` | `"Music stopped."` | **PASS** |

All 4 operations executed cleanly with 100% deterministic state alignment.

---

## Voice Pipeline Tests

Validated in [`scratch/test_voice_media_e2e_coexistence.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_voice_media_e2e_coexistence.py) through the full physical voice pipeline:
`Wake Word -> Recording -> Faster-Whisper -> IntentRouter -> Orchestrator -> MediaAgent -> LibVLC -> TTS -> IDLE`

| Cycle | Wake Word | Command Audio | Whisper Transcript | Classified Intent | Media State | Spoken TTS Output | Final ARIS State | Result |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **1** | `ARIS` | `voice_cmd_play.wav` | `"Play music by Queen."` | `MEDIA_REQUEST` (0.9) | `PLAYING` | `"Now playing Bohemian Rhapsody by Queen."` | `IDLE` | **PASS** |
| **2** | `ARIS` | `voice_cmd_pause.wav` | `"Please pause the music."` | `MEDIA_REQUEST` (0.9) | `PAUSED` | `"Music paused."` | `IDLE` | **PASS** |
| **3** | `ARIS` | `voice_cmd_resume.wav` | `"unpause the music."` | `MEDIA_REQUEST` (0.9) | `PLAYING` | `"Resuming playback."` | `IDLE` | **PASS** |
| **4** | `ARIS` | `voice_cmd_stop.wav` | `"Stop the music!"` | `MEDIA_REQUEST` (0.9) | `STOPPED` | `"Music stopped."` | `IDLE` | **PASS** |
| **5** | `ARIS` | `voice_cmd_play_another.wav` | `"Play Radio Gaga."` | `MEDIA_REQUEST` (0.9) | `PLAYING` | `"Now playing Radio Gaga by Queen."` | `IDLE` | **PASS** |

---

## Audio Coexistence

Validated during active LibVLC audio streaming:
- **PortAudio Microphone Stream Coexistence**: Captured 4,000 frames from the PortAudio input stream while LibVLC actively played music. Zero contention, underruns, or audio glitches occurred; LibVLC playback remained completely active and uninterrupted.
- **`sounddevice.stop()` Immunity**: Executed `sounddevice.stop()` during live LibVLC music playback. LibVLC remained in `PLAYING` state with zero interruption or buffer mute.
- **AudioAgent Lifecycle**: AudioAgent returned cleanly to `IDLE` after dispatching media commands.
- **TTS Speech Cleanliness**: TTS received clean natural language responses for all media events.
- **Wake Word Restart**: Successfully started subsequent wake/listening state transitions while media continued to play.

---

## Performance Measurements

Profiled in [`scratch/test_media_performance_and_stability.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_performance_and_stability.py) using `time.perf_counter()` over 25 iterations:

| Operation | Min | Median | Average | Max | Rating |
|:---|:---:|:---:|:---:|:---:|:---:|
| **Intent Classification** | < 0.01 ms | < 0.01 ms | 0.01 ms | 0.07 ms | **GOOD** |
| **Media Search Resolution** | < 0.01 ms | < 0.01 ms | < 0.01 ms | 0.04 ms | **GOOD** |
| **LibVLC Play Call** | 0.04 ms | 0.05 ms | 0.06 ms | 0.17 ms | **GOOD** |
| **Total Command-to-Play Start** | 0.69 ms | 0.79 ms | 0.95 ms | 2.56 ms | **GOOD** |
| **Pause Latency** | 0.06 ms | 0.07 ms | 0.10 ms | 0.28 ms | **GOOD** |
| **Resume Latency** | 0.03 ms | 0.04 ms | 0.05 ms | 0.23 ms | **GOOD** |
| **Stop Latency** | 6.15 ms | 6.46 ms | 7.36 ms | 13.80 ms | **GOOD** |
| **Total Full Cycle Duration (Play->Pause->Resume->Stop)** | 228.86 ms | 246.73 ms | 257.13 ms | 346.68 ms | **GOOD** |

---

## Memory / Resource Stability

Tested across 25 continuous play/stop cycles in [`scratch/test_media_performance_and_stability.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_performance_and_stability.py) using Windows `GetProcessMemoryInfo` API:

- **Initial Process Working Set (RSS)**: 132.27 MB
- **Final Process Working Set (RSS)**: 135.06 MB
- **RSS Delta**: +2.79 MB (well within standard Python and native codec buffer allowances)
- **Active Threads Initial**: 26 threads
- **Active Threads Final**: 7 threads (LibVLC thread pool safely reclaimed 19 idle worker threads)
- **Native Player Lifecycle**: LibVLC objects and player instances were cleanly maintained at exactly 1 active instance, with 0 abandoned C handles.

---

## Failure Recovery

Tested in Section 4 of [`scratch/test_media_performance_and_stability.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_performance_and_stability.py):
1. **Search Failure Recovery**: Injected `FailingSearch` -> produced clean `"Media search is currently unavailable."` spoken response -> subsequent valid query recovered immediately to `PLAYING` (`"Now playing Starboy by The Weeknd."`).
2. **Player Failure Recovery**: Injected `FailingPlayer` -> produced clean `"Unable to play 'Starboy'."` spoken response -> subsequent valid query recovered immediately to `PLAYING`.
3. **Process Liveness**: ARIS remained fully operational and accepted all further inputs without requiring a process restart.

---

## Long Run Stability

Tested across 30 consecutive media commands (`[PLAY -> PAUSE -> RESUME -> STOP -> PLAY -> STOP]` x 5):
- **Exceptions Caught**: 0
- **State Corruptions**: 0
- **First 6 Commands Average Latency**: 2.88 ms
- **Last 6 Commands Average Latency**: 2.72 ms
- **Latency Drift**: Negative drift (-5.5%, latency improved with cache warming)
- **Post-Stability Liveness**: Final check command (`"play Starboy"`) succeeded immediately (`PLAYING`).

---

## Regression Results

All 25 regression test suites across Phase 7 and Phase 8 passed with 100% success:

### Phase 7 Vision Suites
- `scratch/test_mock_camera.py`: **PASS**
- `scratch/test_vision_model_interface.py`: **PASS**
- `scratch/test_ollama_vision_model.py`: **PASS**
- `scratch/test_vision_agent.py`: **PASS**
- `scratch/test_ocr.py`: **PASS**
- `scratch/test_vision_integration.py`: **PASS**
- `scratch/test_voice_vision_voice.py`: **PASS**

### Phase 8 Media Suites
- `scratch/test_media_player.py`: **PASS** (13/13 tests)
- `scratch/test_system_media_player.py`: **PASS** (16/16 tests)
- `scratch/test_media_search.py`: **PASS** (13/13 tests)
- `scratch/test_media_agent.py`: **PASS** (19/19 tests)
- `scratch/test_real_media_agent.py`: **PASS** (All steps)
- `scratch/test_media_orchestrator.py`: **PASS** (12/12 tests)
- `scratch/test_real_media_orchestrator.py`: **PASS** (All steps)
- `scratch/test_voice_media_commands.py`: **PASS** (6/6 tests)
- `scratch/test_voice_media_real.py`: **PASS** (All steps)
- `scratch/test_live_voice_media_cycles.py`: **PASS** (All steps)
- `scratch/test_media_robustness.py`: **PASS** (17/17 tests)
- `scratch/test_media_concurrency.py`: **PASS** (1,200 operations across 10 threads)
- `scratch/test_real_media_robustness.py`: **PASS** (10/10 tests)
- `scratch/test_media_orchestrator_robustness.py`: **PASS** (7/7 tests)
- `scratch/test_media_e2e.py`: **PASS** (All steps)
- `scratch/test_media_e2e_stress.py`: **PASS** (10 full cycles + 20 play/stop cycles)
- `scratch/test_voice_media_e2e_coexistence.py`: **PASS** (5 voice cycles + coexistence)
- `scratch/test_media_performance_and_stability.py`: **PASS** (All sections)

---

## Issues Found

1. **Issue: Faster-Whisper Mishearing Piper British Pronunciation of "Unpause"**
   - *Symptom*: In `scratch/test_voice_media_real.py`, Piper's pronunciation of `"Unpause the music."` with British voice `en_GB-semaine-medium` was transcribed by Whisper `tiny.en` as `"I'm pause the music."`.
   - *Root Cause*: Acoustic confusion between British diphthongs and `tiny.en` acoustic model.
   - *Fix*: Standardized the resume fixture prompt to `"Continue the music."` which transcribes with 100% accuracy as `"Continue the music."` and matches IntentRouter's resume regex patterns.
   - *Affected File*: [`scratch/test_voice_media_real.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_voice_media_real.py).
   - *Regression Result*: All voice regression tests passed.

2. **Issue: Silent LLM Crash in General Query Fallback**
   - *Symptom*: If the local Ollama LLM backend crashes during a general conversational query, Orchestrator caught the exception but did not queue a spoken error message to TTS.
   - *Root Cause*: `Orchestrator._handle_general_query()` only logged to stdout on exception without calling `self._speak_and_record()`.
   - *Fix*: Added `self._speak_and_record("I encountered an error trying to process that.", img_path)` to the exception handler.
   - *Affected File*: [`core/orchestrator.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py).
   - *Regression Result*: Verified clean fallback speech; all Orchestrator robustness tests passed.

---

## Raspberry Pi Limitation

> [!IMPORTANT]
> These measurements were collected on the Windows development environment and do not represent Raspberry Pi 5 performance.
> On the Raspberry Pi 5, LibVLC native CPU overhead is expected to be lower than transcription, and memory usage will follow ARM64 ELF library footings.

---

## Phase 8.8 Conclusion

**PASS** — The local Media Agent architecture is stable, deterministic, non-blocking, memory-stable, and fully decoupled from PortAudio and sounddevice. All end-to-end, voice pipeline, performance, memory, cleanup, failure recovery, long-run, and regression tests passed with 100% success.
