# ARIS Phase 3 — Step 2: Moondream Vision GPU Optimization Report

**Date:** 2026-12-18
**Repository:** `D:\Projects 2026\ARIS\be-more-agent`
**Hardware:** Windows 11 (`10.0.26300`), 16 GB RAM (`16068.7 MB`), `NVIDIA GeForce RTX 3050 6GB Laptop GPU` (`6144 MiB` VRAM, Driver `596.08`, CUDA `13.2`), Ollama `0.40.21`, Python `3.13.5`
**Metrics File:** [phase3_step2_moondream_metrics.json](phase3_step2_moondream_metrics.json)

---

## 1. Summary of Changes Implemented (Step 2E)

1. **Automatic GPU allocation with validated override** (`backend/aris_bridge.py`):
   - Added `_resolve_vision_num_gpu(runtime_cfg)` reading `ARIS_VISION_NUM_GPU` (env) or `config.vision_num_gpu`.
   - Returns `None` by default (omitting `num_gpu` so Ollama uses automatic GPU allocation).
   - Accepts validated integers in `[-1, 1000]` (preserving explicit CPU-only `0` mode) and ignores invalid strings, booleans, floats, or out-of-range values with a warning.
   - Removed the hardcoded `"num_gpu": 0` in `_build_vision_agent()` while preserving `"keep_alive": "2m"` and `min_ram_mb` behavior.
2. **Top-level `keep_alive` propagation** (`core/vision_models.py`):
   - Added `_prepare_chat_options(options)` to copy inference options and extract `"keep_alive"` (converting integer-like strings while preserving durations like `"2m"`).
   - Passed `keep_alive` as a top-level argument to `self._client.chat(...)` without mutating `self.options`.
   - Verified live via `ollama ps`: `moondream:latest` now shows `UNTIL: About a minute from now` instead of falling back to the 4–5 minute default.
3. **Narrowly scoped, serialized CPU fallback** (`core/vision_models.py`):
   - Added `_is_gpu_allocation_error(exc)` matching genuine CUDA/VRAM/GPU allocation and OOM `ollama.ResponseError` failures while rejecting non-GPU failures (`401`, `403`, `404`, `422`, invalid image/decode errors, malformed requests, generic 500s, `ConnectionError`, `TimeoutError`).
   - Retries once with `num_gpu=0` inside `self._fallback_lock` so concurrent GPU OOMs cannot multiply CPU allocations.
   - Logs a sanitized fallback reason without exposing prompts or image paths.
   - Preserves the original `ResponseError` if CPU fallback also fails, and leaves `self.options` unmodified so subsequent calls return to GPU mode.
4. **Bounded TTL availability cache** (`core/vision_models.py`):
   - Added thread-safe `is_available(force_refresh=False)` caching only `True` results for `DEFAULT_AVAILABILITY_TTL_SECONDS = 30.0` (configurable, `0` disables caching).
   - Serializes refresh calls under `self._availability_lock` to prevent duplicate concurrent `list()` probes.
   - Never caches `False` results; exposes `invalidate_availability_cache()` and invalidates automatically on connection/model errors (`_is_availability_invalidating_error`), leaving the cache intact on invalid-image `400` errors.
5. **Ownership-aware model lifecycle unload** (`core/vision_models.py`, `backend/aris_bridge.py`):
   - Added `OllamaVisionModel.unload(timeout=2.0, force=False, closing=False)` with active-inference tracking (`self._active_inferences` + `Condition`). Skips unload if an inference is still active, targets strictly `self.model_name` via `keep_alive=0`, skips network calls if never loaded, and is idempotent.
   - Tracked `self._owns_vision_model` in `ARISBridge` (`False` for externally injected orchestrators, `True` when initialized by `ARISBridge.initialize()`).
   - Protected `ARISBridge.shutdown()` with `self._shutdown_lock`, skipping unload if a timed-out worker is still running, preserving `camera.release()`, and never unloading `gemma3:1b` or other components' models.
6. **In-memory OpenCV camera rotation** (`tools/camera.py`):
   - In `SystemCamera.capture_frame()`, rotates `frame` in memory before `cv2.imwrite()` using `cv2.rotate`:
     - `90°` → `cv2.ROTATE_90_COUNTERCLOCKWISE` (matches PIL CCW convention)
     - `180°` → `cv2.ROTATE_180`
     - `270°` → `cv2.ROTATE_90_CLOCKWISE`
   - Preserves Pillow disk fallback only for arbitrary non-90° angles or `rpicam-still` output.

---

## 2. Files Modified / Created

- Modified: [core/vision_models.py](../../core/vision_models.py)
- Modified: [backend/aris_bridge.py](../../backend/aris_bridge.py)
- Modified: [tools/camera.py](../../tools/camera.py)
- Created: [backend/tests/test_phase3_step2_moondream_perf.py](../../backend/tests/test_phase3_step2_moondream_perf.py)
- Created: [performance/reports/phase3_step2_moondream_metrics.json](phase3_step2_moondream_metrics.json)
- Created: [performance/reports/phase3_step2_moondream_audit.md](phase3_step2_moondream_audit.md)

Unrelated modules (Piper TTS, ESP32 firmware, auth/security layers, `.env`, secrets) were not modified.

---

## 3. Before / After Benchmark Comparison

Workload: `640x480` JPEG (`quality=90`), prompt `"Describe what you see in detail."`, `warmup=3`, `n=20` warm measured runs.

| Metric | Pre-Impl CPU (`num_gpu=0`) | Post-Impl Auto GPU (`keep_alive="2m"`) | Improvement |
| --- | ---: | ---: | ---: |
| Moondream cold load + infer | `14,298.184 ms` | `4,660.030 ms` | **3.07× faster** |
| Moondream warm median (`n=20`) | `2,687.072 ms` | **`569.453 ms`** | **4.72× faster** |
| Moondream warm p95 (`n=20`) | `4,249.976 ms` | **`760.290 ms`** | **5.59× faster** |
| Camera 180° rotation median (`n=20`) | `18.883 ms` (PIL disk) | **`1.042 ms`** (`cv2.rotate` in-memory) | **18.12× faster** |
| `is_available()` median | `75.567 ms` (`client.list()`) | **`0.000 ms`** (cached hit; cold `47.018 ms`) | Eliminates per-turn probe |
| VRAM used (with `gemma3:1b`) | `949 MiB` (`moondream` 100% CPU) | `3,277 MiB` / `6,144 MiB` (`2,725 MiB` free) | Both `100% GPU`, 0 OOMs |
| System RAM after load (`avail_phys_mb`) | `1,171.1 MB` (`92%` load) | `1,322.5 MB` (`91%` load) | Reduced pressure |
| GPU utilization during warm runs | `0%` | `34–96%` (median ~`90%`) | GPU properly utilized |
| CPU fallback count | N/A | `0` | 0 fallbacks / 0 errors |

*Measurement notes:* `gemma3:1b` was loaded with `CONTEXT=16384` (`974 MB` VRAM) during the post-implementation run (vs `CONTEXT=2048`, `877 MB` in pre-impl), and both models still fit comfortably at `3,277–3,279 MiB` total (`2,723–2,725 MiB` free). `psutil` is not installed in `venv`, so post-impl `process_rss_mb` was omitted in favor of OS `GlobalMemoryStatusEx` (`avail_phys_mb` / `memory_load_pct`).

---

## 4. Gemma Coexistence & Lifecycle Verification

- **`ollama ps` during co-residency:**
  - `gemma3:1b`: `974 MB`, `100% GPU`, `16384` ctx, `Forever`
  - `moondream:latest`: `1.2 GB`, `100% GPU`, `2048` ctx, `About a minute from now`
- **Alternating (`n=5` pairs):** Gemma median `83.652 ms` (p95 `360.762 ms`); Moondream median `667.920 ms` (p95 `695.233 ms`); `alternating_errors: []`.
- **Simultaneous (`n=3` pairs, 2 threads):** Wall times `1,040.234 ms`, `524.214 ms`, `604.969 ms` (Gemma `145.373–671.099 ms`, Moondream `523.166–1,036.215 ms`); `simultaneous_errors: []`.
- **Unload (`vm.unload(timeout=2.0, closing=True)`):** Returned `True` in `13.436 ms`. After unload, `ollama ps` showed only `gemma3:1b` (`974 MB`, `100% GPU`, `Forever`), and VRAM returned from `3,279 MiB` to `1,101 MiB` (`4,901 MiB` free).

---

## 5. Test & Security Regression Results

| Suite | Command Context | Result | Duration |
| --- | --- | --- | ---: |
| `backend/tests/test_phase3_step2_moondream_perf.py` | sandbox | **20/20 PASS** | `8.403s` |
| `scratch/test_vision_memory_safety.py` | sandbox | **7/7 PASS** | `3.402s` |
| `scratch/test_system_camera.py` | sandbox | **6/6 PASS** (TEST 6 physical webcam skipped) | — |
| `backend/tests/test_phase3_step1_piper_perf.py` | host (`BypassSandbox`) | **5/5 PASS** | `7.802s` |
| `backend/tests/test_phase2_step6_piper_security.py` | host (`be-more-agent` cwd) | **11/11 PASS** | `2.823s` |
| `backend/tests/test_phase2_step1_tool_security.py` + `test_phase2_step5_worker_safety.py` | host (`be-more-agent` cwd) | **17/17 PASS** | `2.241s` |
| `test_phase1_backend.py`, `test_step3_security.py`, `test_step4_firmware.py`, `test_phase2_step2_csrf_ws.py`, `test_phase2_step3_rate_limit.py`, `test_phase2_step4_media_status.py`, `test_phase2_step7_tls_transport.py` | host (`be-more-agent` cwd) | **40/40 PASS** | `29.901s` |

*Note:* Running `test_phase2_step6_piper_security.py` from the parent workspace root initially failed `test_10` due to relative `'piper'` binary lookup; rerunning from `be-more-agent` cwd passed 11/11.

---

## 6. Remaining Limitations

1. **Physical webcam test (`TEST 6`)**: Skipped (no physical webcam attached on index 0).
2. **Uncached cold load from disk**: First-ever OS cold disk load into CUDA/VRAM can still take longer (~`51.9s` observed uncached in Step 2C vs `4.66s` page-cached here).
3. **Process-level RSS**: `psutil` is not installed in `venv`, so only OS-wide RAM stats were collected in the post-implementation benchmark.
4. **Live GPU OOM fault injection**: CPU fallback was thoroughly verified via deterministic unit tests (including concurrency serialization and error preservation), since real RTX 3050 VRAM had `2,725 MiB` headroom and did not OOM naturally.
5. **External `OllamaVisionModel` instances**: Desktop `agent.py` and standalone root `server.py` also construct `OllamaVisionModel`; they automatically inherit the `keep_alive`, fallback, availability cache, and `unload()` improvements, while `ARISBridge` only unloads the instance it owns.
