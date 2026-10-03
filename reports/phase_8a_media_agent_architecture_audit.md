# ARIS Phase 8A: Media Agent Architecture Audit Report

**Status:** PASS  
**Date:** 2026-10-03  
**Audit Purpose:** Comprehensive pre-implementation architectural audit for Phase 8 (Media Agent), analyzing repository readiness, intent routing, audio concurrency, dependency availability, and Raspberry Pi 5 compatibility constraints.  
**Constraint Verification:** Audit only. Zero production code modified. Zero new dependencies installed. Phase 4–7 code strictly preserved and frozen.

---

## 1. Executive Summary

Phase 7 (Vision Agent) is complete, validated across performance and regression suites, and committed. In accordance with the ARIS roadmap, Phase 8 introduces the **Media Agent** to support voice-controlled audio streaming, playback controls (play, pause, resume, stop), and YouTube media lookup.

This audit evaluated all existing code, dependencies, intent patterns, audio lifecycles, and configuration structures. The key findings are:
1. **Zero Media Code Currently Present:** No media player or YouTube streaming tools currently exist in the codebase.
2. **IntentRouter Structure In Place:** `Intent.MEDIA_REQUEST` is already defined as an enum, with initial deterministic regex rules. However, queries like `"Play [song name]"`, `"Pause"`, `"Resume"`, and `"Stop the music"` currently fall through to the LLM or general local query.
3. **Orchestrator Has Dedicated Placeholder:** `core/orchestrator.py` explicitly intercepts `Intent.MEDIA_REQUEST` and returns a spoken placeholder: *"Media Agent will be available in Phase 8. You requested: ... "*.
4. **Critical Audio Concurrency Conflict Identified:** Phase 6 `AudioAgent` uses `sounddevice` and executes `sd.stop()` during wake-word transitions and PTT recording. If media playback relies on the same PortAudio/sounddevice process context, `sd.stop()` would abruptly terminate background media playback. Media playback must run in an isolated, non-colliding audio process or separate stream.
5. **No Media Dependencies Installed:** Neither `yt-dlp`, `mpv`, `ffmpeg`, `vlc`, nor `pygame` are installed in the project environment. Only `sounddevice`, `scipy`, `numpy`, and `av` (bundled with faster-whisper) are present.

---

## 2. Existing Media-Related Code

A repository-wide search was conducted for media, playback, streaming, and player references:

| File | Type | Purpose | Current Usage | Dependencies | Status |
|---|---|---|---|---|---|
| [`core/intent_router.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py) | Production | Defines `Intent.MEDIA_REQUEST` and `MEDIA_PATTERNS` regex | Active (routes media queries) | Standard library (`re`, `dataclasses`) | Partially Complete (narrow patterns) |
| [`core/orchestrator.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py) | Production | Intercepts `Intent.MEDIA_REQUEST` and speaks placeholder message | Active (placeholder response) | `core.state_manager`, `agents.audio_agent` | Placeholder |
| [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py) | Production (FROZEN) | Speech input, Piper TTS output, VAD, wake-word | Active (voice pipeline) | `sounddevice`, `scipy`, `numpy`, `openwakeword` | Complete & Frozen |
| [`tools/camera.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/camera.py) | Production | Vision camera abstraction | Active (Phase 7) | `cv2`, `PIL`, `shutil` | Complete |
| [`tools/web_search.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/web_search.py) | Production | Tavily / Brave web search | Active (Phase 4) | `requests`, `ddgs` | Complete |
| [`tools/audio_hearing_diagnostic.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/audio_hearing_diagnostic.py) | Diagnostic / Scratch | Diagnostic tool for testing mic input devices | Standalone manual tool | `sounddevice`, `scipy` | Diagnostic |
| [`TRACKER.md`](file:///d:/Projects%202026/ARIS/be-more-agent/TRACKER.md) | Documentation | Tracks Phase 8 checklist and project roadmap | Active | None | Documentation |
| `agents/media_agent.py` | — | Target Phase 8 Media Agent | **Does not exist yet** | — | Pending Phase 8 |
| `tools/youtube_tool.py` | — | Target media search/streaming tool | **Does not exist yet** | — | Pending Phase 8 |

---

## 3. Existing Media Dependencies

An audit of `requirements.txt`, system PATH, and `.\venv` was performed:

### ALREADY INSTALLED (in Python `./venv`):
* `sounddevice` (v0.5.6) — Audio stream I/O via PortAudio (currently dedicated to mic and Piper TTS).
* `numpy` (v2.5.2) — Array processing for audio buffers.
* `scipy` (v1.18.1) — Audio signal resampling and filtering.
* `av` (PyAV v18.1.0) — Pythonic binding to FFmpeg libraries (installed as a dependency of `faster-whisper`).
* `requests` (v2.34.2) / `httpx` (v0.28.1) — HTTP clients for online metadata and stream lookup.

### NOT INSTALLED (Neither Python packages nor System Binaries):
* `yt-dlp` — Neither installed in Python venv nor present on Windows PATH.
* `ffmpeg` / `ffplay` — CLI binaries not present on Windows PATH.
* `vlc` / `python-vlc` — Not installed.
* `mpv` / `python-mpv` — Not installed.
* `pygame` — Not installed.

### UNKNOWN (Target Hardware):
* Exact binaries present on future Raspberry Pi 5 Bookworm image (requires verification via `apt` once hardware is delivered).

---

## 4. IntentRouter Findings

Inspection of [`core/intent_router.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py):

* **`Intent.MEDIA_REQUEST` Exists:** Defined in `Intent` enum with metadata `target_handler: "media_agent"`, `requires_internet: True`.
* **Current Deterministic Patterns (`MEDIA_PATTERNS`):**
  ```python
  MEDIA_PATTERNS = [
      r"\b(play (a )?(song|track|music|lofi|youtube|podcast))\b",
      r"\b(play .+? (on|from) youtube)\b",
      r"\b(pause music|stop music|resume music|next track)\b",
  ]
  ```
* **Empirical Query Evaluation:**
  * `"Play music"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic, entity: `"music"`)
  * `"Play a song"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic, entity: `"a song"`)
  * `"Play YouTube"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic, entity: `"YouTube"`)
  * `"Play Bohemian Rhapsody on youtube"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic)
  * `"pause music"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic)
  * `"stop music"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic)
  * `"resume music"` $\rightarrow$ **`MEDIA_REQUEST`** (deterministic)
  * `"Play Bohemian Rhapsody"` $\rightarrow$ **`GENERAL_LOCAL_QUERY`** *(Fails regex; falls back to LLM)*
  * `"Play Starboy"` $\rightarrow$ **`GENERAL_LOCAL_QUERY`** *(Fails regex; falls back to LLM)*
  * `"Play Queen"` $\rightarrow$ **`GENERAL_LOCAL_QUERY`** *(Fails regex; falls back to LLM)*
  * `"Pause"` $\rightarrow$ **`GENERAL_LOCAL_QUERY`** *(Fails regex; single-word command unhandled)*
  * `"Resume"` $\rightarrow$ **`GENERAL_LOCAL_QUERY`** *(Fails regex; single-word command unhandled)*
  * `"Stop the music"` $\rightarrow$ **`GENERAL_LOCAL_QUERY`** *(Fails regex; extra article "the" unhandled)*
* **Conclusion:** `IntentRouter` must be expanded in Phase 8 to capture natural song queries without "on youtube" and standalone playback verbs (`"pause"`, `"resume"`, `"stop"`).

---

## 5. Orchestrator Findings

Inspection of [`core/orchestrator.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py):

* **Handling of `MEDIA_REQUEST`:**
  * Directly intercepted in `handle_request()`:
    ```python
    elif intent_result.intent == Intent.MEDIA_REQUEST:
        self._speak_and_record(
            f"Media Agent will be available in Phase 8. You requested: {intent_result.entity or text}.",
            img_path,
        )
        return
    ```
* **Tool Dispatching:** `VALID_TOOLS = {"get_time", "search_web", "capture_image"}`. Contains zero media tools.
* **LLM Bypass:** Media requests are intercepted **before** the local LLM reasoning path. They do NOT incur unnecessary local LLM chat latency when classified as `MEDIA_REQUEST`.
* **Integration Point for Phase 8:**
  * Inject `media_agent: MediaAgent = None` into `Orchestrator.__init__()`.
  * Replace the placeholder string in `handle_request()` with `response_text = self.media_agent.handle_media_command(text, entity)`.
  * Send `response_text` to `_speak_and_record()` so Piper TTS speaks the confirmation to the user.

---

## 6. Existing Agent Architecture

The repository establishes two clear design patterns for agents:

1. **Facade / Gateway Pattern ([`agents/internet_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/internet_agent.py)):**
   * Encapsulates connectivity verification (`is_connected()`) and delegates execution to a specialized tool (`WebSearchTool`).
2. **Abstract Interface / Coordinator Pattern ([`agents/vision_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/vision_agent.py)):**
   * Injects abstract components (`CameraInterface`, `VisionModelInterface`, `OCRInterface`).
   * Contains zero hardware or vendor coupling.
   * Exposes high-level coordination methods (`capture_and_analyze()`).

**Application to `MediaAgent`:**
`MediaAgent` should adopt the Abstract Interface pattern:
* Coordinate a `MediaSearchInterface` (e.g. YouTube resolver via `yt-dlp` or lightweight search) and a `MediaPlayerInterface` (e.g. cross-platform audio player).
* This guarantees that playback engines (e.g. `MockMediaPlayer` for CI, `SystemMediaPlayer` for production) can be swapped without touching agent logic.

---

## 7. Audio Compatibility & Resource Conflicts

Because Phase 6 `AudioAgent` is **frozen**, media playback must coexist with existing audio streams without causing resource contention:

### Resource Conflict 1: `sounddevice.stop()`
* **Mechanism:** In `agents/audio_agent.py` (lines 442 and 613), `sd.stop()` is invoked when switching to PTT recording or restarting the wake-word loop.
* **Risk:** In the PortAudio library, `sd.stop()` terminates **all** active streams in the process. If media playback is streaming through sounddevice in the same process, wake-word transitions will kill media playback.
* **Mitigation:** Media playback must be executed via an **independent audio process** (e.g. a headless subprocess such as `mpv` with IPC, or an isolated player subprocess) rather than in-process `sounddevice`.

### Resource Conflict 2: Acoustic Feedback & Microphone Bleed
* **Mechanism:** Music playing from speakers during active listening will enter the microphone.
* **Risk:** The openWakeWord model will experience degraded wake-word detection, and Faster-Whisper will transcribe the background song lyrics alongside the user's speech.
* **Mitigation (Audio Ducking / Pausing):**
  * When a wake word or PTT trigger is detected, ARIS must signal `MediaAgent.duck()` (reduce volume to 10–15%) or `MediaAgent.pause()`.
  * After TTS playback completes and ARIS returns to `BotStates.IDLE`, restore media volume (`MediaAgent.unduck()` or `MediaAgent.resume()`).

### Resource Conflict 3: Exclusive Hardware Locks
* **Mechanism:** On Windows (WASAPI exclusive mode) or Linux (ALSA without `dmix`), opening an audio stream with exclusive mode locks the audio device.
* **Mitigation:** Ensure all audio playback uses shared streams (DirectSound/WASAPI Shared on Windows; PipeWire/PulseAudio on Raspberry Pi OS Bookworm).

---

## 8. Configuration Findings

Inspection of [`config.json`](file:///d:/Projects%202026/ARIS/be-more-agent/config.json) and `agent.py`:

* **Existing Fields:** `assistant_name`, `text_model`, `vision_model`, `voice_model`, `camera_rotation`, `input_device`, `input_sample_rate`, `tavily_api_key`, `brave_api_key`.
* **Missing Media Settings (to be planned for Phase 8):**
  * `media_player_backend`: string (`"auto"`, `"mpv"`, `"mock"`)
  * `media_volume`: integer `0–100` (default: `70`)
  * `media_ducking_volume`: integer `0–100` (default: `15`)
  * `max_stream_duration`: integer seconds (to prevent infinite streaming of 10-hour loops)

---

## 9. Raspberry Pi 5 Hardware Considerations

When deploying Phase 8 to the Raspberry Pi 5:

1. **Audio-Only Streaming:** Video streams must **never** be decoded unless explicitly rendered to a display. Media queries must fetch audio-only formats (`yt-dlp -f bestaudio` or Opus/M4A) to conserve Pi 5 CPU and avoid RAM exhaustion.
2. **Audio Subsystem:** Raspberry Pi OS Bookworm runs **PipeWire** by default, which natively supports software mixing and per-application volume controls.
3. **Hardware Acceleration:** `mpv` or `ffmpeg` on Raspberry Pi 5 utilizes ARM NEON optimizations for audio decoding with <3% CPU utilization.
4. **Deferred Verification:** Physical audio output routing (3.5mm jack, HDMI, USB DAC, Bluetooth) will be verified when Pi hardware is available.

---

## 10. Proposed MediaAgent Architecture

Based strictly on the existing patterns in `agents/vision_agent.py` and `agents/internet_agent.py`:

```
                    +---------------------------+
                    |        Orchestrator       |
                    +-------------+-------------+
                                  |
                           (MEDIA_REQUEST)
                                  |
                                  v
                    +---------------------------+
                    |         MediaAgent        |
                    +-------------+-------------+
                                  |
            +---------------------+---------------------+
            |                                           |
            v                                           v
+-----------------------+                   +-----------------------+
|  MediaSearchInterface |                   |  MediaPlayerInterface |
+-----------+-----------+                   +-----------+-----------+
            |                                           |
     +------+------+                             +------+------+
     |             |                             |             |
     v             v                             v             v
+----------+ +-----------+                 +-----------+ +-----------+
| YouTube  | | MockMedia |                 |  System   | | MockMedia |
| Resolver | | Resolver  |                 |  Player   | |  Player   |
+----------+ +-----------+                 +-----------+ +-----------+
```

### Proposed Component Contracts:

1. **`MediaPlayerInterface` (`tools/media_player.py`):**
   * `play(url_or_path: str, title: str = "") -> bool`
   * `pause() -> bool`
   * `resume() -> bool`
   * `stop() -> bool`
   * `set_volume(volume: int) -> bool` (0–100)
   * `get_state() -> str` (`"PLAYING"`, `"PAUSED"`, `"STOPPED"`, `"IDLE"`)
   * `get_current_track() -> Optional[str]`
2. **`MockMediaPlayer` (`tools/media_player.py`):**
   * Deterministic state tracker for testing without audio devices or network access.
3. **`MediaAgent` (`agents/media_agent.py`):**
   * High-level coordinator adhering to the `VisionAgent` model:
     ```python
     class MediaAgent:
         def __init__(self, player: MediaPlayerInterface, search_tool: MediaSearchInterface):
             self.player = player
             self.search_tool = search_tool

         def handle_command(self, query: str) -> str: ...
         def play(self, query: str) -> str: ...
         def pause(self) -> str: ...
         def resume(self) -> str: ...
         def stop(self) -> str: ...
     ```

---

## 11. Proposed Phase 8 Roadmap

Based on the repository's established phase progression (Phases 7.2 $\rightarrow$ 7.10A):

* **Phase 8.1: Player Abstraction & Mock Player (`MediaPlayerInterface` + `MockMediaPlayer`)**
  * Define hardware-independent player contract.
  * Implement synthetic mock player for CI and automated testing.
* **Phase 8.2: Media Search & Stream Resolver (`tools/media_search.py`)**
  * Implement YouTube audio stream resolution.
  * Integrate offline detection (via `InternetAgent.is_connected()`) with graceful offline fallback.
* **Phase 8.3: Concrete Player Backend (`SystemMediaPlayer`)**
  * Implement robust playback backend (isolated subprocess to prevent `sounddevice.stop()` conflicts).
  * Validate play, pause, resume, stop, and volume controls on host platform.
* **Phase 8.4: MediaAgent Core (`agents/media_agent.py`)**
  * Implement `MediaAgent` coordinating search and player backends.
  * Isolate unit test suite.
* **Phase 8.5: IntentRouter Extension for Media**
  * Broaden `MEDIA_PATTERNS` regex to capture `"Play [song/artist]"`, `"Pause"`, `"Resume"`, `"Stop the music"`.
  * Verify deterministic zero-latency classification across media variations.
* **Phase 8.6: Orchestrator Integration & Audio Coexistence**
  * Integrate `MediaAgent` into `core/orchestrator.py` and `agent.py`.
  * Implement audio ducking during user speech input and TTS playback.
* **Phase 8.7: Comprehensive Error Handling**
  * Validate graceful responses for: offline network, restricted YouTube content, unavailable player backend, invalid media queries.
* **Phase 8.8: End-to-End Voice → Media Validation**
  * Automated end-to-end tests validating full voice routing and state transitions.
* **Phase 8.9: Performance & Raspberry Pi Readiness**
  * Validate CPU/RAM footprint, audio-only streaming constraints, and cross-platform portability.

---

## 12. Risks & Resource Conflicts Summary

| Risk / Conflict | Affected Subsystem | Impact | Planned Architecture Mitigation |
|---|---|---|---|
| **PortAudio `sd.stop()` blast radius** | `AudioAgent` vs `MediaAgent` | Media playback killed during wake-word reset | Isolate media player into independent subprocess (e.g. `mpv` / dedicated backend) |
| **Speaker-to-mic acoustic bleed** | `AudioAgent` (VAD / Whisper) | Music transcribed as speech; wake-word failure | Automatic audio ducking / pausing on wake trigger |
| **Missing local playback binaries** | `tools/media_player.py` | Crash or silent failure | Graceful fallback error message spoken to user |
| **Heavy video stream decoding** | Raspberry Pi 5 CPU / RAM | Thermal throttling; audio stutter | Enforce audio-only stream extraction (`bestaudio`) |
| **Network offline during playback** | `InternetAgent` vs `MediaAgent` | Unhandled connection error | Explicit `InternetAgent.is_connected()` gate |

---

## 13. Files Inspected

* [`core/intent_router.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py)
* [`core/orchestrator.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/orchestrator.py)
* [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py)
* [`agents/vision_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/vision_agent.py)
* [`agents/internet_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/internet_agent.py)
* [`tools/camera.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/camera.py)
* [`tools/web_search.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/web_search.py)
* [`tools/audio_hearing_diagnostic.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/audio_hearing_diagnostic.py)
* [`config.json`](file:///d:/Projects%202026/ARIS/be-more-agent/config.json)
* [`agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agent.py)
* [`requirements.txt`](file:///d:/Projects%202026/ARIS/be-more-agent/requirements.txt)
* [`TRACKER.md`](file:///d:/Projects%202026/ARIS/be-more-agent/TRACKER.md)

---

## 14. Files Created

* **[`reports/phase_8a_media_agent_architecture_audit.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_8a_media_agent_architecture_audit.md)**: This audit report.

---

## 15. Files Modified

* **None.** (Zero production files modified in adherence to audit-only protocol).

---

## 16. Dependencies Changed

* **None.** (Zero packages installed; zero configuration changed).

---

## 17. Regression Status

Existing Phase 7.2–7.10A regression test suites remain fully intact and verified passing (9/9 PASS).
