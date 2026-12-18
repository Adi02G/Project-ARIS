# ARIS Phase 3 — Step 3E: MKL Performance Fix & Full Verification Report

**Date:** 2026-12-19
**Repository:** `D:\Projects 2026\ARIS\be-more-agent` (branch: `main`)
**Hardware:** Windows 11 (`10.0.26300`), Intel i5-13450HX (16 logical cores), 16 GB RAM, RTX 3050 6 GB Laptop GPU, Python `3.13.5`
**Metrics File:** [phase3_step3e_mkl_fix_metrics.json](phase3_step3e_mkl_fix_metrics.json)

---

## 1. Exact Three-Line Diff Applied

1. [backend/server.py](../../backend/server.py#L6-L8): removed `os.environ.setdefault("MKL_NUM_THREADS", "1")` (kept `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `MKL_DISABLE_FAST_MM=1`).
2. [agents/audio_agent.py](../../agents/audio_agent.py#L1340): removed `os.environ.setdefault("MKL_NUM_THREADS", "1")` (kept `MKL_DISABLE_FAST_MM=1`).
3. [backend/tests/test_phase3_step3_whisper_perf.py](../../backend/tests/test_phase3_step3_whisper_perf.py#L106-L108): changed `self.assertEqual(os.environ.get("MKL_NUM_THREADS"), "1")` → `self.assertIsNone(os.environ.get("MKL_NUM_THREADS"))` (kept `MKL_DISABLE_FAST_MM == "1"` assertion).

Excluded test-only files confirmed untouched: `backend/tests/test_phase1_backend.py:9`, `backend/tests/test_step3_security.py:9`. No Windows Process/User/Machine environment variables changed.

---

## 2. Fresh-Process Whisper Benchmarks (`backend/server.py` Production Environment)

Fresh subprocess per thread count importing `backend.server` first (`MKL_NUM_THREADS=None`, `MKL_DISABLE_FAST_MM='1'`, `OMP_NUM_THREADS='1'`, `OPENBLAS_NUM_THREADS='1'`). Single shared fixture: `"What is the capital city of Karnataka and what time is it right now?"`, `3.7152 s`, `16 kHz`, mono, `59,443` frames, `tiny.en`, `cpu`, `int8`, `beam_size=5`, `vad_filter=True`, `threshold=0.70`, `warmup=3`, `n=20`.

| Metric | `cpu_threads=1` | `cpu_threads=2` | **`cpu_threads=4` (Default)** |
| --- | ---: | ---: | ---: |
| Preload (`ms`) | `974.99` | `572.08` | `651.78` |
| Raw `WhisperModel.transcribe` median / p95 (`ms`) | `850.74` / `926.24` (`558.12`–`939.16`) | `386.93` / `444.76` (`371.11`–`453.93`) | **`356.83` / `407.72`** (`321.50`–`414.85`) |
| Raw avg CPU time / call (`ms`) | `815.62` | `774.22` | `1,442.19` |
| `AudioAgent.transcribe` median / p95 (`ms`) | `854.26` / `1,085.07` | `383.63` / `417.84` | **`334.95` / `413.34`** |
| `AudioService.transcribe_file` median / p95 (`ms`) | `871.94` / `1,051.24` | `387.04` / `444.51` | **`337.59` / `397.02`** |
| Empty executor round-trip median / p95 (`ms`) | `0.045` / `0.059` | `0.050` / `0.138` | `0.076` / `0.133` |
| RSS preload delta (`MB`) | `+102.43` | `+101.92` | `+101.36` |
| RSS creep after runs (`MB`) | `+11.95` | `+19.64` | `+13.01` |
| RSS released on unload (`MB`) | `71.29` | `77.59` | `70.48` |
| Commit preload delta (`MB`) | `475.9` | `752.7` | `767.7` |
| Commit released on unload (`MB`) | `712.0` | `718.5` | `710.9` |
| Shutdown + unload (`ms`) | `14.33` | `10.94` | `11.07` |

### Before / After Comparison (`cpu_threads=4, beam_size=5`)

| Reference | Warm Median (`ms`) | Warm p95 (`ms`) |
| --- | ---: | ---: |
| Step 3C baseline (all 4 env vars unset) | `289.28` | `311.20` |
| Previous Step 3E prod (`MKL_NUM_THREADS=1`, `DFM=1`) | `527.55` | `559.78` |
| Previous diagnostic (`server_all4_eq_1`) | `609.95` | `693.71` |
| Previous diagnostic (`server_mkl_unset_omp1`) | `368.99` | `424.41` |
| **Post-fix `backend/server.py` env — raw** | **`356.83`** (**1.71× faster** vs `609.95`) | **`407.72`** |
| **Post-fix `backend/server.py` env — `AudioAgent`** | **`334.95`** (**1.75× faster** vs `586.79`) | **`413.34`** |
| **Post-fix `backend/server.py` env — `AudioService`** | **`337.59`** (**1.72× faster** vs `580.80`) | **`397.02`** |

---

## 3. Piper, Gemma & Moondream Coexistence

- **Piper warm synthesis (`n=20`, `warmup=3`, `en_GB-semaine-medium.onnx`):**
  - 6-word: **`114.15 ms` median** (`138.60 ms` p95) vs Step 1 baseline `122.32 ms` (`143.91 ms` p95).
  - 29-word: **`554.68 ms` median** (`640.69 ms` p95) vs Step 1 baseline `735.82 ms` (`784.78 ms` p95).
  - Zero regression.
- **Whisper (`t4/beam5`) + Gemma (`gemma3:1b` 100% GPU) coexistence:**
  - Gemma alone (`n=5`): median `119.61 ms` (`158.60 ms` p95).
  - Concurrent Gemma (`n=10`): median **`107.09 ms`** (`144.98 ms` p95).
  - Concurrent Whisper (`n=10`): median **`455.30 ms`** (`515.51 ms` p95).
  - `concurrent_errors: []`.
- **Triple check (Moondream + Whisper + Gemma, sequential):**
  - All calls succeeded (`vision_first_ok: True`, `vision_warm_ok: True`, `whisper_ok: True`, `gemma_ok: True`, `whisper_ms: 483.91 ms`).
  - *Honest limitation:* Under tight system RAM (`92%` memory load, `1,168.9 MB` avail), Ollama swapped `gemma3:1b` out when loading `moondream:latest` (`2,187 MiB` VRAM used, `3,815 MiB` free), causing reload latency (`vision_warm_ms: 20,850.21 ms`, `gemma_ms: 7,083.48 ms`).

---

## 4. Full Regression Test Results (`114/114 PASS`, `0 FAIL`, `0 SKIPPED`)

| Suite | Result | Duration |
| --- | ---: | ---: |
| 13-suite Phase 1–3 batch (`test_phase1_backend.py`, `test_step3_security.py`, `test_step4_firmware.py`, `test_phase2_step1`–`step7`, `test_phase3_step1_piper_perf.py`, `test_phase3_step2_moondream_perf.py`, `test_phase3_step3_whisper_perf.py`) | **111/111 PASS** | `49.547s` |
| `backend/tests/test_phase1_5_live.py` (live backend + ESP32 simulator) | **1/1 PASS** | `11.320s` |
| `backend/tests/test_phase2_to_6_e2e.py` (multimodal Web + ESP32 audio sync E2E) | **2/2 PASS** | `17.949s` |

---

## 5. Protected Controls Checklist

| Setting / Control | Final State |
| --- | --- |
| `MKL_NUM_THREADS` | **Unset** by ARIS production code (`backend/server.py`, `agents/audio_agent.py`) |
| `MKL_DISABLE_FAST_MM` | `"1"` (preserved) |
| `OMP_NUM_THREADS` | `"1"` (preserved) |
| `OPENBLAS_NUM_THREADS` | `"1"` (preserved) |
| Whisper model / device / compute | `tiny.en` / `cpu` / `int8` |
| Default `cpu_threads` / `beam_size` | `4` (capped by CPU count, override `1–8`) / `5` (override `1`) |
| Backend STT preload / VAD | Enabled (`ARIS_PRELOAD_STT=true`) / Enabled (`0.70`) |
| STT worker / queue | Single dedicated worker, bounded queue (`8`) |
| Piper / Moondream / Phase 1 & 2 Security | Intact, unmodified |

---

## 6. Remaining Limitations

- Physical ESP32-S3 hardware microphone capture, Wi-Fi audio upload, and speaker playback were not tested (software benchmarks and simulator only).
- Ollama swapped `gemma3:1b` out during the triple Moondream+Whisper+Gemma sequence when host RAM load reached `92%`.
- No exact original Step 3C WAV file persisted (`3.7152 s` here vs `4.005 s` in Step 3C).
