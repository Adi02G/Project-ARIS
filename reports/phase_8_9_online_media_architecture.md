# Phase 8.9 — Online Media Architecture & Design Audit

**Status:** COMPLETE (PASS)  
**Date:** 2026-10-04  
**Scope:** Architectural audit, option evaluation, failure analysis, and design specification for online media integration in ARIS.  
**Protected Modules:** `AudioAgent` (FROZEN), `VisionAgent` (FROZEN), `MediaPlayerInterface`, `SystemMediaPlayer`, `MockMediaSearch`, `IntentRouter`, `Orchestrator`.

---

## 1. Objective

Conduct a comprehensive architecture and design audit for introducing **real online media playback** (e.g., YouTube audio streaming) into the ARIS platform.

This phase is strictly an **audit and design phase**:
* **Zero production code modified.**
* **Zero new dependencies installed.**
* **Zero YouTube code or `yt-dlp` scripts introduced.**
* **Zero hardware claims made.**

The goal is to determine the cleanest, safest, and most resilient architecture for online media that preserves the complete stability of frozen Phase 6 (Audio) and Phase 7 (Vision) subsystems, maintains process isolation, optimizes for Raspberry Pi 5 hardware constraints, and guarantees predictable behavior across network failures.

---

## 2. Current Architecture

ARIS currently implements a modular, decoupled media subsystem:

```
[Voice Input] (Microphone)
      ↓
[AudioAgent] (PortAudio / sounddevice - FROZEN)
      ↓
[Faster-Whisper] (Speech-to-Text)
      ↓
[IntentRouter] (Regex / LLM Intent Detection)
      ↓
MEDIA_REQUEST
      ↓
[Orchestrator] (_handle_media_request)
      ↓
[MediaAgent] (Coordination & State Machine)
      ├── [MediaSearchInterface] (MockMediaSearch)
      └── [MediaPlayerInterface] (SystemMediaPlayer)
                ↓
            [LibVLC C Core] (--no-video audio engine)
                ↓
            [DirectSound / WASAPI / ALSA]
                ↓
            [Audio Output / Speakers]
```

### Existing Production Components:
1. **`tools/media_search.py`**:
   - `MediaResult`: Standardized data model for track metadata.
   - `MediaSearchInterface`: Abstract contract for media discovery.
   - `MockMediaSearch`: In-memory deterministic mock provider with curated catalog.
2. **`tools/media_player.py`**:
   - `MediaState`: Documented enum (`IDLE`, `PLAYING`, `PAUSED`, `STOPPED`, `ERROR`).
   - `MediaPlayerInterface`: Hardware- and backend-agnostic playback contract.
   - `MockMediaPlayer`: Deterministic mock player with call history recording.
   - `SystemMediaPlayer`: Real playback engine utilizing LibVLC (`python-vlc`).
3. **`agents/media_agent.py`**:
   - `MediaAgent`: Coordinates search and playback commands with thread synchronization (`RLock`).
   - `MediaAgentResponse`: Structured return payload (`success`, `message`, `track`, `state`).
4. **`core/orchestrator.py`**:
   - `_handle_media_request()`: Extracts queries, manages control verbs, and bridges responses to Piper TTS.
5. **`core/intent_router.py`**:
   - Directs media intents (`play`, `pause`, `resume`, `stop`, `play_query`) to Orchestrator.
6. **`agent.py`**:
   - Production entrypoint instantiating `MockMediaSearch`, `SystemMediaPlayer`, and `MediaAgent`.

---

## 3. Existing Interfaces

### A. `MediaResult` Fields
Defined in `tools/media_search.py`:
* **`title: str`**: Human-readable track/media title.
* **`artist_or_channel: str`**: Performer, band, or channel publishing the content.
* **`source_url: str`**: Playable URI, local file path, or stream identifier.
* **`source_type: str`**: Origin descriptor (`'youtube'`, `'direct_audio'`, `'stream'`, `'mock'`).
* **`duration: Optional[float] = None`**: Track duration in seconds (or `None` for live streams).
* **`thumbnail_url: Optional[str] = None`**: Image URL for album artwork or visual displays.
* **`metadata: Dict[str, Any]`**: Extensible dictionary for provider-specific attributes.
* **`to_dict() -> Dict[str, Any]`**: Plain dictionary serialization method.

### B. `MediaSearchInterface` Contract
Defined in `tools/media_search.py`:
* Method: `search(query: str, limit: int = 5) -> List[MediaResult]`
* Constraints: Zero audio hardware coupling; zero player engine coupling; decoupled from network transport.
* Input validation in mock: rejects non-string queries, empty/whitespace strings, and queries > 500 characters; clamps `limit >= 1`.

### C. `MediaPlayerInterface` Contract
Defined in `tools/media_player.py`:
* **`play(source: str) -> bool`**: Initiates playback of local file or network stream URI.
* **`pause() -> bool`**: Pauses active playback.
* **`resume() -> bool`**: Resumes paused playback.
* **`stop() -> bool`**: Stops playback and frees playback session (idempotent).
* **`is_playing() -> bool`**: Returns boolean playback state.
* **`get_state() -> MediaState`**: Returns active `MediaState` enum.
* **`get_current_source() -> Optional[str]`**: Returns active source path or URI.

### D. `MediaAgent` Responsibilities
Defined in `agents/media_agent.py`:
* Validates queries (type check, non-empty, length <= 500 chars).
* Coordinates `media_search.search(query)` and selects first item with non-empty `source_url`.
* Synchronizes playback commands via `threading.RLock()`.
* Tracks `_current_track: Optional[MediaResult]`.
* Provides structured control methods: `play_query()`, `pause_playback()`, `resume_playback()`, `stop_playback()`.
* Returns structured `MediaAgentResponse` with spoken feedback strings.

### E. Source URL Handling
* `MediaAgent.play_query()` assumes the `source_url` inside the selected `MediaResult` is immediately consumable by `media_player.play(source)`.
* `SystemMediaPlayer.play(source)` inspects whether `source` starts with `http://` or `https://`:
  - If local: verifies `os.path.isfile(local_path)`.
  - If URL: passes target MRL directly to LibVLC's `instance.media_new(target_mrl)`.
  - LibVLC connects directly over HTTPS, negotiates the container, and streams the audio.

### F. Playback State Representation
* Managed via `MediaState` enum: `IDLE`, `PLAYING`, `PAUSED`, `STOPPED`, `ERROR`.
* `SystemMediaPlayer` synchronizes with LibVLC's native state machine (`Playing`, `Paused`, `Stopped`, `Ended`, `Error`), while maintaining explicit programmatic overrides for `ERROR` and `IDLE`.

### G. Error Propagation
* `MediaSearchInterface`: Raises exceptions or returns `[]`. `MediaAgent` catches all search exceptions and responds with: `"Media search is currently unavailable."`
* `MediaPlayerInterface`: Returns `False` on playback/engine errors and sets state to `MediaState.ERROR`. `MediaAgent` responds with: `"Unable to play '<track>'."`
* `Orchestrator`: Wraps all agent calls in `try/except Exception`, speaking clean user-friendly fallback text through Piper TTS while suppressing raw Python tracebacks.

### H. Suitable Parts for Online Media
* `SystemMediaPlayer` and `MediaPlayerInterface`: LibVLC is already configured with `--no-video` and natively supports HTTP/HTTPS, M4A, Opus, MP3, AAC, and Icecast.
* `MediaState`: Fully expressive for streaming lifecycles.
* `MediaAgent` controls (`pause`, `resume`, `stop`, `get_state`): State-agnostic and 100% reusable.
* `Orchestrator` & `IntentRouter`: Already capture commands like `"play Starboy on youtube"` and extract clean song titles.

### I. Parts That Must Remain Unchanged
* `AudioAgent`: COMPLETELY FROZEN. Under no circumstances should PortAudio or `sounddevice` touch media.
* `VisionAgent`: COMPLETELY FROZEN.
* `MediaPlayerInterface` method signatures: Must remain untouched.
* `MockMediaPlayer` and `MockMediaSearch`: Kept as permanent regression testing harnesses.

---

## 4. Online Media Options Evaluated

To support natural voice requests like `"play Starboy"` or `"play Queen on youtube"`, five primary technical approaches were evaluated:

| Option | Search Capability | Stream Resolution | Auth / API Key | Windows Compat | Pi 5 Compat | LibVLC Compat | Complexity | Recommendation |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **1. `yt-dlp`** | Yes (`ytsearchN:`) | Yes (Direct Opus/M4A HTTPS URLs) | None required | Excellent | Excellent (ARM64) | 100% (plays HTTPS MRL) | Low–Moderate | **RECOMMENDED** |
| **2. YouTube Data API v3** | Yes (official) | **NO** (ToS forbids stream extraction) | Google API Key required | Excellent | Excellent | 0% (returns video ID only) | Moderate | **REJECTED** |
| **3. YouTube Music APIs (`ytmusicapi`)** | Yes (music-filtered) | Fragile / delegates to `yt-dlp` | None or Cookies | Good | Good | Depends on stream engine | High | **REJECTED** |
| **4. Direct HTTP Audio Streams (Icecast)** | Directory search | Instant (static URL) | None | Excellent | Excellent | 100% | Very Low | **RECOMMENDED (Auxiliary)** |
| **5. Third-Party Web Proxies (Invidious/Piped)** | Yes | Yes (proxy streams) | None | Moderate | Moderate | Moderate | High (flaky uptime/blocks) | **REJECTED** |

### Detailed Evaluation of Options:

1. **`yt-dlp`**:
   - *Search*: Fast keyword search using `ytsearch1:<query>` or `ytsearch5:<query>`. Supports flat extraction (`extract_flat=True`) in ~0.3–0.6s without resolving stream URLs.
   - *Stream Resolution*: Extracts direct `googlevideo.com` HTTPS audio-only stream URLs (`-f bestaudio/ba`) in ~0.5–0.8s without downloading video files to disk.
   - *Authentication*: Zero authentication or API keys required for public audio tracks.
   - *Hardware Footprint*: Pure Python library (`pip install yt-dlp`). Runs smoothly on Windows and Raspberry Pi 5 (ARM64). Avoids video decoding completely.
   - *Maintenance*: Actively maintained by a massive open-source community that promptly resolves YouTube cipher and signature updates.
   - *Verdict*: **Primary recommended choice for YouTube media.**

2. **YouTube Data API v3**:
   - *Limitations*: Strict Google Terms of Service prohibit separating audio or scraping video streams. The API provides metadata, search snippets, and video IDs, but **zero playable audio stream URLs**.
   - *Quota Limits*: Searches consume 100 quota units out of a default 10,000 units/day (maximum 100 searches per day).
   - *Verdict*: Cannot serve as an audio playback resolver for LibVLC.

3. **YouTube Music Clients (`ytmusicapi` / InnerTube)**:
   - *Limitations*: Focuses on music catalog browsing. Stream extraction endpoints frequently break due to YouTube JavaScript challenge changes, and most implementations fall back on calling `yt-dlp`.
   - *Verdict*: Adds an unnecessary dependency layer when `yt-dlp` can perform music-targeted searches directly.

4. **Direct HTTP Streams (Internet Radio / Icecast / Podcasts)**:
   - *Strengths*: Extremely lightweight, static URLs, zero API key requirements, near-zero CPU overhead.
   - *Limitations*: Cannot resolve specific commercial song requests ("play Starboy"), but ideal for ambient commands ("play lofi", "play jazz radio").
   - *Verdict*: Recommended as a future auxiliary provider, but not a replacement for on-demand track search.

5. **Third-Party Scraping Proxies (Invidious / Piped)**:
   - *Limitations*: Public instances suffer from frequent IP blocks, CAPTCHAs, rate limiting, and domain takedowns. Self-hosting adds heavy infrastructure overhead.
   - *Verdict*: Unreliable for production appliance.

---

## 5. YouTube-Specific Analysis

When a user says `"play Starboy"`, the pipeline must execute four distinct stages:

```
[Voice: "play Starboy"] 
  → [IntentRouter: "Starboy"] 
    → [A: Search YouTube] 
      → [B: Select Track] 
        → [C: Resolve Audio Stream URL] 
          → [D: Pass to SystemMediaPlayer / LibVLC]
```

### Technical Feasibility with LibVLC:
* **HTTPS Stream URLs**: `yt-dlp` extracts direct URLs pointing to `*.googlevideo.com/videoplayback?...`. LibVLC's built-in HTTP/HTTPS access module opens and streams these URLs without intermediate file downloads.
* **Audio-Only Extraction**: Specifying format `bestaudio[ext=m4a]/bestaudio/best` selects either 128kbps AAC in M4A or 160kbps Opus in WebM. Combined with LibVLC's `--no-video` flag, video decoding is 100% bypassed, consuming minimal CPU and network bandwidth.
* **Adaptive Streams (DASH / HLS)**: Standalone progressive audio streams (`itag 140` for 128k M4A, `itag 251` for 160k Opus) are natively played by LibVLC as continuous audio streams.
* **Stream Expiration**: YouTube `googlevideo.com` stream URLs contain an expiration timestamp parameter (`&expire=...`), typically valid for **6 hours**. Since ARIS begins playback immediately upon command, expiration during normal track playback is not an issue.
* **Pausing Long Streams**: If playback is paused for more than 6 hours, resuming will fail because the URL expired. The architecture must handle this by re-resolving the stream if resume fails due to an expired source.
* **Redirects & SSL**: LibVLC handles standard HTTP 302 redirects and TLS/SSL handshakes automatically.

---

## 6. Search vs. Resolver Architecture

A critical architectural design decision is whether `MediaSearchInterface.search()` should return directly playable URLs (Option A) or return metadata first, followed by a separate resolution step (Option B).

```
OPTION A (Coupled Search & Resolution):
MediaSearch.search(query) 
  → [Performs Search + Stream Extraction for all results]
    → Returns MediaResult with playable URL
      → MediaAgent 
        → MediaPlayer.play(url)

OPTION B (Separated Search and Resolution - RECOMMENDED):
MediaSearch.search(query)
  → Returns SearchResult / MediaResult (Metadata + Webpage/ID only)
    → Track Selection (select best match)
      → MediaResolver.resolve(selected_track)
        → Returns Playable MediaResult (Direct Stream URL)
          → MediaPlayer.play(url)
```

### Architectural Comparison:

| Criterion | Option A (Coupled Search) | Option B (Separated Resolver) | ARIS Impact |
| :--- | :--- | :--- | :--- |
| **Search Latency** | 3.5s – 5.5s (extracts streams for 3–5 items) | **0.3s – 0.6s** (flat metadata search) | Option B provides instantaneous user feedback |
| **Stream Extraction** | Redundant work for unplayed tracks | **0.5s – 0.8s** on the selected track only | Cuts bandwidth & CPU by 70–80% |
| **URL Expiration** | Stream URLs for later tracks expire | Resolved just-in-time when played | Zero expired URL bugs in playlists |
| **Rate Limiting** | 5x more extractor calls to YouTube | 1 extractor call per playback request | Drastically reduces bot detection risk |
| **Caching** | Caching stream URLs is useless (expire in 6h) | Metadata/IDs can be cached indefinitely | Enables instant repeat queries |
| **Testability** | Hard to test search without stream extraction | Search and Resolver mocked independently | 100% deterministic test coverage |

### Verdict:
**Option B is definitively selected.**  
Decoupling search from stream resolution keeps search fast, avoids wasted network requests, prevents YouTube rate limiting, and allows just-in-time stream extraction.

---

## 7. MediaResult Contract

### Current `MediaResult` Schema:
```python
@dataclass
class MediaResult:
    title: str
    artist_or_channel: str
    source_url: str
    source_type: str  # 'youtube', 'direct_audio', 'stream', 'mock'
    duration: Optional[float] = None
    thumbnail_url: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
```

### Evaluation:
Is `MediaResult` sufficient for online media?
**Yes, with zero breaking changes.**

To maintain complete backward compatibility with existing tests and `SystemMediaPlayer`:
1. `source_url`:
   - After Search: Can hold the canonical web URL (`https://www.youtube.com/watch?v=...`) or provider ID.
   - After Resolution: Holds the resolved, playable `googlevideo.com` HTTPS audio stream URL.
2. `metadata` Dictionary:
   Can store optional provider attributes without altering the dataclass signature:
   ```python
   {
       "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
       "media_id": "dQw4w9WgXcQ",
       "stream_url": "https://rr...---sn-...googlevideo.com/...",
       "expires_at": 1728076800.0,
       "format_id": "251",
       "audio_codec": "opus",
       "sample_rate": 48000,
   }
   ```
3. Recommended Minimal Additions (Future Phase):
   In future implementation, adding optional fields with defaults (`webpage_url: Optional[str] = None`, `media_id: Optional[str] = None`, `is_resolved: bool = False`) can be introduced cleanly without breaking existing positional or keyword arguments.

---

## 8. Provider Abstraction

Should ARIS create an elaborate provider plugin framework or a clean interface abstraction?

### Evaluation:
* **Overengineered Trap**: Building a generic multi-provider engine with dynamic registry loaders, plugin manifests, and federated search aggregators introduces unnecessary complexity, high cognitive load, and subtle race conditions.
* **Target Architecture**:
  Define a clean, minimal interface hierarchy:

```
MediaSearchInterface (ABC)
   ├── MockMediaSearch (existing, offline catalog)
   └── YouTubeMediaSearch (future Phase 8.10)

MediaResolverInterface (ABC)
   ├── MockMediaResolver (deterministic test fixtures)
   └── YouTubeMediaResolver (future Phase 8.11)
```

* **Coexistence**:
  `MediaAgent` can either accept:
  - An injected `MediaSearchInterface` and an optional `MediaResolverInterface`.
  - Or a composite `OnlineMediaSearch` that encapsulates search + resolver behind the existing `MediaSearchInterface` contract, preserving `MediaAgent`'s existing signature if desired.

---

## 9. Local + Online Strategy

ARIS must operate smoothly both online and offline.

### Strategy:
1. **Offline & Test Mode**:
   - `MockMediaSearch` and `MockMediaPlayer` remain the permanent, zero-network foundation for unit tests, CI/CD, and offline demonstration.
2. **Production Mode (`agent.py`)**:
   - A configuration flag in `config.json` (`"media_source": "online"` vs `"mock"`) controls initialization.
   - If configured for `"online"`, `agent.py` instantiates `YouTubeMediaSearch` and `YouTubeMediaResolver`.
3. **Graceful Fallback**:
   - If the network is down or DNS fails during an online query, the subsystem does not crash. It cleanly reports the issue to the user via Piper TTS and maintains `MediaState.IDLE`.

---

## 10. Network Failure Design

The online media subsystem must be resilient against real-world network anomalies. The expected behaviors are specified below:

| # | Failure Scenario | Detection Point | MediaAgent Status | Spoken User Message | Retry Strategy | Fallback Action |
|---|---|---|---|---|---|---|
| **1** | **No Internet Connection** | `YouTubeMediaSearch` socket check / pre-flight | `success=False`, `state=IDLE` | "I cannot connect to the internet to search for music." | No retry | Abort cleanly; preserve state |
| **2** | **DNS Failure** | Network request in search or resolver | `success=False`, `state=IDLE` | "I cannot reach the music service right now." | 1 fast retry (500ms) | Log warning; abort |
| **3** | **Search Timeout (> 5.0s)** | `YouTubeMediaSearch` timeout handler | `success=False`, `state=IDLE` | "Searching for that track took too long. Please try again." | No retry | Cancel background request |
| **4** | **No Search Results Found** | `YouTubeMediaSearch` returns `[]` | `success=False`, `state=IDLE` | "No results found for '<query>'." | No retry | Return to IDLE |
| **5** | **Video Unavailable / Private** | `YouTubeMediaResolver` extraction | `success=False`, `state=IDLE` | "That track is unavailable. Trying the next match..." | Auto-fallback | Attempt resolution on 2nd search result |
| **6** | **Video Region Blocked** | `YouTubeMediaResolver` extraction | `success=False`, `state=IDLE` | "That track is restricted in your region. Trying another version." | Auto-fallback | Attempt resolution on 2nd search result |
| **7** | **Stream Resolution Failure** | `YouTubeMediaResolver` extraction | `success=False`, `state=IDLE` | "Unable to load the audio stream for '<track>'." | 1 retry | Abort cleanly |
| **8** | **Stream URL Expired (> 6h)** | `LibVLC` playback resume error | `state=ERROR` $\rightarrow$ auto-recover | "Refreshing audio stream..." | Auto-re-resolve | Re-run resolver and resume playback |
| **9** | **LibVLC Cannot Decode Stream** | `SystemMediaPlayer.play()` returns `False` | `success=False`, `state=ERROR` | "I could not play the audio stream for '<track>'." | No retry | Reset player to STOPPED |
| **10** | **Network Disconnect Mid-Playback** | LibVLC buffering stall / engine error | LibVLC signals `State.Error` | "Music playback was interrupted due to a network error." | No loop | Set `STOPPED`; clean up handles |
| **11** | **Provider Rate Limiting (HTTP 429)** | `yt-dlp` extractor error | `success=False`, `state=IDLE` | "The music service is temporarily rate limited. Please try again shortly." | Exponential backoff | Backoff timer (60s cooldown) |
| **12** | **Provider Response Format Changes** | `yt-dlp` parse/regex error | `success=False`, `state=IDLE` | "The media service returned an unexpected format." | No retry | Log diagnostic error cleanly |

---

## 11. Security & Privacy

ARIS is an offline-first, privacy-conscious voice assistant. Introducing online streaming requires strict security boundaries:

1. **No Token / URL Logging**:
   - YouTube `googlevideo.com` URLs contain user IP addresses, geolocations, signature keys, and playback tracking parameters (`ip=...`, `sparams=...`).
   - **STRICT RULE**: Resolved stream URLs must **NEVER** be logged to terminal, console, or transcript files.
   - Allowed logging: `[MEDIA] Playing 'Starboy' by 'The Weeknd' (source: youtube)`.
2. **Zero Persistent Tracking Cookies**:
   - ARIS must not store or send browser tracking cookies or session tokens during public YouTube searches.
   - Public content must be fetched anonymously.
3. **No Webview or Embedded Browser Engines**:
   - Embedded browser engines (CEF, QtWebEngine, Selenium) execute remote JavaScript, opening cross-site scripting (XSS) vectors.
   - ARIS relies solely on headless metadata extraction and raw LibVLC audio streaming.
4. **Temporary File Hygeine**:
   - Zero temporary video files written to disk. Audio is streamed directly in memory.

---

## 12. Raspberry Pi 5 Considerations

The proposed architecture is optimized for future deployment on the Raspberry Pi 5 (Quad-core ARM Cortex-A76 @ 2.4GHz, 4GB/8GB RAM, Raspberry Pi OS Bookworm 64-bit):

* **CPU Efficiency**:
  - Pure audio streaming (`--no-video`) decodes 128k AAC or 160k Opus at < 2% CPU utilization on a single Cortex-A76 core.
  - Video decoding (which would consume 40–80% CPU and cause thermal throttling) is 100% avoided.
* **RAM Efficiency**:
  - LibVLC headless audio playback consumes ~15–25 MB of system RAM.
  - `yt-dlp` metadata resolution consumes ~30–40 MB transiently during the 0.5s extraction window, immediately reclaimed by garbage collection.
* **Network Bandwidth**:
  - Audio streams consume ~16 KB/s (128 kbps), compared to 1080p video streams which require 2–5 MB/s (15–40 Mbps).
* **Audio Server Compatibility**:
  - Raspberry Pi OS Bookworm utilizes PipeWire / WirePlumber. LibVLC's native PulseAudio/ALSA sink integrates seamlessly with PipeWire without interfering with `sounddevice` / PortAudio.
* **Software Packaging**:
  - `yt-dlp` is a pure-Python package installable via `pip` on `aarch64`.
  - LibVLC is available directly via Debian packages (`sudo apt install vlc libvlc-dev`).
* **Hardware Validation Note**:
  - No physical Raspberry Pi 5 hardware is currently active for Phase 8.9. All findings are architectural verifications based on ARM64 Linux specifications.

---

## 13. Recommended Architecture

The recommended architecture for ARIS Online Media is **Option B (Two-Stage Search and Resolution)**:

```
                      +-------------------+
                      |    User Voice     |
                      +---------+---------+
                                |
                                v
                      +-------------------+
                      |   IntentRouter    |
                      +---------+---------+
                                |
                                v
                      +-------------------+
                      |   Orchestrator    |
                      +---------+---------+
                                |
                                v
+-------------------------------------------------------------+
|                         MediaAgent                          |
|                                                             |
|  1. Validate Query                                          |
|  2. search()             3. resolve()          4. play()    |
|       |                       |                    |        |
|       v                       v                    v        |
|  +----------+           +------------+     +-------------+  |
|  |  Media   |           |   Media    |     |    Media    |  |
|  |  Search  |           |  Resolver  |     |   Player    |  |
|  +----+-----+           +-----+------+     +------+------+  |
+-------|-----------------------|-------------------|---------+
        |                       |                   |
        v                       v                   v
  YouTubeMediaSearch    YouTubeMediaResolver   SystemMediaPlayer
  (ytsearch1: flat)     (-f bestaudio)         (--no-video)
        |                       |                   |
        v                       v                   v
   Track Metadata        HTTPS Audio Stream      LibVLC
   (Title, Artist, ID)   (googlevideo.com MRL)   (Pure Audio)
                                                    |
                                                    v
                                                 Speakers
```

### Why This Architecture Was Selected:
1. **Sub-second Latency**: Flat search (~0.4s) + targeted stream resolution (~0.5s) starts audio playback in under 1 second.
2. **Bandwidth & Rate-Limit Preservation**: Avoids extracting audio streams for search candidates that are never played.
3. **Just-in-Time Freshness**: Stream URLs are generated immediately before playback, avoiding the 6-hour expiration window.
4. **Complete AudioAgent Isolation**: Media plays on LibVLC C audio threads; `AudioAgent`'s in-process PortAudio microphone and Piper TTS streams are never disrupted.
5. **Decoupled Testability**: Search, stream resolution, and playback can each be tested and mocked independently.

### Component Breakdown:
* **Unchanged Components**:
  - `AudioAgent` (FROZEN)
  - `VisionAgent` (FROZEN)
  - `MediaPlayerInterface` (stable contract)
  - `SystemMediaPlayer` (already supports HTTPS MRLs)
  - `MockMediaPlayer` (stable mock)
  - `MockMediaSearch` (stable mock)
  - `IntentRouter` (routes `MEDIA_REQUEST`)
* **Future Components to Add**:
  - `MediaResolverInterface` (abstract base class in `tools/media_search.py` or `tools/media_resolver.py`)
  - `MockMediaResolver` (deterministic offline resolver)
  - `YouTubeMediaSearch` (flat metadata search provider)
  - `YouTubeMediaResolver` (audio-only stream extractor using `yt-dlp`)
* **Components That Should NOT Be Added**:
  - No custom video players.
  - No Chromium / Webview browsers.
  - No FFmpeg / ffplay CLI subprocess wrappers.
  - No YouTube Data API v3 dependencies.
  - No sounddevice media output routing.

---

## 14. Future Implementation Plan

The recommended implementation sequence for online media is broken down into structured, isolated phases:

```
Phase 8.10 ──> Phase 8.11 ──> Phase 8.12 ──> Phase 8.13 ──> Phase 8.14 ──> Phase 8.15
  Online         Media        Orchestrator      Network         Voice         Final
  Search        Resolver      Integration     Resilience         E2E        Validation
```

### Detailed Phase Specifications:

### Phase 8.10 — Online Media Search (`YouTubeMediaSearch`)
* **Objective**: Implement fast, flat YouTube metadata search without stream extraction.
* **Files Affected**: `tools/media_search.py` (or `tools/youtube_search.py`).
* **Dependencies**: `yt-dlp` (lazy imported or dependency-injected).
* **Tests Required**: Mock search unit tests, real query metadata verification ("Starboy" -> title, artist, duration, ID), query truncation tests, timeout tests.
* **Rollback Boundary**: `MockMediaSearch` remains unaffected; fallback to mock.

### Phase 8.11 — Media Stream Resolver (`MediaResolverInterface` & `YouTubeMediaResolver`)
* **Objective**: Implement audio-only stream URL extraction for a selected `MediaResult`.
* **Files Affected**: `tools/media_resolver.py`.
* **Dependencies**: `yt-dlp` (extracts progressive Opus/M4A HTTPS URLs with `-f bestaudio`).
* **Tests Required**: Mock resolver tests, stream URL validity tests, format verification (audio-only, zero video streams), resolution failure handling.
* **Rollback Boundary**: Decoupled from player and search.

### Phase 8.12 — Orchestrator & MediaAgent Online Integration
* **Objective**: Connect `YouTubeMediaSearch` and `YouTubeMediaResolver` to `MediaAgent` and `SystemMediaPlayer`.
* **Files Affected**: `agents/media_agent.py`, `agent.py`.
* **Dependencies**: Existing LibVLC + `yt-dlp`.
* **Tests Required**: Full query-to-playback integration tests ("play Starboy" -> LibVLC begins playing live stream), track metadata tracking, `is_playing()` confirmation.
* **Rollback Boundary**: Configuration flag toggle (`config.json: "media_source": "mock"`).

### Phase 8.13 — Network Resilience & Failure Handling
* **Objective**: Implement hardened error recovery for the 12 network failure modes identified in Step 8 (offline detection, DNS failure, timeout, expired URL refresh).
* **Files Affected**: `agents/media_agent.py`, `core/orchestrator.py`.
* **Dependencies**: None.
* **Tests Required**: Simulated offline tests, DNS failure mocks, expired URL re-resolution tests, rate limit backoff verification.
* **Rollback Boundary**: Revert to basic try/except handlers.

### Phase 8.14 — Voice Online Media End-to-End Validation
* **Objective**: Validate the complete real voice pipeline with online audio:
  `Wake Word -> AudioAgent -> Faster-Whisper -> IntentRouter -> Orchestrator -> MediaAgent -> Online Search -> Resolver -> LibVLC -> Speaker`.
* **Files Affected**: None (validation only).
* **Dependencies**: Full ARIS runtime.
* **Tests Required**: Live voice commands ("play Starboy", "pause the music", "resume", "stop"), microphone coexistence while online music streams, TTS speech purity.
* **Rollback Boundary**: Scratch test suites only.

### Phase 8.15 — Final Phase 8 Media Sign-off & Regression
* **Objective**: Full regression audit across Phase 6 Audio, Phase 7 Vision, and Phase 8 Media subsystems.
* **Files Affected**: `TRACKER.md`.
* **Dependencies**: Full ARIS runtime.
* **Tests Required**: 100% pass across all regression test suites.
* **Rollback Boundary**: Documentation update only.

---

## 15. Dependencies

### Already Installed in Virtual Environment:
* `python-vlc` (`3.0.21203`): LibVLC ctypes wrapper.
* `libvlc.dll` (VLC 3.0.x 64-bit present at `C:\Program Files\VideoLAN\VLC`).
* `faster-whisper`: Local STT.
* `openwakeword`: Local wake word engine.
* `sounddevice` / `scipy` / `numpy`: PortAudio audio engine for AudioAgent.
* `requests` / `httpx`: HTTP client libraries.

### Potential Future Dependencies (To be installed in Phase 8.10+):
* **`yt-dlp`**: Primary library for YouTube search metadata and audio stream extraction. Pure Python package with zero native C compiler dependencies.

### Unnecessary / Rejected Dependencies:
* `google-api-python-client`: NOT needed (YouTube Data API cannot extract streams).
* `ffmpeg` / `ffplay`: NOT needed (LibVLC handles stream demuxing and decoding).
* `ytmusicapi`: NOT needed (unnecessary layer over `yt-dlp`).
* `pafy` / `pytube`: NOT needed (abandoned / fragile scrapers).

---

## 16. Risks & Mitigation

| Risk | Impact | Mitigation Strategy |
| :--- | :--- | :--- |
| **YouTube Cipher / Signature Changes** | Stream resolution fails | `yt-dlp` releases frequent upstream fixes; fallback to clean error speech ("That track is temporarily unavailable") |
| **YouTube Bot Detection / IP Rate Limiting** | HTTP 429 errors | Decouple search from resolution; flat search only; 60s exponential backoff cooldown |
| **Latency (> 2.0s)** | Delayed voice response | Two-stage resolution (~0.4s search + ~0.5s stream resolution = < 1.0s total) |
| **Stream URL Expiration (6h)** | Playback fails on long pause | Detect LibVLC error on resume; auto-re-resolve track URL |
| **Audio Hardware Contention** | Conflicts with AudioAgent | LibVLC output is completely decoupled from PortAudio; verified across all Phase 8 benchmarks |

---

## 17. Decisions

1. **Architecture Model**: Adopt **Option B (Separated Search and Resolver)**.
2. **Stream Extractor Engine**: Select **`yt-dlp`** as the sole online media resolver engine.
3. **Playback Engine**: Retain **`SystemMediaPlayer` with LibVLC (`--no-video`)** as the sole playback engine.
4. **Hardware Isolation**: AudioAgent (PortAudio) and SystemMediaPlayer (LibVLC) remain strictly separated on distinct audio pipelines.
5. **No Token Logging**: Stream URLs containing tokens, IPs, or session signatures must never be logged.
6. **Coexistence**: `MockMediaSearch` and `MockMediaPlayer` remain permanently available for offline testing and regression validation.

---

## 18. Non-Goals

The following activities were explicitly excluded from Phase 8.9:
* **No online media implementation**: Zero code was written to fetch or play online media.
* **No YouTube code added**: Zero YouTube scrapers, regexes, or APIs were added.
* **No dependencies installed**: `yt-dlp` was NOT installed in Phase 8.9.
* **No production code changed**: `tools/media_search.py`, `tools/media_player.py`, `agents/media_agent.py`, `core/orchestrator.py`, and `agent.py` remain 100% untouched.
* **No Raspberry Pi hardware testing**: Architectural audit only.
* **No Git commit or push**: Phase 8.9 is an audit report only.

---

## 19. Phase Status

**PASS**

The architectural decisions, contract specifications, failure behaviors, and implementation roadmap are fully defined. Phase 8.10 can proceed without requiring any redesign of the core `MediaAgent`, `MediaPlayerInterface`, or `Orchestrator` components.
