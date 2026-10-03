# ARIS Phase 8.2: Media Search & Resolver Architecture Report

**Status:** COMPLETE (PASS)  
**Date:** 2026-10-03  
**Scope:** Media Search Abstraction, `MediaResult` Data Model, and `MockMediaSearch`  
**Protected Modules:** `AudioAgent` (FROZEN), `Orchestrator`, `IntentRouter`, `VisionAgent`, `MediaPlayerInterface`.

---

## 1. Existing Media-Search Audit

Prior to implementation, a thorough scan of the entire repository was conducted to inspect existing search and media-related code:
* **Existing Search:** `tools/web_search.py` provides `WebSearchTool` (Tavily AI Search with Brave/DDGS fallback). This tool is built specifically for textual knowledge synthesis and fact retrieval, returning plain web page summaries rather than audio stream URIs or media containers.
* **YouTube/Media Utilities:** No existing YouTube search, YouTube downloader, or media resolver utilities existed anywhere in the repository.
* **Stream Handling:** No URL-to-stream decoders or audio stream extractors are currently present.
* **Audit Finding:** A dedicated media resolution contract was required that returns structured media items without duplicating general web search or coupling to textual LLM summarizers.

---

## 2. MediaResult Design

`MediaResult` is implemented in [`tools/media_search.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_search.py) as a Python standard-library `@dataclass`. It defines a clean, minimal representation of a resolved media track or stream:

```python
@dataclass
class MediaResult:
    title: str
    artist_or_channel: str
    source_url: str
    source_type: str  # e.g. "youtube", "direct_audio", "stream", "mock"
    duration: Optional[float] = None
    thumbnail_url: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
```

### Key Attributes:
* **`title`**: Human-readable name of the song or stream.
* **`artist_or_channel`**: Musician, band, creator, or broadcasting channel.
* **`source_url`**: Direct playback URL or stream URI (ready to be passed to a `MediaPlayerInterface`).
* **`source_type`**: Origin identifier distinguishing playback protocols and providers.
* **`duration`**: Optional duration in seconds (floats/ints), supporting track progress or `None` for live streams.
* **`thumbnail_url`**: Optional image URL for displaying album artwork on visual displays or web UI.
* **`metadata`**: Extensible dictionary for optional provider data (e.g. album name, release year, view count).
* **`to_dict()`**: Built-in serialization for logging, REST APIs, or IPC messaging.

---

## 3. MediaSearchInterface Design

The `MediaSearchInterface` abstract base class provides the hardware- and backend-agnostic search contract:

```python
class MediaSearchInterface(ABC):
    @abstractmethod
    def search(self, query: str, limit: int = 5) -> List[MediaResult]:
        pass
```

### Architectural Constraints Enforced:
* **Zero Audio Hardware Coupling:** No imports of `sounddevice`, `pyaudio`, `OpenCV`, or Raspberry Pi GPIO.
* **Zero Player Coupling:** Decoupled from `tools/media_player.py`. Search simply resolves metadata and playable URLs without knowing how playback is executed.
* **Zero Network Assumption:** The interface definition itself has no network transport dependencies, allowing offline mocks and caching decorators.

---

## 4. MockMediaSearch Behavior

`MockMediaSearch` provides deterministic, zero-network resolution for offline testing and validation:
* **Curated Offline Catalog:** Pre-seeded with tracks from diverse artists:
  - `"Starboy"` $\rightarrow$ The Weeknd ft. Daft Punk
  - `"Blinding Lights"` $\rightarrow$ The Weeknd
  - `"Bohemian Rhapsody"` $\rightarrow$ Queen
  - `"Radio Ga Ga"` $\rightarrow$ Queen
* **Search Mechanics:** Supports exact substring matching and tokenized multi-keyword intersection matching across `title` and `artist_or_channel`.
* **Deterministic Results:** Running queries like `"Starboy"` or `"Queen"` always returns the exact same structured `MediaResult` list with exact durations and mock URLs.
* **Limit Enforcement:** Automatically clamps limits (`limit >= 1`) to bound result payloads.

---

## 5. Real Resolver Feasibility Assessment

An investigation was conducted into implementing a real YouTube resolver with current repository dependencies (`requests`, `httpx`, `av`, `numpy`, `scipy`, `sounddevice`):

* **Direct Web Scraping / Requests:**
  Attempting to resolve YouTube streams using plain `requests` or `httpx` is fragile. YouTube continually updates player JavaScript, cipher algorithms (n-sig / player deobfuscation), and throttling mechanisms. Raw HTTP scraping without dedicated cipher decoding cannot yield stable audio stream links (`googlevideo.com` URLs).
* **Audio-Only Streaming Requirements:**
  For low-power Raspberry Pi 5 operation, video decoding must never occur during music playback. Extracting direct Opus/M4A audio-only streams requires format selection flags (`-f bestaudio/ba`).
* **Conclusion:**
  A real YouTube resolver requires `yt-dlp`. `yt-dlp` is actively maintained, handles YouTube cipher decryption, and can extract raw audio stream URLs on the fly (`yt-dlp -g -f bestaudio`) in ~0.5–1.0s without downloading files to disk.

---

## 6. Required Future Dependencies

No dependencies were installed in Phase 8.2. For subsequent real implementation phases, the following dependencies will be required:

| Dependency | Purpose | Target Phase | Notes |
|---|---|---|---|
| `yt-dlp` | YouTube metadata resolution & direct audio stream extraction | Phase 8.3 / Phase 8.4 | Pure Python package; extracts stream URLs without downloading video |
| Headless audio engine (e.g., `mpv` / subprocess) | Out-of-process stream playback | Phase 8.3 | Completely decoupled from PortAudio stream |

---

## 7. Input Validation

`MockMediaSearch` rigorously validates all incoming query inputs:
* **Non-string types (`None`, `int`, `list`):** Safely handled without raising exceptions; returns `[]`.
* **Empty strings (`""`):** Returns `[]`.
* **Whitespace-only strings (`"   \t\n  "`):** Stripped and returns `[]`.
* **Extreme-length queries (`> 500 characters`):** Rejection guard prevents ReDoS or memory allocation abuse; returns `[]`.
* **No Match Queries:** Returns `[]` gracefully.

---

## 8. Test Results

The test suite in [`scratch/test_media_search.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_search.py) was executed:

| Test ID | Description | Result |
|---|---|---|
| **Test 1** | Abstract Base Class enforcement (cannot instantiate directly or incomplete subclass) | **PASS** |
| **Test 2** | `MediaResult` attributes, defaults, and `to_dict()` serialization | **PASS** |
| **Test 3** | `MockMediaSearch` conforms to `MediaSearchInterface` contract | **PASS** |
| **Test 4** | Known queries (`"Starboy"`, `"Bohemian Rhapsody"`) return exact metadata | **PASS** |
| **Test 5** | Unknown query returns empty list safely | **PASS** |
| **Test 6** | Empty string query returns empty list | **PASS** |
| **Test 7** | Whitespace, None, non-string types, and extreme queries handled cleanly | **PASS** |
| **Test 8** | Multiple results represented and limit parameter respected | **PASS** |
| **Test 9** | All result fields adhere strictly to typed specifications | **PASS** |
| **Test 10** | Socket interception confirms zero network access during searches | **PASS** |
| **Test 11** | AST module inspection confirms zero audio hardware dependencies | **PASS** |
| **Test 12** | AST inspection confirms zero dependency on `MediaPlayer` | **PASS** |
| **Test 13** | Concurrent search stress test (10 threads, 1500 searches) | **PASS** |

**Summary:** 13/13 tests passed (100%).

---

## 9. Regression Results

All existing test suites were executed to verify zero regression across existing subsystems:

| Test Suite | File | Status | Notes |
|---|---|---|---|
| Phase 8.1 Media Player | `scratch/test_media_player.py` | **PASS** | All 13 tests passed |
| Phase 7.2 Mock Camera | `scratch/test_mock_camera.py` | **PASS** | Tests A–E passed |
| Phase 7.7 System Camera | `scratch/test_system_camera.py` | **PASS** | Tests 1–7 passed (single capture reuse) |
| Phase 7.3 Vision Model Interface | `scratch/test_vision_model_interface.py` | **PASS** | Tests 1–6 passed |
| Phase 7.4 Ollama Vision Model | `scratch/test_ollama_vision_model.py` | **PASS** | Tests A–D passed (Moondream offline) |
| Phase 7.5 Vision Agent | `scratch/test_vision_agent.py` | **PASS** | Tests 1–7 passed (routing & inference) |
| Phase 7.6 OCR Interface | `scratch/test_ocr.py` | **PASS** | Tests 1–9 passed |
| Phase 7.7 Production Vision Integration | `scratch/test_vision_integration.py` | **PASS** | Tests 1–8 passed |
| Phase 7.8 Voice → Vision → Voice | `scratch/test_voice_vision_voice.py` | **PASS** | Steps 1–8 passed |

**Summary:** All 9 regression test suites passed (100%).

---

## 10. AudioAgent Isolation Verification

* **PortAudio Stream Isolation:** `tools/media_search.py` imports only `abc`, `dataclasses`, and `typing`.
* **Zero Hardware Usage:** No audio APIs (`sounddevice`, `pyaudio`, `ALSA`) are imported or called.
* `AudioAgent`'s in-process PortAudio stream remains completely untouched and isolated.

---

## 11. Files Created
1. [`tools/media_search.py`](file:///d:/Projects%202026/ARIS/be-more-agent/tools/media_search.py) — `MediaResult`, `MediaSearchInterface`, and `MockMediaSearch`.
2. [`scratch/test_media_search.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_media_search.py) — 13-part test suite.
3. [`reports/phase_8_2_media_search.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_8_2_media_search.md) — Phase 8.2 validation report.

---

## 12. Files Modified
**None.**  
Zero existing production files, agent files, or core files were altered.

---

## 13. Dependencies Added
**None.** (Zero pip installations).

---

## 14. Recommended Phase 8.3 Design

### Phase 8.3: Isolated Media Stream Pipeline & Out-of-Process Player Prototype
1. **Out-of-Process Playback Prototype:** Implement a concrete `MediaPlayerInterface` backend that launches an isolated OS process (e.g. headless `mpv` with IPC or a dedicated child worker) so playback can never interfere with `AudioAgent`'s in-process PortAudio stream.
2. **`yt-dlp` Search/Resolver Integration:** Add optional `YouTubeMediaSearch(MediaSearchInterface)` that queries `yt-dlp` for direct audio streaming URLs.
3. **Keep `MediaAgent` and `Orchestrator` decoupled** until the player backend and resolver pipeline are thoroughly validated in isolation.
