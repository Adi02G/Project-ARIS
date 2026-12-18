# ARIS Phase 3 — Step 3E: Faster-Whisper STT Optimization Report

**Date:** 2026-12-18
**Repository:** `D:\Projects 2026\ARIS\be-more-agent`
**Hardware:** Windows 11 (`10.0.26300`), Intel i5-13450HX (16 logical cores), 16 GB RAM (`16068.7 MB`), Python `3.13.5`
**Metrics File:** [phase3_step3_whisper_metrics.json](phase3_step3_whisper_metrics.json)

---

## 1. Architecture & Implementation Changes

1. **Configurable CPU threading with safe fallback** ([agents/audio_agent.py](../../agents/audio_agent.py)):
   - Added `default_whisper_cpu_threads()` (`min(4, max(1, os.cpu_count() or 2))`), `resolve_whisper_cpu_threads()` (validates `ARIS_WHISPER_CPU_THREADS` or constructor arg in `[1, 8]`, safely rejects booleans/floats/strings/out-of-range values), and `_build_whisper_thread_candidates()` (ordered fallback from configured count through `2` and `1`).
   - Added `_is_thread_count_init_error()` so only genuine thread-count initialization failures fall back to lower thread counts; unrelated errors propagate cleanly.
   - Preserved `tiny.en`, `device="cpu"`, `compute_type="int8"`, `MKL_DISABLE_FAST_MM=1`, and `MKL_NUM_THREADS=1`.
   - Preserved `local_files_only=True` first with controlled cache-miss fallback (`_is_local_cache_miss_error`).
2. **Validated `beam_size` configuration** ([agents/audio_agent.py](../../agents/audio_agent.py)):
   - Added `resolve_whisper_beam_size()` supporting `ARIS_WHISPER_BEAM_SIZE` (allowed: `5` default, `1` fast alternative; rejects unsupported/malformed values safely and defaults to `5`).
   - Passed `beam_size=self.whisper_beam_size` explicitly while preserving `condition_on_previous_text=False`, `vad_filter=True`, `vad_threshold=0.70`, and `DEFAULT_WHISPER_INITIAL_PROMPT`.
3. **Thread-safe persistent model lifecycle & CLI caching** ([agents/audio_agent.py](../../agents/audio_agent.py)):
   - Added `_whisper_infer_lock` (serializes lazy init and inference even for direct `AudioAgent.transcribe()` callers such as `api/routes.py` and desktop `agent.py`).
   - Added `_whisper_lifecycle_lock` + `_whisper_cond` tracking `_whisper_active_calls`, `_whisper_unloading`, and `_whisper_closing`.
   - Implemented `preload_whisper()` and `unload_whisper(timeout=5.0, closing=False)`: never unloads while inference is active, allows reinitialization after non-closing unload, rejects new work when closing, and is idempotent.
   - Cached `whisper.cpp` CLI existence check once thread-safely (`_is_whisper_cli_available()`), preserving the CLI branch if installed.
4. **Dedicated bounded single-worker STT executor & cancellation safety** ([backend/audio_service.py](../../backend/audio_service.py)):
   - Added `STTQueueFullError`, dedicated `ThreadPoolExecutor(max_workers=1, thread_name_prefix="aris-stt")`, and bounded pending queue (`max_queued_stt=8`).
   - Exposed `stt_pending_count`, `stt_inflight_count`, and `stt_max_queued`.
   - Cancellation uses `asyncio.shield` over `asyncio.wrap_future`: cancelling an awaiting caller **never** releases queue or worker occupancy while native CTranslate2 inference is still running. Queued tasks cancelled before starting are skipped safely via `cancel_event`. Slot release is guaranteed exactly once via idempotent `slot_released` + `done_callback`.
   - `shutdown()` sets `_closed=True`, drains/cancels via `_stt_executor.shutdown(wait=True, cancel_futures=True)`, calls `unload_whisper(timeout=5.0, closing=True)` only after active inference completes, and preserves Step 1 Piper shutdown (`_tts_executor.shutdown`, `shutdown_piper_pool()`, `_cache.clear()`).
5. **Backend startup preload & HTTP 503 handling** ([backend/server.py](../../backend/server.py)):
   - Added `import logging` and `_resolve_preload_stt(raw, default=True)` for `ARIS_PRELOAD_STT` (default `true`, explicit `false` disables preload, invalid strings log a warning and default to `true`).
   - Lifespan calls `aud_svc.initialize(preload_tts=True, preload_stt=preload_stt)` (with signature check supporting stub services without `preload_stt`).
   - Preload failures log a warning and fall back cleanly to lazy initialization without blocking startup.
   - `api_audio_transcribe` and `api_audio_turn` map `STTQueueFullError` to HTTP `503 Service Unavailable`.

---

## 2. Configuration Options

| Variable | Default | Allowed Values | Behavior |
| --- | --- | --- | --- |
| `ARIS_WHISPER_CPU_THREADS` | `min(4, max(1, os.cpu_count() or 2))` (`4` on i5-13450HX) | Integers `1`–`8` | Fallback `(configured, 2, 1)` on thread errors; invalid values warn and use default |
| `ARIS_WHISPER_BEAM_SIZE` | `5` | `5`, `1` | Invalid/unsupported values warn and fall back to `5` |
| `ARIS_PRELOAD_STT` | `true` | `1/true/yes/on`, `0/false/no/off` | Invalid values warn and default to `true`; preload failure falls back lazily |

---

## 3. Benchmark Results & MKL Finding

Workload: Piper-synthesized baseline sentence (`"What is the capital city of Karnataka and what time is it right now?"`, `3.669 s`, 16 kHz mono WAV), `tiny.en`, `cpu`, `int8`, `vad_filter=True`, `vad_threshold=0.70`, `DEFAULT_WHISPER_INITIAL_PROMPT`, `warmup=3`, `n=20`. Model weights were OS page-cached (contrast with Step 0 uncached cold load `6,934.91 ms`).

| Config (actual `AudioAgent`) | Preload (ms) | First Call (ms) | Warm Median (ms) | Warm p95 (ms) | Preload RSS Delta | 20-Run RSS Creep | Unload (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `t1_beam5` (`cpu_threads=1`, `beam=5`) | `968.42` | `719.66` | `686.63` | `882.45` | `+99.67 MB` | `+12.72 MB` | `13.00` |
| `t2_beam5` (`cpu_threads=2`, `beam=5`) | `248.95` | `597.32` | `529.80` | `560.18` | `+78.61 MB` | `+5.54 MB` | `11.33` |
| **`t4_beam5_default`** (`cpu_threads=4`, `beam=5`) | **`210.78`** | `549.85` | **`527.55`** | **`559.78`** | **`+77.25 MB`** | **`+6.38 MB`** | **`10.01`** |
| `t4_beam1_optional` (`cpu_threads=4`, `beam=1`) | `201.45` | `466.46` | `500.19` | `564.36` | `+79.05 MB` | `+2.49 MB` | `12.04` |

### `AudioService` Lifecycle & Gemma Coexistence
- `AudioService.initialize(preload_tts=False, preload_stt=True)`: **`257.00 ms`** (`+79.95 MB` RSS: `202.57 → 282.52 MB`).
- `transcribe_file()` (`n=10`, default `t4/beam5`): **`608.58 ms`** median (`638.41 ms` p95).
- `AudioService.shutdown()`: **`15.86 ms`** (`282.52 → 205.29 MB`, `-77.23 MB` released).
- **Concurrent Gemma (`gemma3:1b` 100% GPU, `n=5`)**: Gemma alone median `130.58 ms` (p95 `242.61 ms`); concurrent with default `t4/beam5` STT median **`99.78 ms`** (p95 **`128.00 ms`**).

### Important Root-Cause Finding: `MKL_NUM_THREADS=1` Caps `cpu_threads=4`
In Step 3C (isolated script without `MKL_NUM_THREADS=1`), `cpu_threads=4` achieved **`289.28 ms` median** (`311.20 ms` p95). In Step 3E, **`MKL_NUM_THREADS=1`** was strictly preserved as required by Step 2, resulting in `527.55 ms` median. A controlled 4-cell diagnostic (`n=10`, `tiny.en`, `cpu_threads=4`, `beam_size=5`) proved the exact cause:

| `MKL_NUM_THREADS` | `MKL_DISABLE_FAST_MM` | Warm Median (ms) |
| --- | --- | ---: |
| `unset` | `unset` | `353.25` |
| `1` | `unset` | `464.66` |
| **`unset`** | **`1`** | **`329.93`** |
| `1` | `1` (currently preserved) | `487.91` |

`MKL_DISABLE_FAST_MM=1` does **not** hurt latency (it is slightly faster); `MKL_NUM_THREADS=1` alone throttles MKL kernels inside CTranslate2 by ~**1.48×**. Both remain preserved as approved — relaxing `MKL_NUM_THREADS` is left for your explicit decision.

---

## 4. Test & Security Regression Results

| Suite | Result | Duration |
| --- | --- | ---: |
| `backend/tests/test_phase3_step3_whisper_perf.py` (new Step 3E suite) | **18/18 PASS** | `0.846s` |
| Full Phase 1–3 regression batch (`test_phase1_backend.py`, `test_step3_security.py`, `test_step4_firmware.py`, `test_phase2_step1_tool_security.py`, `test_phase2_step2_csrf_ws.py`, `test_phase2_step3_rate_limit.py`, `test_phase2_step4_media_status.py`, `test_phase2_step5_worker_safety.py`, `test_phase2_step6_piper_security.py`, `test_phase2_step7_tls_transport.py`, `test_phase3_step1_piper_perf.py`, `test_phase3_step2_moondream_perf.py`) | **93/93 PASS** | `47.059s` |

*(No tests failed or were skipped in the executed suites. Physical ESP32-S3 microphone capture and live hardware audio upload were not tested in this offline environment.)*

---

## 5. Files Modified / Created

- Modified: [agents/audio_agent.py](../../agents/audio_agent.py)
- Modified: [backend/audio_service.py](../../backend/audio_service.py)
- Modified: [backend/server.py](../../backend/server.py)
- Created: [backend/tests/test_phase3_step3_whisper_perf.py](../../backend/tests/test_phase3_step3_whisper_perf.py)
- Created: [performance/reports/phase3_step3_whisper_metrics.json](phase3_step3_whisper_metrics.json)
- Created: [performance/reports/phase3_step3_whisper_audit.md](phase3_step3_whisper_audit.md)

Protected Phase 1, Phase 2, Phase 3 Step 1 (Piper), and Phase 3 Step 2 (Moondream) code was preserved intact.

---

## 6. Known Limitations

1. **`MKL_NUM_THREADS=1` throttling**: Preserved per Step 2 approval; caps `cpu_threads=4` at ~`488–528 ms` vs `~330 ms` when unset (keeping `MKL_DISABLE_FAST_MM=1`).
2. **Page-cached preload timings**: Live benchmarks ran with OS-cached model weights (`~211 ms` preload vs `6,934.91 ms` cold uncached load in Step 0).
3. **Physical ESP32-S3 audio**: End-to-end hardware INMP441 capture, Wi-Fi upload, and speaker playback require separate physical hardware validation.
4. **Native CTranslate2 cancellation**: Active inference cannot be force-killed mid-call; `AudioService` keeps worker/queue slots occupied safely until native execution finishes.
