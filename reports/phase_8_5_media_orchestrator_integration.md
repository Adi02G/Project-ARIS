# Phase 8.5 — MediaAgent + Orchestrator Integration

## Objective

Connect the isolated [MediaAgent](file:///d:/Projects%202026/ARIS/be-more-agent/agents/media_agent.py) to the existing ARIS [Orchestrator](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py) so that `MEDIA_REQUEST` intents are handled directly by `MediaAgent` instead of the Phase 8 placeholder. Ensure full playback control (`play_query`, `pause`, `resume`, `stop`), strict audio isolation from the frozen `AudioAgent`, natural language responses to Piper TTS, graceful error handling when media or LibVLC is unavailable, and zero disruption to existing Phase 7 and Phase 8 functionality.

---

## Files Inspected

- [agents/media_agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agents/media_agent.py): Verified `MediaAgent` interface coordination between `MediaSearchInterface` and `MediaPlayerInterface`, return contracts (`MediaAgentResponse`), and control methods (`play_query`, `pause`, `resume`, `stop`).
- [tools/media_player.py](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_player.py): Verified `MediaPlayerInterface`, `MockMediaPlayer`, and `SystemMediaPlayer` utilizing LibVLC backend.
- [tools/media_search.py](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_search.py): Verified `MediaSearchInterface`, `MediaResult`, and `MockMediaSearch`.
- [core/orchestrator.py](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py): Examined dependency injection pattern, intent dispatching, TTS callback flow (`_speak_and_record`), and the Phase 8 placeholder in `_execute_intent`.
- [core/intent_router.py](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py): Inspected deterministic regex rules in `MEDIA_PATTERNS` to see how `"play Starboy"`, `"play Bohemian Rhapsody"`, `"pause"`, `"resume"`, and `"stop"` were classified.
- [agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py): Examined `ARISAgent` initialization lifecycle, component construction, and injection into `Orchestrator`.
- [core/state_manager.py](file:///d:/Projects%202026/ARIS/be-more-agent/core/state_manager.py): Verified system state transitions (`ARISState`).
- Existing test suites:
  - `scratch/test_media_player.py`
  - `scratch/test_system_media_player.py`
  - `scratch/test_media_search.py`
  - `scratch/test_media_agent.py`
  - `scratch/test_orchestrator_pipeline.py`
  - `scratch/test_vision_integration.py`

---

## Files Changed

1. [core/intent_router.py](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py)
   - Updated `MEDIA_PATTERNS` to reliably classify song play queries (`"play Starboy"`, `"play Bohemian Rhapsody"`, `"play Radio Ga Ga"`) while avoiding non-music commands (e.g. `"play with me"`, `"play a game"`).
   - Added regex pattern for standalone control verbs (`"pause"`, `"resume"`, `"stop"`, `"pause music"`, `"resume audio"`, `"stop playback"`).

2. [core/orchestrator.py](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py)
   - Added `media_agent: Optional[MediaAgent] = None` to `Orchestrator.__init__` dependency injection.
   - Replaced Phase 8 placeholder with `self._handle_media_request(text, entity, img_path)`.
   - Implemented `_handle_media_request()` method mapping playback commands (`pause`, `resume`, `stop`, `play`) to `MediaAgent`, formatting clean natural-language responses and forwarding them to `_speak_and_record()`.

3. [agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py)
   - Added lazy/graceful instantiation of `MockMediaSearch`, `SystemMediaPlayer`, and `MediaAgent` inside `ARISAgent.__init__`.
   - Wrapped media initialization in `try...except` block so that missing LibVLC or media initialization failure does not prevent ARIS from starting.
   - Injected `media_agent=self.media_agent` into `Orchestrator`.

---

## Architecture

```
                  Wake Word
                      ↓
                  AudioAgent (PortAudio / sounddevice - FROZEN)
                      ↓
                   Whisper (STT)
                      ↓
                 IntentRouter (Deterministic regex + LLM fallback)
                      ↓ (Intent: MEDIA_REQUEST)
                 Orchestrator
                      ↓ (Dependency Injection)
                  MediaAgent
                 /          \
                ▼            ▼
         MediaSearch      MediaPlayer (LibVLC)
        (Mock/Local)         ↓
                           Speaker (Direct OS/LibVLC audio pipeline)
```

- **Clean Dependency Injection:** `Orchestrator` does not instantiate `MediaAgent` internally; it receives an optional `MediaAgent` instance via constructor injection.
- **Subsystem Decoupling:** `MediaAgent` strictly consumes `MediaSearchInterface` and `MediaPlayerInterface`.
- **Speech Flow Decoupling:** Spoken responses returned by `MediaAgent` (`MediaAgentResponse.message`) are forwarded to `Orchestrator._speak_and_record()` for synthesis via Piper TTS, while underlying music audio plays through LibVLC.

---

## Media Routing

When `IntentRouter` classifies an utterance as `Intent.MEDIA_REQUEST`, `Orchestrator._execute_intent()` delegates to `_handle_media_request(text, entity, img_path)`:

1. **Missing MediaAgent Configuration:**
   If `self.media_agent is None`, returns:
   `"My media system is not currently configured."`
2. **Play Queries:**
   - Strips leading command trigger words (`play`, `start playing`, `put on`) while preserving full song and artist details from the user prompt.
   - Dispatches cleaned query to `self.media_agent.play_query(clean_query)`.
   - Example: `"play Starboy"` -> `play_query("Starboy")` -> `"Now playing Starboy by The Weeknd ft. Daft Punk."`
3. **Natural Text Delivery:**
   - Spoken message is routed through `_speak_and_record()`.
   - No JSON payloads, python dictionaries, or raw internal URLs reach TTS.

---

## Control Routing

Playback controls are identified via regex and lowercased normalized tokens:

- **Pause:** Tokens matching `pause`, `pause music`, `pause playback`, `pause the song` map directly to:
  `self.media_agent.pause()` -> Returns `"Music paused."` or `"No music is currently playing."`
- **Resume:** Tokens matching `resume`, `resume music`, `continue music`, `unpause` map directly to:
  `self.media_agent.resume()` -> Returns `"Resuming playback."` or `"No paused music to resume."`
- **Stop:** Tokens matching `stop`, `stop music`, `stop playback`, `stop the song` map directly to:
  `self.media_agent.stop()` -> Returns `"Music stopped."` or `"No music is currently playing."`

Controls do not require song entity arguments and execute deterministically with sub-millisecond dispatch time.

---

## Error Handling

- **No Search Results Found:**
  When a search query yields no matches, `MediaAgent` returns `MediaAgentResponse(success=False, message="No results found for '<query>'.")`. Orchestrator speaks this message cleanly without raising exceptions.
- **Search Backend Exception:**
  If the search backend encounters an unexpected exception, `MediaAgent` catches it and returns `"Media search is currently unavailable."`
- **Missing or Unplayable Source:**
  If results contain no playable audio source URL, `MediaAgent` returns `"Found results for '<query>', but none had a playable audio stream."`
- **Playback Backend Failure:**
  If LibVLC fails to initialize or media file is corrupted, `MediaAgent` returns `"Unable to play '<track_title>'."`
- **Uninitialized/Missing LibVLC at Boot:**
  In `agent.py`, the `SystemMediaPlayer` initialization is wrapped in a guarded `try...except` block. If `vlc` is missing or fails on non-VLC systems, `self.media_agent` gracefully falls back to `None`, logging a warning while allowing the rest of ARIS (Voice, Vision, Internet, State) to start normally.
- **Unconfigured MediaAgent:**
  If `Orchestrator` receives a `MEDIA_REQUEST` when `media_agent` is `None`, it responds: `"My media system is not currently configured."`

---

## Audio Isolation

Strict isolation between the speech audio subsystem and media playback subsystem is fully preserved:

1. **Zero sounddevice Sharing:**
   `MediaAgent` and `SystemMediaPlayer` do not import or call `sounddevice`.
2. **Zero In-Process PortAudio Conflicts:**
   `AudioAgent` manages PortAudio exclusively for microphone capture and Piper TTS playback. `SystemMediaPlayer` uses native LibVLC audio routing directly to OS audio output.
3. **No Thread/Stream Contamination:**
   Calls to `sounddevice.stop()` (which `AudioAgent` uses during barge-in / TTS cutoff) do not interrupt or corrupt the LibVLC media playback stream.
4. **Clean Decoupling:**
   The only interaction between `AudioAgent` and `MediaAgent` occurs through text passing in `Orchestrator` (User Speech Text -> IntentRouter -> Orchestrator -> MediaAgent -> Response Text -> Piper TTS).

---

## Tests

### Unit Tests: `scratch/test_media_orchestrator.py`

| Test Name | Result | Relevant Output |
|---|---|---|
| TEST 1 & 2: Play request routing (`play Starboy`) | **PASS** | `Intent: MEDIA_REQUEST. Dispatched to play_query(). Output: 'Now playing Starboy by The Weeknd ft. Daft Punk.'` |
| TEST 3: Pause request routing (`pause music`) | **PASS** | `Intent: MEDIA_REQUEST. Called pause(). Output: 'Music paused.'` |
| TEST 4: Resume request routing (`resume music`) | **PASS** | `Intent: MEDIA_REQUEST. Called resume(). Output: 'Resuming playback.'` |
| TEST 5: Stop request routing (`stop music`) | **PASS** | `Intent: MEDIA_REQUEST. Called stop(). Output: 'Music stopped.'` |
| TEST 6: TTS response purity (`play Bohemian Rhapsody`) | **PASS** | `TTS received clean natural text: 'Now playing Bohemian Rhapsody by Queen.' (No JSON, URLs, or dict leaks)` |
| TEST 7 & 8: Complete agent isolation | **PASS** | `VisionAgent invocations: 0, InternetAgent invocations: 0` |
| TEST 9: Audio isolation verification | **PASS** | `Zero sounddevice imports or references in agents/media_agent.py` |
| TEST 10: Nonexistent track error handling | **PASS** | `Clean response: 'No results found for \'NonexistentTrack987654\'.'` |
| TEST 11: Unconfigured MediaAgent fallback | **PASS** | `Clean response: 'My media system is not currently configured.'` |
| TEST 12: Existing non-media routing verification | **PASS** | `'what time is it' classified as SYSTEM_COMMAND, output: 'The current time is 02:43 PM.'` |

### Real Integration Test: `scratch/test_real_media_orchestrator.py`

Tested `Orchestrator` -> `MediaAgent` -> `SystemMediaPlayer` -> native LibVLC using real audio fixture (`sounds/greeting_sounds/online.wav`):

| Step | Operation | Result | Relevant Output |
|---|---|---|---|
| Step 1 & 2 | `play Online Ready` | **PASS** | `State: PLAYING. Spoken response: 'Now playing Online Ready by ARIS Audio Engine.'` |
| Step 3 | `pause music` | **PASS** | `State: PAUSED. Spoken response: 'Music paused.'` |
| Step 4 | `resume music` | **PASS** | `State: PLAYING. Spoken response: 'Resuming playback.'` |
| Step 5 | `stop music` | **PASS** | `State: STOPPED. Spoken response: 'Music stopped.'` |
| Step 6 | `release()` | **PASS** | `LibVLC player and instance handles cleanly released.` |

---

## Regression Results

All existing subsystem test suites were executed to verify zero regression across Phase 7 and Phase 8:

| Test Suite | Result | Scope / Notes |
|---|---|---|
| `scratch/test_media_player.py` | **13/13 PASS** | `MediaPlayerInterface`, `MockMediaPlayer`, lifecycle, thread safety |
| `scratch/test_system_media_player.py` | **16/16 PASS** | Real LibVLC playback backend, pause/resume, resource cleanup, PortAudio isolation |
| `scratch/test_media_search.py` | **13/13 PASS** | `MediaSearchInterface`, `MockMediaSearch`, `MediaResult`, thread safety |
| `scratch/test_media_agent.py` | **19/19 PASS** | `MediaAgent` mock unit tests, error handling, contract guarantees |
| `scratch/test_real_media_agent.py` | **9/9 PASS** | Real `MediaAgent` + `SystemMediaPlayer` LibVLC coordination |
| `scratch/test_mock_camera.py` | **5/5 PASS** | Phase 7 camera interface, frame capture, rotation, release |
| `scratch/test_vision_model_interface.py` | **6/6 PASS** | Vision model abstraction, conformance, offline safety |
| `scratch/test_ollama_vision_model.py` | **4/4 PASS** | Offline Moondream inference, missing image handling |
| `scratch/test_vision_agent.py` | **7/7 PASS** | VisionAgent capture-and-analyze, camera/model failure handling |
| `scratch/test_ocr.py` | **9/9 PASS** | OCR interface, Tesseract graceful fallback, mock OCR |
| `scratch/test_vision_integration.py` | **8/8 PASS** | Orchestrator -> VisionAgent dispatch, TTS clean speech verification |
| `scratch/test_voice_vision_voice.py` | **8/8 PASS** | End-to-end voice -> vision capture -> Moondream -> Piper TTS speech synthesis |
| `scratch/test_orchestrator_pipeline.py` | **7/7 PASS** | Local math, general knowledge, live weather, Bitcoin, dollar/rupee, compound queries |

---

## Known Limitations

- **YouTube / Network Streaming:** YouTube search and streaming via `yt-dlp` is NOT implemented yet (targeted for Phase 8.6).
- **MediaSearch Implementation:** `MediaSearch` currently uses `MockMediaSearch` with local catalog entries.
- **Hardware Deployment:** Raspberry Pi hardware has NOT been tested yet; tests were executed in the Windows development environment.
- **AudioAgent Unchanged:** Phase 6 `AudioAgent` remains completely untouched and frozen.
- **Playback Backend:** LibVLC via `python-vlc` is the current active playback backend.

---

## Phase Status

**PASS** — All 12 unit tests in `scratch/test_media_orchestrator.py` passed, real end-to-end LibVLC integration in `scratch/test_real_media_orchestrator.py` passed, and all Phase 7 and Phase 8 regression suites passed with 100% success rate.
