# ARIS Phase 3 — Step 3E: `MKL_NUM_THREADS` Reference Audit

**Date:** 2026-12-19
**Repository:** `D:\Projects 2026\ARIS\be-more-agent` (branch: `main`)
**Mode:** Strictly audit-only (**no application, configuration, test, firmware, or existing report files modified**)
**Scope:** 284 files scanned across `be-more-agent` (plus outer `run_aris.bat`, `.bat`, `.sh`, `.env.example`; `.env` does not exist).

**Excluded directories/extensions:** `venv`, `__pycache__`, `.git`, `backups`, `data`, `faces`, `sounds`, `piper`, `firmware\*\build`; binary/generated extensions `.onnx`, `.wav`, `.jpg`, `.jpeg`, `.png`, `.pyc`, `.db`, `.db-shm`, `.db-wal`, `.bin`, `.elf`, `.map`, `.o`, `.a`.

---

## 1. Initial Repository State & Verification Reports

- **Branch:** `main` (uncommitted pre-existing changes preserved untouched).
- **Pre-existing modified tracked files:** `README.md`, `agents/audio_agent.py`, `backend/aris_bridge.py`, `backend/audio_service.py`, `backend/server.py`, `core/vision_models.py`, `tools/camera.py`.
- **Pre-existing untracked files:** `backend/tests/test_phase3_step2_moondream_perf.py`, `backend/tests/test_phase3_step3_whisper_perf.py`, `package-lock.json`, `performance/reports/phase3_step2_moondream_*`, `performance/reports/phase3_step3_whisper_*`, `performance/reports/phase3_step3e_performance_verification.*`, `scratch/err.txt`, `scratch/out.txt`, `scratch/pre_phase1_security.patch`, `scratch_oww_source_audit.txt`.
- **Performance verification reports confirmed present:**
  - `performance/reports/phase3_step3e_performance_verification.md` (`True`)
  - `performance/reports/phase3_step3e_performance_verification.json` (`True`)

---

## 2. Complete Inventory of `MKL_NUM_THREADS` References

### A. Production Runtime Assignments (**2 total — both must be removed to lift the cap**)

| File | Line | Code Snippet | Condition / Scope | Runs Before `faster_whisper` / `ctranslate2`? |
| --- | ---: | --- | --- | --- |
| [backend/server.py](../../backend/server.py#L8) | 8 | `os.environ.setdefault("MKL_NUM_THREADS", "1")` | Unconditional, module import time; current process + inherited children | **Yes** (before `fastapi`, `audio_service`, `audio_agent`, `numpy`, `scipy`, `ctranslate2`) |
| [agents/audio_agent.py](../../agents/audio_agent.py#L1341) | 1341 | `os.environ.setdefault("MKL_NUM_THREADS", "1")` | Unconditional inside `_ensure_whisper_model_locked()`; current process + inherited children | **Yes** (line before `from faster_whisper import WhisperModel`) |

### B. Test-Only References (**3 files**)

| File | Line(s) | Code Snippet | Impact After Removing Production Assignments |
| --- | ---: | --- | --- |
| [backend/tests/test_phase1_backend.py](../../backend/tests/test_phase1_backend.py#L9) | 9 | `os.environ.setdefault("MKL_NUM_THREADS", "1")` | Test process only; does not affect production. Leave untouched unless separately requested. |
| [backend/tests/test_step3_security.py](../../backend/tests/test_step3_security.py#L9) | 9 | `os.environ.setdefault("MKL_NUM_THREADS", "1")` | Test process only; does not affect production. Leave untouched unless separately requested. |
| [backend/tests/test_phase3_step3_whisper_perf.py](../../backend/tests/test_phase3_step3_whisper_perf.py#L102-L108) | 102, 108 | `env_clean = ... ("MKL_DISABLE_FAST_MM", "MKL_NUM_THREADS")` / `self.assertEqual(os.environ.get("MKL_NUM_THREADS"), "1")` | **⚠️ WILL FAIL** after removing `agents/audio_agent.py:1341`! Must be updated in the approved implementation step (assert `MKL_DISABLE_FAST_MM == "1"` and `MKL_NUM_THREADS is None`). |

### C. Documentation / Historical / Patch-Only References (Non-Runtime)

- `performance/reports/phase3_step0_performance_audit.md:73`
- `performance/reports/phase3_step3_whisper_audit.md:15, 65, 66, 68, 75, 105`
- `performance/reports/phase3_step3_whisper_metrics.json:293-297`
- `performance/reports/phase3_step3e_performance_verification.md` / `.json`
- `reports/phase_1_6g_whisper_allocation_investigation.md:99`
- `reports/phase_2_to_7_completion_report.md:55`
- `scratch/pre_phase1_security.patch:153`

No occurrences in `.bat`, `.sh`, `.env.example`, `run_aris.bat`, or `os.putenv(...)` calls anywhere in the repository.

---

## 3. Environment Inheritance Findings

| Variable | `Process` | `User` | `Machine` | `.env` File |
| --- | --- | --- | --- | --- |
| `MKL_NUM_THREADS` | unset | unset | unset | `.env` does not exist |
| `MKL_DISABLE_FAST_MM` | unset | unset | unset | `.env` does not exist |
| `OMP_NUM_THREADS` | unset | unset | unset | `.env` does not exist |
| `OPENBLAS_NUM_THREADS` | unset | unset | unset | `.env` does not exist |

Removing `backend/server.py:8` and `agents/audio_agent.py:1341` does **not** clear an externally inherited `MKL_NUM_THREADS` value if an operator sets one manually; currently none is set.

`backend/config.py:100-114` (`_load_dotenv_if_present`) only assigns keys from `.env` if the file exists and the key is not already in `os.environ`.

---

## 4. Runtime Initialization Order

1. **`backend/server.py:6-9`** executes at module import time (`OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `MKL_DISABLE_FAST_MM=1`).
2. **`backend/audio_service.py` / `agents/audio_agent.py`** are imported afterward; NumPy (`scipy-openblas 0.3.34.0.0`) initializes without Intel MKL.
3. **Backend lifespan** runs `aris_bridge.initialize()` (configures `OllamaVisionModel` with auto GPU + `keep_alive="2m"`) and `aud_svc.initialize(preload_tts=True, preload_stt=True)`:
   - Piper ORT session loads first (`intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))`).
   - `AudioAgent.preload_whisper()` invokes `_ensure_whisper_model_locked()` (`agents/audio_agent.py:1340-1341`), then imports `faster_whisper.WhisperModel` (`ctranslate2.dll` + `libiomp5md.dll`).
4. **Direct callers** (`api/routes.py` `/v1/transcribe`, desktop `agent.py`) skip `backend/server.py` and enter `agents/audio_agent.py:1340-1341` directly.
5. **Interaction note:** Because both production assignments use `os.environ.setdefault(...)`, **removing only one leaves the other active** during backend startup. Both must be removed together.

---

## 5. Related Thread Settings (Audited Only — Unchanged)

| Setting | Source / Line | Current Value | Notes |
| --- | --- | --- | --- |
| `MKL_DISABLE_FAST_MM` | `backend/server.py:9`, `agents/audio_agent.py:1340` | `"1"` | **Keep unchanged** (no perf penalty; slightly faster) |
| `OMP_NUM_THREADS` | `backend/server.py:7`, `agents/audio_agent.py:1736` (`piper_env`) | `"1"` | **Keep unchanged** |
| `OPENBLAS_NUM_THREADS` | `backend/server.py:6`, `agents/audio_agent.py:1735` (`piper_env`) | `"1"` | **Keep unchanged** |
| Whisper `cpu_threads` | `agents/audio_agent.py` (`default_whisper_cpu_threads`) | `min(4, max(1, os.cpu_count() or 2))` (`4` on i5-13450HX) | Override `ARIS_WHISPER_CPU_THREADS` in `[1, 8]` |
| Piper ORT threads | `agents/audio_agent.py:370` | `sess_opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))` | Persistent ORT pool, `enable_cpu_mem_arena=False` |
| STT / TTS executors | `backend/audio_service.py:115, 121` | `ThreadPoolExecutor(max_workers=1)` each, queue cap `8` | Bounded, isolated workers |
| Moondream / Gemma | `backend/aris_bridge.py` (`_resolve_vision_num_gpu`) | Auto GPU (`num_gpu` omitted), `keep_alive="2m"` | Co-resident on RTX 3050 (`100% GPU`) |

---

## 6. Exact Proposed Minimal Diff (Not Applied — Awaiting Approval)

1. **`backend/server.py` (line 8):** remove `os.environ.setdefault("MKL_NUM_THREADS", "1")`
2. **`agents/audio_agent.py` (line 1341):** remove `os.environ.setdefault("MKL_NUM_THREADS", "1")`
3. **`backend/tests/test_phase3_step3_whisper_perf.py` (line 108):** update test assertion from `self.assertEqual(os.environ.get("MKL_NUM_THREADS"), "1")` to `self.assertIsNone(os.environ.get("MKL_NUM_THREADS"))` (while keeping `self.assertEqual(os.environ.get("MKL_DISABLE_FAST_MM"), "1")`!).

*(No changes proposed to `MKL_DISABLE_FAST_MM`, `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `test_phase1_backend.py`, `test_step3_security.py`, or any other file.)*

---

## 7. Risks & Expected Effects

- **Expected benefit (measured in Step 3E verification):** `cpu_threads=4, beam_size=5` median latency in `backend/server.py` env (`OMP=1, OPENBLAS=1, DFM=1`) improves from **`609.95 ms → 368.99 ms` (`-240.96 ms`, `1.65×` faster)** and p95 from **`693.71 ms → 424.41 ms`**, with unchanged/slightly lower Windows commit delta (`734.2 MB` vs `743.5 MB`).
- **Risks:** Low. NumPy uses `scipy-openblas` (not MKL), `MKL_DISABLE_FAST_MM=1` remains set, `OMP_NUM_THREADS=1` and `OPENBLAS_NUM_THREADS=1` remain set, and Piper runs in ORT with bounded threads. Coexistence with Piper, Moondream, and Gemma should be re-verified after applying the change.

---

## 8. Protected Controls Checklist (All Verified Untouched)

- Whisper: `tiny.en`, `cpu`, `int8`, default `cpu_threads=4` (capped by CPU count, override `1–8`), default `beam_size=5` (override `1`), `ARIS_PRELOAD_STT=true` default, thread-safe lifecycle, dedicated single worker, bounded queue (`8`), safe cancellation & shutdown, `vad_filter=True`, `vad_threshold=0.70`, `DEFAULT_WHISPER_INITIAL_PROMPT`.
- Other thread settings: `MKL_DISABLE_FAST_MM=1`, `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`.
- Completed phases: Phase 1 security, Phase 2 security, Phase 3 Step 1 Piper, Phase 3 Step 2 Moondream.
