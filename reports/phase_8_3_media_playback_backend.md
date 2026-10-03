# ARIS Phase 8.3: Real Media Playback Backend Evaluation & Implementation Report

**Status:** COMPLETE (PASS)  
**Date:** 2026-10-03  
**Selected Engine:** LibVLC (`python-vlc` binding + native `libvlc.dll`)  
**Protected Modules:** `AudioAgent` (FROZEN), `Orchestrator`, `IntentRouter`, `VisionAgent`.

---

## 1. Backend Alternatives Evaluated

Prior to installing or modifying anything, the host Windows environment and repository dependencies were audited across 5 playback approaches:

| Backend Alternative | System Presence | Capabilities / Strengths | Critical Limitations / Risks | Evaluation Verdict |
|---|---|---|---|---|
| **1. FFmpeg / ffplay** | Not installed on PATH | Standard CLI tool; supports audio streams | Requires downloading external static binaries (~80–120MB); process control via stdin on Windows GUI is fragile | Rejected (heavy manual binary install) |
| **2. VLC / python-vlc** | VLC 3.0.x is **already installed** on host at `C:\Program Files\VideoLAN\VLC` (`libvlc.dll` present) | Cross-platform, handles local audio (WAV, MP3, FLAC) and remote HTTP/HTTPS streams, native `play`/`pause`/`resume`/`stop`/`is_playing` controls, runs its own WASAPI audio session decoupled from PortAudio | Requires `python-vlc` Python binding (lightweight, ~87 kB wheel) | **SELECTED** |
| **3. mpv** | Not installed on PATH | Scriptable, headless player | Binary not installed on host machine; requires manual executable provisioning | Rejected |
| **4. PyAV (`av`)** | Installed (`av 18.1.0` in venv) | Demuxes/decodes all audio formats | **Zero audio playback/output capability.** Purely a decoder yielding numpy arrays; playing sound would require routing back into `sounddevice`, violating AudioAgent PortAudio isolation! | Rejected (violates isolation) |
| **5. pygame (SDL mixer)** | Not installed | Simple local audio playback | Heavy SDL2 game engine dependency (~20MB wheel); unnecessary graphics/joystick baggage; poor native HTTP streaming support | Rejected |

---

## 2. Selected Backend & Reason for Selection

### Selected: **LibVLC (`python-vlc`)**
* **Pre-existing System Foundation:** VLC Media Player is already installed in `C:\Program Files\VideoLAN\VLC` with full 64-bit `libvlc.dll` and multimedia decoders.
* **Audio Session Decoupling:** LibVLC operates its own native C audio output threads (DirectSound/WASAPI on Windows, ALSA/PulseAudio on Linux). It does not use PortAudio.
* **AudioAgent Immunity:** Calling `sounddevice.stop()` in `AudioAgent` has **zero** effect on LibVLC playback streams.
* **Native Streaming & Format Support:** Plays local files (WAV, MP3, AAC, FLAC, OGG) and live HTTP/HTTPS streams directly without transcode pipelines.
* **Minimal Footprint:** `python-vlc` is a pure-Python `ctypes` wrapper module (only 87 kB).

---

## 3. Dependency Installed & Exact Version

* **Package Installed:** `python-vlc`
* **Exact Version:** `3.0.21203`
* **Installation Verification:** Installed cleanly via pip into active virtual environment (`.\venv\Scripts\pip.exe install python-vlc`).
* **Unrelated Packages:** Zero unrelated media packages, players, or binaries were installed.

---

## 4. Playback Architecture & Thread/Process Isolation

```
+--------------------------------------------------------------------+
|                         ARIS MAIN PROCESS                          |
|                                                                    |
|  +---------------------+                 +----------------------+  |
|  |     AudioAgent      |                 |   SystemMediaPlayer  |  |
|  |     (FROZEN)        |                 |   (tools/media_      |  |
|  |                     |                 |    player.py)        |  |
|  |  +---------------+  |                 |  +----------------+  |  |
|  |  |  sounddevice  |  |                 |  |   python-vlc   |  |  |
|  |  |  (PortAudio)  |  |                 |  | (ctypes lazy)  |  |  |
|  |  +---------------+  |                 |  +----------------+  |  |
|  +----------|----------+                 +----------|-----------+  |
+-------------|---------------------------------------|--------------+
              |                                       |
    [PortAudio Streams]                      [Native LibVLC C Core]
              |                                       |
    Mic / Faster-Whisper /                   DirectSound / WASAPI /
        Piper TTS                               ALSA Audio Stream
```

* **Process & Thread Responsiveness:**
  - `SystemMediaPlayer` controls LibVLC via asynchronous C calls. Playback occurs on dedicated native LibVLC audio threads.
  - The main Python thread remains non-blocking: benchmarks showed 100,000 Python operations completed in ~2.94ms while media played concurrently in the background.
* **Stream Isolation:**
  - `AudioAgent` manages speech recognition input and Piper TTS speech synthesis using in-process PortAudio streams (`sounddevice`).
  - `SystemMediaPlayer` uses LibVLC's independent audio pipeline.
  - Calling `sounddevice.stop()` halts TTS speech as designed without interrupting, corrupting, or stalling `SystemMediaPlayer`.

---

## 5. MediaPlayerInterface Integration

`SystemMediaPlayer` was added to [`tools/media_player.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_player.py), fully implementing the existing `MediaPlayerInterface` contract:
* **`play(source: str) -> bool`**: Accepts local file paths (normalized via `os.path.abspath`) or web URLs (`http://`, `https://`). Configures LibVLC with `--no-video` and `--quiet` for audio-only resource efficiency.
* **`pause() -> bool`**: Uses `player.set_pause(1)` to reliably pause without state race conditions.
* **`resume() -> bool`**: Uses `player.set_pause(0)` to reliably resume from `MediaState.PAUSED`.
* **`stop() -> bool`**: Halts playback, releases media handles, and resets source. Idempotent when called repeatedly.
* **`is_playing() -> bool`**: Returns boolean status reflecting current playback.
* **`get_state() -> MediaState`**: Synchronizes with underlying LibVLC state (`Playing`, `Paused`, `Stopped`, `Ended`, `Error`), while preserving explicit `ERROR` and `IDLE` states.
* **`get_current_source() -> Optional[str]`**: Accurately reports active path/URL.
* **`release() -> None`**: Frees underlying C player and instance handles cleanly.

---

## 6. Real Audio Playback & Failure Handling Results

The real audio test suite [`scratch/test_system_media_player.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_system_media_player.py) executed 16 real-time verification tests using the local audio fixture [`sounds/greeting_sounds/online.wav`](file:///d:/Projects%202026/ARIS/be-more-agent/sounds/greeting_sounds/online.wav):

| Test ID | Description | Result |
|---|---|---|
| **Test 1** | `SystemMediaPlayer` initializes and conforms to `MediaPlayerInterface` in `IDLE` state | **PASS** |
| **Test 2–4** | Real playback of local audio fixture; transitions to `PLAYING`; tracks `source_url` | **PASS** |
| **Test 5–6** | `pause()` transitions state to `PAUSED`; `is_playing()` returns `False` | **PASS** |
| **Test 7–8** | `resume()` transitions state back to `PLAYING`; `is_playing()` returns `True` | **PASS** |
| **Test 9–10** | `stop()` transitions state to `STOPPED`; clears current source | **PASS** |
| **Test 11** | Repeated consecutive `stop()` calls maintain `STOPPED` state safely (idempotent) | **PASS** |
| **Test 12** | Invalid source handling (`""`, nonexistent file, `None`) returns `False` & `MediaState.ERROR` | **PASS** |
| **Test 13** | `release()` cleanly terminates native LibVLC handles | **PASS** |
| **Test 14** | Main Python process non-blocking check (100k ops in 2.94ms during playback) | **PASS** |
| **Test 15** | `agents/audio_agent.py` AST inspection verifies zero media player leakage | **PASS** |
| **Test 16** | Live isolation test: `sounddevice.stop()` executed during active playback does not interrupt LibVLC | **PASS** |

**Summary:** 16/16 tests passed (100%).

---

## 7. AudioAgent Isolation Verification

1. **Codebase Inspection:** `agents/audio_agent.py` was not modified. It contains zero references to `media_player`, `SystemMediaPlayer`, or `vlc`.
2. **Dynamic Import Protection:** `tools/media_player.py` does not statically import `vlc` or any audio hardware library. LibVLC is loaded dynamically via `importlib.import_module("vlc")` only when `SystemMediaPlayer` is instantiated.
3. **Live Hardware Test:** In Test 16, `sounddevice.stop()` was invoked during active media playback. LibVLC continued uninterrupted, proving complete stream and driver isolation.

---

## 8. Raspberry Pi Deployment Readiness

* **Package Availability:** On Raspberry Pi OS (Debian-based), `libvlc` is installed standard via `sudo apt install -y vlc libvlc-dev`.
* **Audio Routing:** On Raspberry Pi, LibVLC automatically binds to ALSA / PulseAudio / PipeWire, completely bypassing PortAudio streams used by `sounddevice`.
* **Zero Video Overhead:** Initializing LibVLC with `--no-video` guarantees zero GPU or video decoding overhead on Raspberry Pi 5.

---

## 9. Full Regression Results

All existing unit and regression test suites passed with zero failures:

| Test Suite | File | Status | Notes |
|---|---|---|---|
| Phase 8.1 Media Player | `scratch/test_media_player.py` | **PASS** | All 13 tests passed |
| Phase 8.2 Media Search | `scratch/test_media_search.py` | **PASS** | All 13 tests passed |
| Phase 8.3 System Media Player | `scratch/test_system_media_player.py` | **PASS** | All 16 tests passed |
| Phase 7.2 Mock Camera | `scratch/test_mock_camera.py` | **PASS** | Tests A–E passed |
| Phase 7.7 System Camera | `scratch/test_system_camera.py` | **PASS** | Tests 1–7 passed |
| Phase 7.3 Vision Model Interface | `scratch/test_vision_model_interface.py` | **PASS** | Tests 1–6 passed |
| Phase 7.4 Ollama Vision Model | `scratch/test_ollama_vision_model.py` | **PASS** | Tests A–D passed |
| Phase 7.5 Vision Agent | `scratch/test_vision_agent.py` | **PASS** | Tests 1–7 passed |
| Phase 7.6 OCR Interface | `scratch/test_ocr.py` | **PASS** | Tests 1–9 passed |
| Phase 7.7 Production Vision Integration | `scratch/test_vision_integration.py` | **PASS** | Tests 1–8 passed |
| Phase 7.8 Voice → Vision → Voice | `scratch/test_voice_vision_voice.py` | **PASS** | Steps 1–8 passed |

**Summary:** 11/11 test suites passed (100%).

---

## 10. Files Modified & Created

* **Files Modified:**
  - [`tools/media_player.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_player.py): Added `SystemMediaPlayer(MediaPlayerInterface)` with dynamic LibVLC discovery and state synchronization.
* **Files Created:**
  - [`scratch/test_system_media_player.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_system_media_player.py): 16-part real audio playback, isolation, and lifecycle test suite.
  - [`reports/phase_8_3_media_playback_backend.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_8_3_media_playback_backend.md): Phase 8.3 comprehensive evaluation and validation report.
* **Dependencies Changed:**
  - Installed `python-vlc` version `3.0.21203`.

---

## 11. Recommended Phase 8.4 Design

### Phase 8.4: Streaming Media Resolver (`yt-dlp` integration)
* Implement `YouTubeMediaSearch` conforming to `MediaSearchInterface`.
* Use `yt-dlp` in format `-f bestaudio` to resolve direct Opus/M4A audio stream URLs.
* Feed resolved stream URLs directly into `SystemMediaPlayer.play(source_url)`.
* Keep `MediaAgent` and production `Orchestrator` decoupled until resolver-to-player integration is validated offline.
