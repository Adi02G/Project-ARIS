# ARIS Phase 7.9: Vision Performance & Robustness Report

**Status:** PASS  
**Date:** 2026-10-03  
**Objective:** Measure and validate vision performance, memory stability, image lifecycle, failure recovery, response quality, and regression resilience.

---

## 1. Test Environment

* **Host OS:** Windows 11 Home 64-bit (10.0.26100)
* **Python Runtime:** Python 3.12.7 (Virtual Environment: `./venv`)
* **Camera Hardware:** Integrated / USB Camera (`device_index=0`, OpenCV 4.10.0 with MSMF backend)
* **Vision Model Backend:** Local Ollama Daemon (`http://localhost:11434`) running `moondream:latest` (1.8B parameters)
* **OCR Backend:** `core/ocr.py` (`TesseractOCR` / `LocalOCR` with graceful offline fallback)
* **TTS Pipeline:** Piper TTS (`en_GB-semaine-medium.onnx`) with Orchestrator `_clean_for_speech` sanitization
* **Audio / STT Core:** Phase 6 `AudioAgent` (Faster-Whisper `tiny.en`, openWakeWord) — **FROZEN**

---

## 2. Baseline Measurements (Task 1)

Five consecutive baseline requests (`"What do you see?"`) were captured, analyzed, and prepared for TTS. Metrics were isolated across camera acquisition, file verification, model inference, and speech preparation:

| Metric | Min | Max | Average (Mean) | Median |
|---|---|---|---|---|
| **Camera Capture Latency** | 0.009s | 0.029s | **0.014s** | 0.011s |
| **File Stat/Verify Latency** | 0.012 ms | 0.043 ms | **0.023 ms** | 0.014 ms |
| **Inference Latency** | 0.918s | 1.540s | **1.186s** | 1.150s |
| **Total Pipeline Latency** | 0.930s | 1.551s | **1.200s** | 1.159s |
| **Response Length (Characters)** | 312 chars | 663 chars | **461.0 chars** | 480 chars |
| **TTS Preparation Latency** | 0.030 ms | 0.300 ms | **0.093 ms** | 0.043 ms |

### Key Observations:
* **Camera Capture:** With the persistent `cv2.VideoCapture` lifecycle implemented in Phase 7.7, physical camera frame acquisition takes only **~11–14 milliseconds** on Windows.
* **Inference Dominance:** Moondream inference accounts for **98.8%** of the total pipeline duration (~1.19s).
* **TTS Sanitization Overhead:** Text preparation and sanitization (`_clean_for_speech`) requires less than **0.1 milliseconds**, contributing zero perceptible latency.

---

## 3. 10-Request Repeated Stress Test (Task 2)

Ten consecutive `"What do you see?"` queries were dispatched through the full pipeline without restarting ARIS or reallocating camera resources:

| Request | Capture Time | File Size | Dimensions | Inference Time | Response Length | Handle ID | Success | Error |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **01/10** | 0.007s | 81,573 B | 640x480 | 0.777s | 260 chars | `1189023519888` | **True** | None |
| **02/10** | 0.009s | 81,649 B | 640x480 | 1.036s | 302 chars | `1189023519888` | **True** | None |
| **03/10** | 0.010s | 81,433 B | 640x480 | 1.095s | 417 chars | `1189023519888` | **True** | None |
| **04/10** | 0.014s | 81,446 B | 640x480 | 1.347s | 607 chars | `1189023519888` | **True** | None |
| **05/10** | 0.012s | 81,680 B | 640x480 | 0.781s | 252 chars | `1189023519888` | **True** | None |
| **06/10** | 0.007s | 82,019 B | 640x480 | 0.928s | 351 chars | `1189023519888` | **True** | None |
| **07/10** | 0.008s | 80,912 B | 640x480 | 1.494s | 628 chars | `1189023519888` | **True** | None |
| **08/10** | 0.015s | 81,353 B | 640x480 | 1.149s | 428 chars | `1189023519888` | **True** | None |
| **09/10** | 0.009s | 81,123 B | 640x480 | 1.361s | 524 chars | `1189023519888` | **True** | None |
| **10/10** | 0.008s | 81,136 B | 640x480 | 1.014s | 340 chars | `1189023519888` | **True** | None |

### Stability & Robustness Checks:
* **Success Rate:** **10/10 (100% PASS)**.
* **Latency Drift:** None detected. Inference remained consistent between 0.77s and 1.49s.
* **Camera Degradation:** 0 OpenCV / MSMF errors (`can't grab frame` or `-2147024882`).
* **Handle Permanence:** VideoCapture handle `1189023519888` was retained continuously across all 10 requests.
* **Stale Images:** Zero stale frames. Image sizes varied naturally between 80,912 B and 82,019 B based on lighting and sensor noise.

---

## 4. Memory / Resource Stability (Task 3)

Process Working Set memory was measured using native Win32 `K32GetProcessMemoryInfo` (zero external dependencies):

* **Process Memory Before 10-Request Stress:** `212.50 MB`
* **Process Memory After 10-Request Stress:** `214.71 MB`
* **Memory Delta:** `+2.21 MB` (0.99% variance, attributable to standard Python string buffers and garbage collection)
* **Resource Cleanup:** Upon calling `camera.release()`, `_capture` was freed and reset to `None` with idempotent execution confirmed.

---

## 5. Failure Recovery Results (Task 4)

All five failure scenarios were validated through the Orchestrator to ensure strict prevention of technical data leakage (stack traces, JSON objects, raw error strings):

| Failure Mode | Trigger / Simulation | Spoken Natural-Language Output | Technical Artifacts Leaked? | Result |
|---|---|---|---|:---:|
| **4A: Camera Unavailable** | `CameraInterface.is_available() -> False` | *"I tried to access the camera, but could not capture an image."* | None (0 JSON, 0 code, 0 tracebacks) | **PASS** |
| **4B: Invalid Image Path** | Non-existent path (`non_existent_image_12345.jpg`) | *"I could not find the image file to analyze."* | None (0 JSON, 0 code, 0 tracebacks) | **PASS** |
| **4C: Ollama Unavailable** | `VisionModelInterface.is_available() -> False` | *"I cannot analyze the image because my vision model is unavailable."* | None (0 JSON, 0 code, 0 tracebacks) | **PASS** |
| **4D: Empty Model Response** | Model output string `""` | *"I encountered an error trying to process what I see."* | None (0 JSON, 0 code, 0 tracebacks) | **PASS** |
| **4E: Capture Failure** | Available=True, but `capture_frame() -> None` | *"I tried to access the camera, but could not capture an image."* | None (0 JSON, 0 code, 0 tracebacks) | **PASS** |

---

## 6. Image Lifecycle Validation (Task 5)

* **Monotonic Timestamps:** Verified that successive captures write strictly newer file modification timestamps.
* **Dimension Invariance:** All frames consistently matched `(640, 480)` pixels.
* **No Stale Image Analysis:** Verified that when camera capture returns `None`, `VisionAgent.last_captured_path` is cleared and the agent immediately aborts without analyzing stale previous frames.
* **Handle Persistence:** Active camera instance was not re-created or re-opened during repeated queries.
* **Safe Teardown:** Verified `SystemCamera.release()` cleans up the native capture object and safely tolerates redundant invocations.

---

## 7. Response Quality Checks (Task 6)

Five distinct prompt types were evaluated against conversational quality, completeness, and speech readiness:

| # | Prompt | Latency | Chars | Response Quality Summary | Result |
|:---:|---|:---:|:---:|---|:---:|
| 1 | *"What do you see?"* | 2.82s | 379 | Detailed identification of subject, headphones, and surroundings. | **PASS** |
| 2 | *"Describe the scene."* | 1.48s | 696 | Rich environmental description (room, staircase, furniture). | **PASS** |
| 3 | *"What objects are visible?"* | 0.89s | 273 | Concise enumeration of objects (chair, window, headphones). | **PASS** |
| 4 | *"Is there a person in the image?"* | 0.73s | 112 | Direct affirmative answer with supporting details: *"Yes, there is a person in the image. The man is wearing headphones and appears to be in a room with white walls."* | **PASS** |
| 5 | *"Describe the image briefly."* | 1.01s | 291 | Crisp, focused 2-sentence summary. | **PASS** |

* **Zero Leakage:** All 5 prompt responses contained zero JSON, zero markdown code fences, zero Python syntax, and zero Ollama protocol tokens. All were formatted and verified suitable for Piper TTS synthesis.

---

## 8. Regression Suite (Task 7)

All historical test suites across Phases 7.2 through 7.8 were executed and verified with zero regression:

| Phase | Test Suite | File | Tests Passed | Status |
|---|---|---|:---:|:---:|
| **7.2** | Camera Abstraction & Mock | `scratch/test_mock_camera.py` | 5 / 5 | **PASS** |
| **7.2 & 7.7** | System Camera Lifecycle | `scratch/test_system_camera.py` | 7 / 7 | **PASS** |
| **7.3** | Vision Model Interface | `scratch/test_vision_model_interface.py` | 6 / 6 | **PASS** |
| **7.4** | Ollama Vision Model | `scratch/test_ollama_vision_model.py` | 4 / 4 | **PASS** |
| **7.5** | Vision Agent Orchestration | `scratch/test_vision_agent.py` | 7 / 7 | **PASS** |
| **7.6** | OCR Interface & Fallback | `scratch/test_ocr.py` | 9 / 9 | **PASS** |
| **7.7** | Production Integration | `scratch/test_vision_integration.py` | 8 / 8 | **PASS** |
| **7.8** | Voice → Vision → Voice | `scratch/test_voice_vision_voice.py` | 8 / 8 | **PASS** |
| **7.9** | Performance & Robustness | `scratch/test_phase7_9_performance.py` | Complete Suite | **PASS** |

---

## 9. Bottlenecks Discovered

1. **Cold-Start Model Weight Loading Latency:**
   * **Evidence:** If the Ollama daemon has been idle and unloaded `moondream` from VRAM/RAM, the initial request takes between **3.6s and 9.1s** to load weights before producing the first token. Subsequent warm requests take only **0.78s to 1.49s**.
   * **Impact:** A noticeable initial pause on the very first visual query after boot.

2. **Model Sensitivity to Polar (Yes/No) Queries:**
   * **Evidence:** Moondream 2 is primarily trained on descriptive visual question answering. In raw prompt calls, closed polar questions like *"Is there a person in the image?"* can occasionally emit an early EOS stop token unless the model is warm or guided to describe what it observes.
   * **Impact:** Potential empty response if the prompt is strictly binary and unguided.

---

## 10. Recommended Optimizations (Proposed — Not Automatically Implemented)

In accordance with Phase 7.9 instructions (*"If performance is acceptable, do NOT optimize unnecessarily... DO NOT implement the optimization automatically"*):

1. **Ollama Keep-Alive Configuration:**
   * *Proposal:* Pass `"keep_alive": "15m"` in `OllamaVisionModel` options to prevent the Ollama daemon from offloading Moondream during active interaction sessions.
2. **Polar Query Prompt Guidance:**
   * *Proposal:* If user input matches a closed polar question pattern (`is there`, `can you see`, `does it have`), gently suffix the prompt with a descriptive directive (e.g. `Answer directly and describe what you see.`) to ensure Moondream always generates a descriptive token sequence.

---

## 11. Files Changed

* **[`scratch/test_phase7_9_performance.py`](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_phase7_9_performance.py)**: Created Phase 7.9 performance and robustness benchmark suite.
* **[`reports/phase_7_9_performance.md`](file:///d:/Projects%202026/ARIS/be-more-agent/reports/phase_7_9_performance.md)**: Created Phase 7.9 validation report.
