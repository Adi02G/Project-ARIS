# ARIS Phase 3 — Step 3E Performance Verification & Regression Investigation

**Date:** 2026-12-19
**Repository:** `D:\Projects 2026\ARIS\be-more-agent` (branch: `main`)
**Mode:** Strictly read-only audit, diagnosis, and isolated benchmarking (**no application code, configuration, MKL defaults, tests, firmware, or existing reports modified**)
**Metrics File:** [phase3_step3e_performance_verification.json](phase3_step3e_performance_verification.json)

---

## 1. Executive Verdict

The Step 3E median latency regression (`289.28 ms` in Step 3C vs `527.55 ms` in Step 3E at `cpu_threads=4, beam_size=5`) is **not** caused by `AudioAgent`, `AudioService`, the dedicated `ThreadPoolExecutor`, or the bounded STT queue (`0.045–0.073 ms` overhead).

The **primary confirmed root cause** is **`MKL_NUM_THREADS=1`** (explicitly preserved in `agents/audio_agent.py` L1341 and `backend/server.py` L8), which throttles Intel oneMKL kernels inside `ctranslate2.dll` (`59.3 MB`, bundled with `libiomp5md.dll`) even when `cpu_threads=4` is configured. Under `MKL_NUM_THREADS=1`, CTranslate2 also burns **1,974.22 ms avg CPU time per call** at `t4` (vs `1,160.94 ms` in Step 3C without `MKL_NUM_THREADS=1`) — spin-waiting across threads while delivering worse latency.

---

## 2. Repository State & Code Paths Examined

- **Branch:** `main` (pre-existing Step 2 and Step 3E uncommitted changes preserved untouched).
- **Exact MKL / OpenMP / OpenBLAS assignment sites:**
  - [backend/server.py](../../backend/server.py#L6-L9): sets `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `MKL_DISABLE_FAST_MM=1` at module import time.
  - [agents/audio_agent.py](../../agents/audio_agent.py#L1340-L1341): sets `MKL_DISABLE_FAST_MM=1`, `MKL_NUM_THREADS=1` inside `_ensure_whisper_model_locked()` before `from faster_whisper import WhisperModel`.
  - [agents/audio_agent.py](../../agents/audio_agent.py#L1735-L1736): sets `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1` inside `piper_env` subprocess environment (unrelated to Whisper).
- **Installed native libraries:**
  - `ctranslate2 4.8.2` ships `ctranslate2.dll` (`59,296,256` bytes), `libiomp5md.dll` (`1,614,192` bytes, Intel OpenMP), and `cudnn64_9.dll` (`266,288` bytes).
  - NumPy uses `scipy-openblas` (`0.3.34.0.0`, `MAX_THREADS=24`), **not** Intel MKL.

---

## 3. Step 3C vs Step 3E Methodology Comparison

| Dimension | Step 3C (`phase3_step3_stt_bench.py`) | Step 3E (`phase3_step3_post_bench.py`) | Impact |
| --- | --- | --- | --- |
| Entry point | Direct `WhisperModel(...)` | `AudioAgent` + `AudioService` | **Major:** triggered `AudioAgent` env setup |
| `MKL_NUM_THREADS` | **unset** | **`1`** (set by `AudioAgent`) | **Primary cause of regression** |
| `MKL_DISABLE_FAST_MM` | unset | `1` (set by `AudioAgent`) | Neutral / slightly faster |
| `OMP_NUM_THREADS` / `OPENBLAS_NUM_THREADS` | unset | unset (`1` in real `backend/server.py`!) | Compounding factor in real server |
| Audio fixture | Piper-synthesized `4.005 s` 16 kHz mono WAV | Newly synthesized `3.669 s` 16 kHz mono WAV | Minor (Step 3E was actually shorter) |
| Process isolation | Sequential models in 1 process | Sequential models in 1 process (1st run overlapped with 93-test suite; 2nd run was uncontended) | First Step 3E run had contention noise; 2nd run isolated MKL |
| Warmup / Repetitions | `3` / `20` | `3` / `20` | Identical |
| `beam_size` / `vad_filter` / `vad_threshold` | `5` / `True` / `0.70` | `5` / `True` / `0.70` | Identical |

---

## 4. Controlled Step D Measurements (Production Config, Both MKL Settings Preserved)

Single shared fixture across every subprocess: `"What is the capital city of Karnataka and what time is it right now?"`, `16,000 Hz`, mono, 16-bit PCM, `62,973` frames (`3.9358 s`, `125,990` bytes). Ollama `gemma3:1b` was resident on GPU (`974 MB`, `100% GPU`, `Forever`, idle during STT runs).

| Stage / Metric (median ms, `n=20`) | `cpu_threads=1` | `cpu_threads=2` | `cpu_threads=4` |
| --- | ---: | ---: | ---: |
| Preload (`AudioAgent.preload_whisper`) | `735.64` | `399.02` | `435.78` |
| PyAV `decode_audio` | `25.84` | `31.59` | `27.52` |
| Silero VAD (`get_speech_timestamps`) | `8.82` | `6.83` | `13.67` |
| Raw `WhisperModel.transcribe(path)` | `697.89` (`899.16` p95) | `606.60` (`725.17` p95) | `478.33` (`555.02` p95) |
| Raw `WhisperModel.transcribe(path)` avg CPU | `739.84 ms` | `1,220.31 ms` | **`1,974.22 ms`** |
| Raw `WhisperModel.transcribe(ndarray)` | `707.37` | `503.76` | `533.40` |
| `AudioAgent.transcribe(path)` | `691.35` (`801.73` p95) | `558.94` | `586.79` (`636.60` p95) |
| `AudioService.transcribe_file(path)` | `679.91` (`840.78` p95) | `510.03` | `580.80` (`667.79` p95) |
| Empty executor round-trip overhead | **`0.054 ms`** | **`0.045 ms`** | **`0.073 ms`** |
| RSS preload delta | `+86.70 MB` | `+87.44 MB` | `+87.88 MB` |
| Windows commit delta on preload | `725.3 MB` | `747.5 MB` | `734.5 MB` |

*(Measurement note: `mem_after_unload` inside Step D's worker stayed near `261 MB` only because the diagnostic script kept a local reference `model = agent._whisper_model` alive to run raw benchmarks; Step 3E's clean `AudioService.shutdown()` run without that local reference released `77.23 MB` RSS.)*

---

## 5. Step E Isolated Fresh-Process MKL / OpenMP Matrix

Same single `3.9358 s` 16 kHz mono WAV fixture, `tiny.en`, `cpu`, `int8`, `beam_size=5`, `vad_filter=True`, `threshold=0.70`, `warmup=3`, `n=20`, **15 fresh isolated Python subprocesses** run sequentially:

| Env Profile (`MKL_NUM_THREADS`, `MKL_DISABLE_FAST_MM`, `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`) | `t1` med / p95 | `t2` med / p95 | `t4` med / p95 | Commit Delta (`t1` / `t2` / `t4`) |
| --- | ---: | ---: | ---: | ---: |
| `prod_mkl1_dfm1` (`1`, `1`, unset, unset) | `618.86` / `695.90` | `524.32` / `570.43` | `537.04` / `663.37` | `737.2` / `739.1` / `749.8 MB` |
| `mkl_unset_dfm1` (unset, `1`, unset, unset) | `630.48` / `750.94` | `415.35` / `493.08` | `448.03` / `463.00` | `722.1` / `721.3` / `738.4 MB` |
| `server_all4_eq_1` (`1`, `1`, `1`, `1` — **actual `backend/server.py`**) | `624.88` / `795.17` | `529.71` / `642.78` | **`609.95` / `693.71`** | `735.2` / `723.0` / `743.5 MB` |
| **`server_mkl_unset_omp1` (unset, `1`, `1`, `1`)** | `616.32` / `684.83` | **`386.68` / `416.27`** | **`368.99` / `424.41`** | `742.2` / `725.1` / `734.2 MB` |
| `step3c_all_unset` (unset, unset, unset, unset) | `662.22` / `998.52` | `420.89` / `520.02` | **`341.25` / `367.02`** | `731.6` / `716.3` / `739.3 MB` |

---

## 6. Root-Cause Classification & Confidence

| Cause | Evidence | Confidence |
| --- | --- | --- |
| **MKL thread-pool throttling (`MKL_NUM_THREADS=1`)** | In fresh isolated subprocesses on the identical fixture, unsetting only `MKL_NUM_THREADS` drops `t4` from **`609.95 → 368.99 ms` (`-240.96 ms`, `1.65×` faster)** in the `server.py` env (`OMP=1`, `OPENBLAS=1`, `DFM=1`) and from `537.04 → 448.03 ms` in the `AudioAgent` env (and `341.25 ms` with all unset). Commit delta is unchanged (`~725–750 MB` in every cell). | **High (Confirmed)** |
| **Step 3C vs Step 3E methodology mismatch** | Step 3C ran raw `WhisperModel` with all 4 env vars unset (`341.25 ms` reproducible here), whereas Step 3E ran through `AudioAgent` which sets `MKL_NUM_THREADS=1` (`537.04 ms`). | **High (Confirmed)** |
| **Executor / queue / wrapper overhead** | Empty executor round-trip is **`0.045–0.073 ms` median**; `AudioAgent` and `AudioService` track raw `WhisperModel` latency. | **Ruled Out (High Confidence)** |
| **Audio decoding / Silero VAD overhead** | PyAV decode `25.84–31.59 ms` median; Silero VAD `6.83–13.67 ms` median. Constant across all profiles. | **Ruled Out (High Confidence)** |
| **CPU thermal / power / background jitter** | Accounts for the ~`52 ms` drift between Step 3C (`289.28 ms`) and Step E `step3c_all_unset` (`341.25 ms`), plus the `t4` variance (`478–587 ms`) under `MKL_NUM_THREADS=1`. | **Medium (Hypothesis)** |
| **First Step 3E parallel test-suite contention** | The initial Step 3E benchmark overlapped with the 93-test regression batch (`t2`: `652.09` vs `529.80 ms` uncontended). | **High (Confirmed for run 1 only)** |

---

## 7. Did Step 3E Achieve the Performance Objective?

- **Lifecycle / safety / preload / concurrency / memory objectives:** **YES** — cold first-turn stalls eliminated (`~211–436 ms` cached preload), thread-safe init & inference, dedicated bounded single worker (`0.05 ms` overhead), safe cancellation & shutdown, `+77–88 MB` RSS, zero regressions (`111/111` tests passing).
- **Full `cpu_threads=4` latency objective:** **PARTIALLY** — `t4` improved from `686.63 ms` (`t1`) to `527.55 ms` (Step 3E) / `478.33 ms` (Step D raw), **not** the `~289–369 ms` achievable without `MKL_NUM_THREADS=1`.

---

## 8. Recommended Next Action (Not Implemented — Awaiting Approval)

With your explicit approval in a separate step:
1. Keep **`MKL_DISABLE_FAST_MM=1`**, **`OMP_NUM_THREADS=1`**, and **`OPENBLAS_NUM_THREADS=1`** (preserving NumPy/SciPy/OpenBLAS/Piper thread bounds and memory allocator stability).
2. Remove **only** `MKL_NUM_THREADS=1` from `agents/audio_agent.py` L1341 and `backend/server.py` L8 (since `scipy-openblas` backs NumPy and `MKL_NUM_THREADS=1` throttles only `ctranslate2.dll`'s oneMKL, costing `+168–241 ms` at `t4` with zero commit-charge benefit: `734.2 MB` vs `743.5 MB`!).
3. Re-run Stage 1.6H allocation check, Piper/Moondream/Gemma coexistence benchmarks, and the full Phase 1–3 regression suite.
*(Do not implement until explicitly approved.)*

---

## 9. Uncompleted Experiments / Limitations

- Exact original Step 3C WAV file was generated in a temporary directory and not persisted; this verification generated a single fixed `3.9358 s` WAV fixture reused identically across all 18 Step D + Step E subprocesses.
- Windows `ctranslate2` commit charge (`~735 MB`) was verified identical across all MKL cells, though multi-hour soak testing under low system RAM was not run.
- No physical ESP32-S3 hardware microphone was tested.
