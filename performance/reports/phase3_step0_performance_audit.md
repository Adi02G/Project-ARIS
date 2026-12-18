# ARIS Phase 3 — Step 0: Performance Audit and Baseline Report

**Date:** 2026-12-18  
**Repository:** `D:\Projects 2026\ARIS\be-more-agent` (Commit checkpoint: `2dbd165`, Phase 1 + Phase 2 complete)  
**Machine-Readable Metrics:** [`phase3_baseline_metrics.json`](./phase3_baseline_metrics.json)  
**Mode:** Strictly read-only audit — zero application, firmware, configuration, or database modifications.

---

## 1. Test Environment, Workload & Methodology

| Parameter | Measured / Observed Value |
| :--- | :--- |
| **OS & Python** | Windows 11 (`10.0.26300`), Python `3.13.5` (`.\\venv\\Scripts\\python.exe`) |
| **CPU** | 13th Gen Intel Core i5-13450HX (16 logical cores) |
| **System RAM** | 16,068.7 MB total (`~1,266–1,576 MB` available during audit; 90–92% host memory load) |
| **GPU & VRAM** | NVIDIA GeForce RTX 3050 6GB Laptop GPU (`6,144 MiB` total, `5,994 MiB` free before LLM) |
| **Ollama Models** | `gemma3:1b` (`815 MB` disk, `877 MB` runtime, `100% GPU`, `num_ctx=2048`, `keep_alive=-1`); `moondream:latest` (`1.7 GB` disk, `1.3 GB` runtime in `num_gpu=0` CPU mode) |
| **STT / TTS / Wake** | `faster-whisper` (`tiny.en`, `int8`, `cpu_threads=1`); Piper (`piper/piper.exe` + `piper/en_GB-semaine-medium.onnx`, 76.7 MB); `openwakeword` (`wakeword.onnx`, `onnxruntime`) |
| **Warm-up & Runs** | Startup: `n=5` (cold temp DB); API/WS: `warmup=2, n=15`; LLM/Chat/TTS/STT: `warmup=1, n=5`; WakeWord frames: `warmup=5, n=30`; SQLite (`100` & `1,000` turns): `warmup=3, n=50`; Vision: 1 cold + `n=2` warm |

---

## 2. Current Architecture & Request Execution Flow

1. **FastAPI & Middleware ([`backend/server.py`](../../backend/server.py)):** Requests traverse body-size bounding (`_MaxBodySizeMiddleware`), sliding-window rate limits, CSRF/Origin guards, and credential validation before reaching REST/WebSocket handlers.
2. **REST `/api/chat` & `/api/audio/turn` ([`backend/server.py`](../../backend/server.py)):**
   - `/api/audio/turn` buffers uploaded audio to a temp file (`safe_upload_file`), acquires `AudioService._stt_lock`, runs blocking `AudioAgent.transcribe()` in `asyncio.to_thread()`, then invokes `_process_and_route_chat()`.
   - `_process_and_route_chat()` calls `await aris_bridge.process_message(...)` (acquires `self._lock`, spawns tracked daemon worker thread executing `Orchestrator.handle_request()`), waits for full LLM completion, **then sequentially calls** `await _synthesize_audio_url(...)` (`AudioService.synthesize_to_cache` -> `asyncio.to_thread(synthesize_wav)`), before sending `assistant_response`, `audio_url`, and returning HTTP JSON.
3. **Orchestrator & Intent Routing ([`core/orchestrator.py`](../../core/orchestrator.py), [`core/intent_router.py`](../../core/intent_router.py)):**
   - `IntentRouter.classify()` defaults to `use_llm_fallback=False` (0 ms regex classification, falls back to `GENERAL_LOCAL_QUERY` without duplicate LLM calls).
   - `MemoryManager.build_context()` pulls recent session turns and client memories with `PrivacyGuard` checks, constructs fenced prompt messages, streams chunks from `LLMManager.chat_stream()` (`gemma3:1b` via Ollama), emits `tts_enqueue_callback` per sentence (currently only collected into `ReplyAccumulator` in `ARISBridge`), and records the completed turn + triggers optional regex `FactExtractor` (`max_workers=1`).
4. **ESP32-S3 Pipeline ([`firmware/esp32_s3_aris/esp32_s3_aris.ino`](../../firmware/esp32_s3_aris/esp32_s3_aris.ino)):** Records 16 kHz PCM into PSRAM up to `MIC_MAX_SECONDS`, copies into a second multipart PSRAM buffer, blocks on `POST /api/audio/turn`, waits for WS `play_url`, then streams WAV via `GET /api/audio/{id}.wav` over single-direction I2S (`i2sMic.end()` before `i2sSpk.begin()`).

---

## 3. Baseline Measurements Summary

| Subsystem / Operation | Cold / First Run | Median (ms) | p95 (ms) | Runs |
| :--- | :---: | :---: | :---: | :---: |
| **Backend Headless Startup** (`ARISBridge` + `AudioService` + `create_app`) | 560.51 ms | **283.82 ms** | 560.51 ms | `n=5` |
| `GET /api/health` | — | **16.57 ms** | 29.19 ms | `n=15` |
| `GET /api/status` (Ollama reachable) | — | **25.03 ms** | 32.54 ms | `n=15` |
| `ARISBridge._probe_ollama` (when Ollama unreachable) | — | **312.06 ms** | 313.44 ms | `n=3` |
| `GET /api/auth/csrf` / `POST /api/auth/ws-ticket` | — | **6.29 / 5.33 ms** | 8.89 / 11.98 ms | `n=15` |
| WebSocket RTT (`/ws/web` ping, `/ws/device` heartbeat) | — | **0.46 / 0.49 ms** | 1.02 / 0.74 ms | `n=15` |
| **LLM `gemma3:1b` TTFT** (`chat_stream`, 100% GPU) | — | **87.77 ms** | 139.81 ms | `n=5` |
| **LLM `gemma3:1b` Total Generation** (~78 chars avg) | 2,600.73 ms | **216.01 ms** | 274.29 ms | `n=5` |
| **Chat E2E (`/api/chat`, `speak=false`)** | — | **300.55 ms** | 501.09 ms | `n=5` |
| **Chat E2E (`/api/chat`, `speak=true`)** | — | **2,713.35 ms** | 2,861.29 ms | `n=5` |
| **Piper TTS `synthesize_wav`** (6 words, fresh `piper.exe`) | — | **2,535.29 ms** | 3,456.58 ms | `n=5` |
| **Piper TTS `synthesize_wav`** (29 words, 570 KB WAV) | — | **2,676.39 ms** | 4,534.16 ms | `n=5` |
| **Audio WAV Download** (`GET /api/audio/{id}.wav`, ~91–570 KB) | — | **9.53 ms** | 25.18 ms | `n=5` |
| **Faster-Whisper STT** (`tiny.en`, `int8`, 3.88s speech WAV) | **6,934.91 ms** | **614.71 ms** (16kHz) | 749.70 ms | `n=5` |
| **OpenWakeWord** (`wakeword.onnx`, load vs 80ms frame) | 1,674.74 ms | **1.71 ms/frame** | 2.25 ms | `n=30` |
| **Moondream Vision** (`num_gpu=0` CPU forced in bridge) | **14,330.68 ms** | **1,758.99 ms** | 2,229.02 ms | `1c+2w` |
| **Camera Disk Save + PIL 180-deg Rotate** (640x480 JPEG) | — | **15.95 ms** | 20.40 ms | `n=10` |
| **SQLite Write (`record_conversation_turn` @ 1,000 rows)** | — | **0.09 ms** | 0.18 ms | `n=50` |
| **SQLite Context (`build_context` 10 turns + 25 memories)** | — | **0.32 ms** | 0.45 ms | `n=50` |

---

## 4. Measured Bottlenecks (Ranked by End-User Impact)

### Priority 1 (Critical): Per-Turn Subprocess Reload in Piper TTS (`~2,535 ms` / 89% of Voice Reply Latency)
- **Evidence:** [`agents/audio_agent.py`](../../agents/audio_agent.py) (`synthesize_wav` & `AudioAgent.speak`) invokes `subprocess.Popen([piper_bin, "--model", ...])` on every synthesis call, reloading `piper/en_GB-semaine-medium.onnx` (76.7 MB) from scratch. Comparing `/api/chat` shows `speak=false` completes in **300.55 ms** median while `speak=true` takes **2,713.35 ms** median — adding **~2.41s (~9x slowdown)** even for a 6-word reply, and `p95` reaches **4.53s** on 29-word replies.
- **Secondary effect:** [`_process_and_route_chat()`](../../backend/server.py#L725-L765) waits for the full LLM response + synchronous full-text TTS synthesis before returning `assistant_response` / `APIChatResponse`, discarding sentence-level streaming overlap.

### Priority 2 (High): Moondream Vision Forced CPU-Only + 2m Eviction (`14.33s` Cold / RAM Exhaustion Risk)
- **Evidence:** [`backend/aris_bridge.py`](../../backend/aris_bridge.py#L187-L191) forces `"num_gpu": 0` and `"keep_alive": "2m"` on `moondream:latest`. During the audit, `ollama ps` confirmed `moondream` consumed **1.3 GB of system RAM (`100% CPU`)** while RTX 3050 retained **5,039 MiB of free VRAM (`0% GPU util`)**. With Windows system RAM already at 90–92% utilization (`1.27–1.58 GB` free), CPU offloading causes **14.33s cold load latency** and explains real-world `available system memory is too low` vision guard failures observed during prior Web UI testing. Additionally, `SystemCamera` with `rotation=180` writes JPEG to disk and re-opens/rotates via PIL (`15.95 ms` extra disk churn per frame).

### Priority 3 (High): Cold-Start `Faster-Whisper` Model Loading on First Voice Turn (`6.93s` Stall)
- **Evidence:** [`AudioService.initialize()`](../../backend/audio_service.py#L105-L110) leaves `self._whisper_model = None`, deferring `WhisperModel("tiny.en", compute_type="int8")` initialization until the first STT request (**6,934.91 ms** cold vs **614.71 ms** warm). Furthermore, `agents/audio_agent.py` hardcodes `MKL_NUM_THREADS=1` and `cpu_threads=1` on a 16-core CPU (`i5-13450HX`) and imports `faster_whisper` / loads CTranslate2 lazily inside the locked audio request.

### Priority 4 (Medium): Blocking `_probe_ollama()` TCP Connect on Event Loop in `/api/status` & Sequential `/api/audio/turn` Stage Chain
- **Evidence:** [`ARISBridge._probe_ollama()`](../../backend/aris_bridge.py#L823-L830) performs a synchronous `socket.connect_ex` (`timeout=0.3s`) on the FastAPI event loop thread inside `GET /api/status`. When Ollama is unreachable, every status poll stalls the entire async event loop for **312.06 ms** (`median`). Additionally, `/api/audio/turn` runs STT (`615 ms`) -> Orchestrator+LLM (`301 ms`) -> Piper TTS (`2,535 ms`) strictly serially (`~3.45s` warm HTTP hold time).

### Priority 5 (Low / Hardware-Bound): ESP32-S3 Two-Buffer PSRAM Allocation & Non-Streaming Voice Turn
- **Evidence:** [`captureAndUploadVoiceTurn()`](../../firmware/esp32_s3_aris/esp32_s3_aris.ino#L208-L343) captures all audio into `wavBuf` in PSRAM, stops capture, allocates a second full multipart `payload` buffer copying `head + wavBuf + tail`, and executes a single synchronous `POST /api/audio/turn` before awaiting `play_url`. Actual Wi-Fi/PSRAM timing could not be measured without the board attached.

---

## 5. CPU, RAM, GPU VRAM & Subsystem Analysis

- **Process Memory Growth (`.\venv\Scripts\python.exe`):** `13.23 MB` (base) -> `135.42 MB` (backend init) -> `237.95 MB` (+`Faster-Whisper tiny.en int8`) -> `306.42 MB` (+`OpenWakeWord` ONNX). Python RSS is lean (~306 MB); host memory pressure (`90–92%`) comes from desktop apps + Ollama CPU weights when `moondream` (`1.3 GB`) is loaded on CPU.
- **GPU Utilization:** `gemma3:1b` (`877 MB`, 100% GPU) achieves **87.77 ms** median TTFT and **216.01 ms** median generation while leaving **5,039 MiB** free VRAM on RTX 3050 6GB.
- **Audio Pipeline:** Warm 3.88s audio transcription runs in **614.71 ms** (`16 kHz`) / **605.88 ms** (`22.05 kHz`) — `0.16x` real-time. OpenWakeWord consumes **1.71 ms** inference + **0.11 ms** resampling per 80ms frame (`~2.3%` of a single core's real-time budget). Piper TTS is the dominant audio cost (**2,535 ms** median).
- **SQLite & Backend:** Live `data/aris_memory.db` (`204,800` bytes: 8 sessions, 873 turns, 1 memory, 0 sensor events) and seeded 1,000-turn benchmarks run in **0.09 ms** write and **0.32 ms** `build_context` (`O(1)` scaling across 100 -> 1,000 turns thanks to existing v2/v3 composite indexes). WebSocket RTTs are **< 0.5 ms**.

---

## 6. Files Created / Inspected (Step 0)
- **Created Deliverables:**
  - [`performance/reports/phase3_step0_performance_audit.md`](./phase3_step0_performance_audit.md) (this report)
  - [`performance/reports/phase3_baseline_metrics.json`](./phase3_baseline_metrics.json) (full raw samples, percentiles, metadata)
- **Existing Application Files Modified:** **None** (`git status` application changes = 0).

---

## 7. Prioritized Phase 3 Optimization Roadmap & Risks

| Order | Target Optimization | Expected Impact | Regression & Security Risks |
| :---: | :--- | :--- | :--- |
| **Step 1** | **Persistent in-process / pooled Piper TTS runtime** (`piper-tts` / persistent Piper worker preserving Step 6 allowlist & path validation) + optional non-blocking/early TTS dispatch | Cut `/api/chat (speak=true)` & voice turn latency from **~2.7s -> ~0.4–0.6s** (`~2.1s+` saved per turn) | Must preserve Step 6 `resolve_piper_voice_model` allowlist/symlink checks, Step 4 owner-bound `AudioCache`, and subprocess reaping on timeout/interrupt |
| **Step 2** | **Non-blocking async/cached `_probe_ollama()` + background/optional startup warmup for `Faster-Whisper` (`cpu_threads=2..4`) & `gemma3:1b`** | Eliminate **312 ms** event-loop stalls on `/api/status` & eliminate **6.93s** cold STT / **2.60s** cold LLM delay on first request | Background warmup must not block `uvicorn` startup health checks or violate Step 5 `_TurnContext` single-worker locking |
| **Step 3** | **GPU-accelerated `moondream` option (`num_gpu` auto/configurable instead of forced `0` when VRAM > 2.5 GB) + in-memory OpenCV rotation (`cv2.rotate`)** | Reduce cold/warm Moondream inference dramatically (`14.33s` CPU load -> GPU) and avoid **1.3 GB** system RAM pressure & redundant JPEG disk re-encoding | Must preserve `min_ram_mb` OOM guard cleanly and handle GPUs with limited VRAM gracefully (fallback to CPU if needed) |
| **Step 4** | **Text-first response delivery + async/pipelined TTS & WAV cache prefetch in Web UI / ESP32-S3** | Deliver text UI reply in **~300 ms** instead of blocking on TTS (`~2.7s`), overlap first-sentence TTS while streaming | Must preserve private per-client WS routing, owner-bound `audio_url`, and existing ESP32 `/api/audio/turn` JSON compatibility |

---

## 8. Limitations & Untested Hardware Paths
- Physical **ESP32-S3** board (`INMP441` + `Wi-Fi` PSRAM multipart POST + `MAX98357A` HTTPS streaming playback) and physical webcam **OpenCV VideoCapture** frame acquisition were not attached during this benchmark; Step 0 substituted PIL rotation micro-benchmarks and loopback Python simulator/API metrics.

**Recommended Phase 3 — Step 1:** Persistent / low-latency **Piper TTS synthesis + non-blocking TTS caching/pipelining** (eliminating the ~2.5s per-turn `piper.exe` process respawn overhead while preserving all Phase 1–2 Step 6 path security and cache ownership controls).
