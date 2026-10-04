# Phase 8.11 — Media Stream Resolver Architecture & Implementation Report

**Status:** COMPLETE (PASS)  
**Date:** 2026-10-04  
**Scope:** Stream Resolver Abstraction (`MediaResolverInterface`), Deterministic Mock Resolver (`MockMediaResolver`), Real YouTube Stream Resolver (`YouTubeMediaResolver`), Direct Stream URL Validation, and LibVLC Compatibility Verification.  
**Protected Modules:** `AudioAgent` (FROZEN), `VisionAgent` (FROZEN), `MediaPlayerInterface`, `SystemMediaPlayer`, `MediaAgent`, `IntentRouter`, `Orchestrator`.

---

## 1. Objective

Implement Phase 8.11 of the ARIS Media subsystem by establishing a decoupled **Media Stream Resolver** layer. The resolver converts canonical media search items (such as YouTube webpage URLs) into direct HTTPS audio-only stream URLs consumable by LibVLC, without downloading media files to disk, decoding video, or perturbing the frozen Audio and Vision agents.

---

## 2. Architecture & Pipeline

In accordance with the two-stage media architecture designed in Phase 8.9:

```
[Voice: "Play Starboy"]
         ↓
   [IntentRouter]
         ↓
   [Orchestrator]
         ↓
    [MediaAgent]
         ↓
[MediaSearchInterface] (Phase 8.10 - Flat metadata search)
  → Returns candidate MediaResult with canonical webpage URL (e.g. https://www.youtube.com/watch?v=34Na4j8AVgA)
         ↓
[MediaResolverInterface] (Phase 8.11 - NEW)
  ├── MockMediaResolver (deterministic offline stream generator)
  └── YouTubeMediaResolver (yt-dlp pure audio-only stream extractor)
         ↓
  → Returns enriched MediaResult with direct playable HTTPS audio stream MRL (googlevideo.com / mock stream)
         ↓
[MediaPlayerInterface] (SystemMediaPlayer / LibVLC --no-video) [Phase 8.12 integration target]
         ↓
    [Speakers]
```

---

## 3. Resolver Interface Contract

Defined in [`tools/media_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_resolver.py):

```python
class MediaResolverInterface(ABC):
    @abstractmethod
    def resolve(self, media_result: MediaResult) -> Optional[MediaResult]:
        """Resolve a MediaResult into a directly playable audio stream.
        
        Returns a new MediaResult instance with the playable direct HTTPS stream URL
        in source_url, or None if resolution fails or input is invalid.
        The original MediaResult is never mutated.
        """
        pass

    @abstractmethod
    def can_resolve(self, media_result: MediaResult) -> bool:
        """Check whether this resolver can handle the specified MediaResult."""
        pass
```

### Architectural Guarantees:
* **Immutability**: The input `MediaResult` is cloned; its original attributes are never modified.
* **Fail-Safe**: If resolution fails (network drop, DNS failure, missing format, malformed input), the method returns `None` cleanly without raising unhandled exceptions.
* **Zero Audio Hardware Access**: No dependencies on `sounddevice`, PortAudio, or native C drivers.

---

## 4. MockMediaResolver Behavior

Implemented in [`tools/media_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_resolver.py):
* **Deterministic & Zero-Network**: Generates predictable HTTPS stream URLs (e.g., `https://mock.aris.local/streams/<media_id>_audio.m4a`).
* **Metadata Enrichment**: Enriches the returned `MediaResult` with `stream_url`, `webpage_url`, `is_resolved=True`, `is_stream=True`, `format_id="mock_audio_140"`, and `audio_codec="aac"`.
* **Failure Simulation**: Supports `simulate_failure=True` and `fail_queries=[...]` for testing downstream error-recovery handlers without network dependencies.
* **Thread Safety**: Synchronized using `threading.Lock()` to prevent race conditions during concurrent resolutions.

---

## 5. YouTubeMediaResolver Behavior & yt-dlp Configuration

Implemented in [`tools/media_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_resolver.py):

### yt-dlp Extractor Configuration:
```python
{
    # Audio-only: M4A/AAC preferred for LibVLC compatibility, with Opus/WebM fallback
    "format": "bestaudio[ext=m4a]/bestaudio/ba",
    # Strict no-download policy
    "skip_download": True,
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "socket_timeout": 8.0,
    "cachedir": False,
}
```

### Execution Strategy:
* Uses `yt_dlp.YoutubeDL(ydl_opts).extract_info(clean_url, download=False)`.
* Zero subprocess or CLI invocation; operates purely via yt-dlp's in-process Python API.
* Checks URL compatibility via `can_resolve()` using regex validation against YouTube watch, short, and embed patterns.

---

## 6. Audio-Only Strategy & No-Download Verification

### Audio-Only Verification:
* The format selector `bestaudio[ext=m4a]/bestaudio/ba` explicitly resolves formats where `vcodec == "none"`.
* Benchmarking on real YouTube videos confirmed:
  - Format ID: `140`
  - Audio Codec: `mp4a.40.2` (AAC)
  - Video Codec: `none`
  - Container: `m4a`
* Zero video frames are transferred or decoded, drastically reducing CPU usage and bandwidth.

### Strict No-Filesystem-Download Verification:
* Verified in [`scratch/test_real_youtube_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_real_youtube_resolver.py) by snapshotting filesystem file counts before and after extraction:
  - Working directory (`.`): initial = 33 files, final = 33 files (0 files created).
  - Scratch directory (`scratch/`): initial = 153 files, final = 153 files (0 files created).
* `download=False` and `skip_download=True` completely prevent temporary media file creation.

---

## 7. Stream URL Validation & LibVLC Compatibility

Defined in `is_valid_stream_url(url: str) -> bool`:
1. **HTTPS Enforcement**: Must start with `https://`. Insecure HTTP and local file paths are strictly rejected.
2. **Watch Page Rejection**: Rejects canonical watch URLs (`youtube.com/watch`, `youtu.be/`, `youtube.com/shorts`) returned mistakenly as stream URLs.
3. **Search Page Rejection**: Rejects search engine query URLs.
4. **Structural LibVLC Compatibility**: Verified using native LibVLC ctypes bindings (`vlc.Instance("--no-video").media_new(stream_url)`). LibVLC successfully parsed the resolved stream MRL into a native media object without errors.

---

## 8. Metadata & Expiry Handling

The resolved `MediaResult` metadata dictionary preserves existing search tags and adds runtime stream parameters:

```python
{
    "provider": "youtube",
    "media_id": "34Na4j8AVgA",
    "webpage_url": "https://www.youtube.com/watch?v=34Na4j8AVgA",
    "stream_url": "https://rr5---sn-cvh7kney.googlevideo.com/videoplayback?expire=1791143981&...",
    "is_resolved": True,
    "is_stream": True,
    "format_id": "140",
    "audio_codec": "mp4a.40.2",
    "video_codec": "none",
    "container": "m4a",
    "expires_at": 1791143981.0,  # Epoch timestamp parsed from query params
}
```

---

## 9. Deterministic Test Results

Test Suite: [`scratch/test_media_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_resolver.py)  
Total Tests: **13** | Passed: **13** | Failed: **0** | Duration: **0.007s**

| Test | Description | Result |
| :--- | :--- | :---: |
| `test_interface_contract` | Subclassing & abstract compliance | **PASS** |
| `test_valid_mock_resolver_result` | Predictable mock HTTPS URL & metadata enrichment | **PASS** |
| `test_empty_input_handling` | None, empty, whitespace URLs return None cleanly | **PASS** |
| `test_invalid_input_handling` | Non-MediaResult objects return None | **PASS** |
| `test_malformed_media_result` | Missing titles or non-string URLs return None | **PASS** |
| `test_mock_resolver_failure_simulation` | Configured failures return None cleanly | **PASS** |
| `test_youtube_resolver_extraction_exception` | yt-dlp extractor crashes return None cleanly | **PASS** |
| `test_youtube_resolver_metadata_preservation` | Format ID, codec, expiry preserved without mutating original | **PASS** |
| `test_direct_https_validation_helper` | is_valid_stream_url accepts valid HTTPS streams | **PASS** |
| `test_reject_non_https_stream` | Rejects HTTP or local paths | **PASS** |
| `test_reject_youtube_watch_url_as_stream` | Rejects browser watch pages | **PASS** |
| `test_no_filesystem_download_options` | Enforces skip_download=True and download=False | **PASS** |
| `test_concurrent_resolutions` | 20 multi-threaded concurrent resolutions executed safely | **PASS** |

---

## 10. Real YouTube Resolution Results

Test Suite: [`scratch/test_real_youtube_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_real_youtube_resolver.py)

| Track | Canonical URL | Resolved Stream URL | Format ID | Codec | Latency | Status |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| **Starboy** | `youtube.com/watch?v=34Na4j8AVgA` | `https://rr3---sn-cvhelnlz.googlevideo.com/...` | `140` | `mp4a.40.2` (none) | 2.574s | **PASS** |
| **Bohemian Rhapsody** | `youtube.com/watch?v=fJ9rUzIMcZQ` | `https://rr1---sn-cvhelnll.googlevideo.com/...` | `140` | `mp4a.40.2` (none) | 2.407s | **PASS** |

### Performance Summary:
* **Minimum Resolution Latency**: 2.407s
* **Average Resolution Latency**: 2.490s
* **Maximum Resolution Latency**: 2.574s
* **Audio-only Verification**: `video_codec == "none"` verified on all tracks.
* **Filesystem Cleanliness**: 0 files created in root or scratch directory.

---

## 11. Regression Verification

All Phase 8 and Phase 7 test suites were executed sequentially via Python CLI:

| Test Suite | Purpose | Result |
| :--- | :--- | :---: |
| `scratch/test_media_search.py` | MediaSearch & MockMediaSearch contract | **PASS** (0.47s) |
| `scratch/test_media_player.py` | MediaPlayerInterface & MockMediaPlayer | **PASS** (0.12s) |
| `scratch/test_system_media_player.py` | Native LibVLC SystemMediaPlayer playback | **PASS** (2.02s) |
| `scratch/test_media_agent.py` | MediaAgent coordination unit tests | **PASS** (1.68s) |
| `scratch/test_real_media_agent.py` | MediaAgent + SystemMediaPlayer integration | **PASS** (2.35s) |
| `scratch/test_media_orchestrator.py` | IntentRouter + Orchestrator media routing | **PASS** (1.81s) |
| `scratch/test_real_media_orchestrator.py` | Orchestrator -> MediaAgent -> LibVLC | **PASS** (2.65s) |
| `scratch/test_voice_media_commands.py` | Voice media control parsing | **PASS** (1.77s) |
| `scratch/test_voice_media_real.py` | Live Faster-Whisper + LibVLC audio isolation | **PASS** (42.0s) |
| `scratch/test_live_voice_media_cycles.py` | 4 live voice cycles (play/pause/resume/stop) | **PASS** (31.0s) |
| `scratch/test_media_robustness.py` | 17 edge cases & unhandled exception boundaries | **PASS** (1.61s) |
| `scratch/test_media_concurrency.py` | 1,200 operations across 10 threads | **PASS** (1.30s) |
| `scratch/test_real_media_robustness.py` | LibVLC lifecycle transitions & post-release | **PASS** (3.23s) |
| `scratch/test_media_orchestrator_robustness.py` | Orchestrator failure recovery & TTS purity | **PASS** (6.30s) |
| `scratch/test_media_e2e.py` | Deterministic pipeline end-to-end | **PASS** (3.10s) |
| `scratch/test_media_e2e_stress.py` | 10 full cycles + 20 rapid play/stop cycles | **PASS** (11.0s) |
| `scratch/test_voice_media_e2e_coexistence.py` | Live voice cycles & PortAudio coexistence | **PASS** (11.0s) |
| `scratch/test_media_performance_and_stability.py` | 25-cycle profiling, memory leaks, 30 commands | **PASS** (11.0s) |
| `scratch/test_vision_agent.py` | Phase 7 VisionAgent with Moondream | **PASS** (13.0s) |
| `scratch/test_ocr.py` | Phase 7 OCR fallback handling | **PASS** (2.35s) |
| `scratch/test_media_resolver.py` | Phase 8.11 Deterministic resolver test suite | **PASS** (0.007s) |
| `scratch/test_real_youtube_resolver.py` | Phase 8.11 Real YouTube stream resolution | **PASS** (5.5s) |

---

## 12. Files Created & Modified

### Created:
* [`tools/media_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_resolver.py): Contains `MediaResolverInterface`, `MockMediaResolver`, `YouTubeMediaResolver`, and `is_valid_stream_url()`.
* [`scratch/test_media_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_resolver.py): Deterministic unit test suite.
* [`scratch/test_real_youtube_resolver.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_real_youtube_resolver.py): Real YouTube stream resolution test suite.
* [`reports/phase_8_11_media_stream_resolver.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_8_11_media_stream_resolver.md): Comprehensive phase report.

### Modified:
* None. (Production code in `tools/media_search.py`, `tools/media_player.py`, `agents/media_agent.py`, `core/orchestrator.py`, and `agent.py` remains 100% untouched).

---

## 13. Known Limitations

1. **Resolution Latency**: Stream extraction takes ~2.4–2.7s over real networks due to YouTube handshake and signature decryption. Caching resolved stream URLs is not recommended due to YouTube's 6-hour expiration parameter (`expire=...`).
2. **Phase 8.12 Dependency**: `MediaAgent` has not yet been wired to invoke `MediaResolverInterface`. Playback of resolved online streams will be connected in Phase 8.12.
3. **No Direct Raspberry Pi Testing**: Physical hardware validation will occur in Phase 11.

---

## 14. Recommendation for Phase 8.12

In Phase 8.12 (Orchestrator & MediaAgent Online Integration):
1. Inject `MediaResolverInterface` into `MediaAgent.__init__()` as an optional dependency (`media_resolver: Optional[MediaResolverInterface] = None`).
2. In `MediaAgent.play_query()`:
   - Call `self.media_search.search(query)` to obtain candidate tracks.
   - If `self.media_resolver` is present and `self.media_resolver.can_resolve(selected_track)`:
     - Call `resolved_track = self.media_resolver.resolve(selected_track)`.
     - If resolution fails, speak: `"Unable to load the audio stream for '<track>'."`
     - Otherwise pass `resolved_track.source_url` to `self.media_player.play(source)`.
   - If no resolver is injected, maintain current direct `selected_track.source_url` playback behavior (100% backward-compatible with Mock catalog).
3. In `agent.py`, instantiate `YouTubeMediaResolver` when online media is enabled.

---

## 15. Phase Status

**PASS**

All 13 success criteria have been satisfied. Phase 8.11 is complete and ready to commit.
