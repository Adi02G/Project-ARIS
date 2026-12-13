# Stage 1.5H: VAD Threshold Validation Report (READ-ONLY)

**Date:** 2026-10-21  
**Author:** ARIS Speech-to-Text Pipeline Working Group  
**Status:** Completed (READ-ONLY AUDIT & EXPERIMENT)  
**Execution Context:** Isolated offline validation; CPU (`int8`), Faster-Whisper `tiny.en`, Silero VAD  

---

## 1. Executive Summary

Stage 1.5H performed a read-only audit of ARIS's Voice Activity Detection (VAD) configuration and an isolated acoustic threshold comparison across all 8 existing offline fixtures at thresholds **`0.50`**, **`0.70`**, **`0.74`**, and **`0.75`**.

### Key Findings
1. **Part A — Integration & Input Validation Audit:**
   - Production VAD threshold is currently configured with default `DEFAULT_WHISPER_VAD_THRESHOLD = 0.70` in [agents/audio_agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L28).
   - Precedence: (1) Constructor argument `vad_threshold`, (2) Environment variable `ARIS_WHISPER_VAD_THRESHOLD`, (3) Default `0.70`.
   - **Critical Vulnerability Identified:** While unparseable strings (e.g. `"abc"`) trigger `except ValueError:` and silently fall back to `0.70`, Python's `float()` successfully parses `"nan"`, `"inf"`, `"-inf"`, and out-of-range floats (e.g. `-0.5`, `1.5`).
   - If `ARIS_WHISPER_VAD_THRESHOLD="nan"`, Silero VAD comparisons (`prob >= nan`) always evaluate to `False`, silently dropping 100% of human speech with zero errors (`""`).
   - If `ARIS_WHISPER_VAD_THRESHOLD="-inf"` or `< 0.0`, VAD filtering is effectively disabled, passing all audio directly to the decoder.
   - Constructor argument `vad_threshold` lacks type/range validation, causing an unhandled `ValueError` at initialization if passed an invalid string.

2. **Part B — Isolated Threshold Sweep (0.50, 0.70, 0.74, 0.75):**
   - **Valid Spoken Fixtures (5/5):** 100% transcript retention with zero degradation across all thresholds. WER/CER remained identical from `0.70` through `0.75` (`0.0%` on Karnataka, Biology, North Dakota; `12.5%` WER on API; `58.3%` WER on Timer).
   - **Ambient Noise Fixture (`cat4_ambient_silence.wav`):**
     - At `0.50`: Hallucinated `"It's all over."` (1 segment, 0.260s).
     - At `0.70`: Hallucinated `"We've fallen over."` (1 segment, 0.250s). The acoustic noise burst in this fixture has a peak Silero probability of ~`0.738`.
     - At `0.74` and `0.75`: **0 segments detected** (`""`, 0.023s–0.025s), completely eliminating the hallucination and saving ~90% STT compute time.

3. **Part C — Quiet-Speech Evidence Gap:**
   - A workspace audit confirmed that **no verified quiet, soft-spoken, or whispered speech fixtures exist** in the repository.
   - The two diagnostic recordings (`cat1_karnataka_cm_1.wav` and `cat1_karnataka_cm_2.wav`) contain no spoken speech (verified room hiss/mic artifacts).
   - Therefore, while `0.74` / `0.75` successfully suppresses ambient noise, there is currently **no empirical evidence** establishing whether `0.74` / `0.75` clips or drops soft human speech.

4. **Part D — Recommendation:**
   - **Retain `0.70` provisionally.** In accordance with Stage 1.5H Decision Criteria, the threshold should not be raised blindly to `0.74` or `0.75` without verified quiet-speech recordings demonstrating speech preservation.
   - Future work should execute a controlled quiet-speech recording protocol and implement defensive boundary validation for `vad_threshold` (`0.0 < threshold < 1.0`, rejecting `NaN`/`inf`).

---

## 2. Part A — Verification of Existing Integration

Inspection of [agents/audio_agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py):

### 2.1 Configuration Precedence & Current Value
In [agents/audio_agent.py:L28](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L28) and [agents/audio_agent.py:L91-101](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L91-L101):
```python
DEFAULT_WHISPER_VAD_THRESHOLD: float = 0.70
```
Precedence order:
1. **Explicit Constructor Argument:** `vad_threshold` in `AudioAgent.__init__()` (if supplied and not `None`).
2. **Environment Variable:** `ARIS_WHISPER_VAD_THRESHOLD` (if set and successfully converted via `float()`).
3. **Default Constant:** `DEFAULT_WHISPER_VAD_THRESHOLD` (`0.70`).

### 2.2 Faster-Whisper API Behavior for `vad_parameters`
In [agents/audio_agent.py:L583-590](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L583-L590):
```python
vad_params = {"threshold": self.vad_threshold} if self.vad_threshold is not None else None
segments, _ = self._whisper_model.transcribe(
    filename,
    condition_on_previous_text=False,
    vad_filter=True,
    vad_parameters=vad_params,
    initial_prompt=self.initial_prompt,
)
```
- In `faster-whisper` (`faster_whisper/transcribe.py`), passing `vad_filter=True` triggers `get_speech_timestamps()` using the Silero VAD ONNX model.
- Passing `vad_parameters={"threshold": self.vad_threshold}` overrides the `threshold` field in `VadOptions`, while retaining other defaults (`min_speech_duration_ms=250`, `max_speech_duration_s=float('inf')`, `min_silence_duration_ms=2000`, `speech_pad_ms=400`).
- If Silero VAD detects no window with speech probability `>= threshold`, it returns an empty segment list `[]`. The Whisper acoustic model is completely bypassed, immediately returning an empty string.

### 2.3 Handling of Malformed, Out-of-Range, NaN, and Infinity Values

| Input Condition | Environment Variable (`ARIS_WHISPER_VAD_THRESHOLD`) | Constructor Argument (`vad_threshold`) | Faster-Whisper / Silero Runtime Effect |
| :--- | :--- | :--- | :--- |
| **Malformed string** (e.g. `"abc"`, `""`, `"0.7.0"`) | `ValueError` caught at line 98; **silent fallback** to default `0.70`. | Uncaught `ValueError` at line 92; **runtime crash** during `AudioAgent()` instantiation. | None (fails before transcribe). |
| **`"nan"` / `float("nan")`** | `float("nan")` succeeds without error. `self.vad_threshold = nan`. | `self.vad_threshold = nan`. | `prob >= nan` evaluates to `False` for every frame. **Silent failure:** All speech dropped; returns `""`. |
| **`"inf"` / `float("inf")`** | `float("inf")` succeeds without error. `self.vad_threshold = inf`. | `self.vad_threshold = inf`. | `prob >= inf` evaluates to `False`. **Silent failure:** All speech dropped; returns `""`. |
| **`"-inf"` / `float("-inf")`** | `float("-inf")` succeeds without error. `self.vad_threshold = -inf`. | `self.vad_threshold = -inf`. | `prob >= -inf` evaluates to `True`. **Silent failure:** VAD filter effectively bypassed. |
| **Out-of-range: `> 1.0`** (e.g. `1.5`) | Parsed without error. | Accepted without error. | Probability never exceeds 1.0. **Silent failure:** All speech dropped. |
| **Out-of-range: `< 0.0`** (e.g. `-0.5`) | Parsed without error. | Accepted without error. | Probability always `>= -0.5`. **Silent failure:** VAD filter effectively bypassed. |

**Audit Recommendation:** In a future stage, input validation should enforce:
```python
if math.isnan(val) or math.isinf(val) or not (0.0 < val < 1.0):
    raise ValueError(...) # or log warning and fallback to default
```

---

## 3. Part B — Isolated Threshold Comparison

### 3.1 Experimental Protocol
- **Script:** [scratch/run_stage_1_5h_vad_validation.py](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/run_stage_1_5h_vad_validation.py)
- **Output Artifact:** [scratch/stage_1_5h_vad_validation_results.json](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/stage_1_5h_vad_validation_results.json)
- **Model:** Faster-Whisper `tiny.en`, CPU, `int8`
- **Fixed Parameters:** `condition_on_previous_text=False`, `vad_filter=True`, `initial_prompt="ARIS assistant in Karnataka, Bengaluru, India. Topics: Chief Minister, North Dakota, biology, API."`
- **Evaluated Thresholds:** `0.50`, `0.70`, `0.74`, `0.75`

### 3.2 Full Results Matrix

| Fixture Filename | Category | Spoken Reference Text | Metric / Field | Thresh 0.50 | Thresh 0.70 | Thresh 0.74 | Thresh 0.75 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`cat2_api_design.wav`** | Valid Spoken | *"How should the frontend communicate with the API?"* | Transcript<br>Segs / Latency<br>WER / CER | `"How should I front-end communicate with the API?"`<br>1 seg / 0.312s<br>12.5% / 6.2% | `"How should I front-end communicate with the API?"`<br>1 seg / 0.331s<br>12.5% / 6.2% | `"How should I front-end communicate with the API?"`<br>1 seg / 0.326s<br>12.5% / 6.2% | `"How should I front-end communicate with the API?"`<br>1 seg / 0.303s<br>12.5% / 6.2% |
| **`cat2_bengaluru_weather.wav`** | Valid Spoken *(Label Mismatch)* | *"Who is the chief minister of Karnataka?"* | Transcript<br>Segs / Latency<br>WER / CER | `"Who is the Chief Minister of Karnataka?"`<br>1 seg / 0.294s<br>0.0% / 0.0% | `"Who is the Chief Minister of Karnataka?"`<br>1 seg / 0.297s<br>0.0% / 0.0% | `"Who is the Chief Minister of Karnataka?"`<br>1 seg / 0.298s<br>0.0% / 0.0% | `"Who is the Chief Minister of Karnataka?"`<br>1 seg / 0.294s<br>0.0% / 0.0% |
| **`cat2_biology_dev.wav`** | Valid Spoken | *"What is the latest development in biology?"* | Transcript<br>Segs / Latency<br>WER / CER | `"What is the latest development in biology?"`<br>1 seg / 0.293s<br>0.0% / 0.0% | `"What is the latest development in biology?"`<br>1 seg / 0.298s<br>0.0% / 0.0% | `"What is the latest development in biology?"`<br>1 seg / 0.283s<br>0.0% / 0.0% | `"What is the latest development in biology?"`<br>1 seg / 0.272s<br>0.0% / 0.0% |
| **`cat2_north_dakota_gov.wav`** | Valid Spoken | *"Who is the governor of North Dakota?"* | Transcript<br>Segs / Latency<br>WER / CER | `"Who is the governor of North Dakota?"`<br>1 seg / 0.276s<br>0.0% / 0.0% | `"Who is the governor of North Dakota?"`<br>1 seg / 0.253s<br>0.0% / 0.0% | `"Who is the governor of North Dakota?"`<br>1 seg / 0.260s<br>0.0% / 0.0% | `"Who is the governor of North Dakota?"`<br>1 seg / 0.272s<br>0.0% / 0.0% |
| **`cat3_unrelated_timer.wav`** | Valid Spoken | *"Set a timer for fifteen minutes and remind me to call John."* | Transcript<br>Segs / Latency<br>WER / CER | `"Set the timer for the 15 minutes minute, 15 minutes and reminds me to call."`<br>1 seg / 0.310s<br>66.7% / 50.0% | `"Set the timer for the contents minute, 50 minutes and reminds me to call."`<br>1 seg / 0.278s<br>58.3% / 48.3% | `"Set the timer for the contents minute, 50 minutes and reminds me to call."`<br>1 seg / 0.290s<br>58.3% / 48.3% | `"Set the timer for the contents minute, 50 minutes and reminds me to call."`<br>1 seg / 0.307s<br>58.3% / 48.3% |
| **`cat4_ambient_silence.wav`** | Ambient Silence | *(No speech)* | Transcript<br>Segs / Latency<br>Status | `"It's all over."`<br>1 seg / 0.260s<br>**Hallucination** | `"We've fallen over."`<br>1 seg / 0.250s<br>**Hallucination** | `""`<br>**0 segs** / 0.023s<br>**Clean Suppression** | `""`<br>**0 segs** / 0.025s<br>**Clean Suppression** |
| **`cat1_karnataka_cm_1.wav`** | Quiet Diagnostic | *(No speech spoken)* | Transcript<br>Segs / Latency<br>Status | `"Put in there, you learn my message."`<br>1 seg / 0.518s<br>Acoustic artifact | `"Put in there, you learn my message."`<br>1 seg / 0.260s<br>Acoustic artifact | `"Put in there, you learn my message."`<br>1 seg / 0.273s<br>Acoustic artifact | `"Put in there, you learn my message."`<br>1 seg / 0.277s<br>Acoustic artifact |
| **`cat1_karnataka_cm_2.wav`** | Quiet Diagnostic | *(No speech spoken)* | Transcript<br>Segs / Latency<br>Status | `""`<br>0 segs / 0.029s<br>Clean | `""`<br>0 segs / 0.033s<br>Clean | `""`<br>0 segs / 0.033s<br>Clean | `""`<br>0 segs / 0.031s<br>Clean |

### 3.3 Detailed Observations by Category

1. **Valid Spoken Speech (Cat 2 & 3):**
   - Transcripts across all 5 valid spoken fixtures remain completely stable across `0.70`, `0.74`, and `0.75`.
   - On `cat3_unrelated_timer.wav`, changing the threshold from `0.50` to `0.70+` shifted the speech start timestamp from `0.00s` to `0.02s`. This minor boundary adjustment altered the acoustic interpretation of the initial vocal stumble from `"15 minutes minute, 15 minutes"` to `"contents minute, 50 minutes"`, reducing WER from `66.7%` to `58.3%`. Between `0.70`, `0.74`, and `0.75`, the output is 100% identical.

2. **Ambient Room Noise (`cat4_ambient_silence.wav`):**
   - The ambient recording contains background room hiss and a faint acoustic click.
   - At `0.50`: Detected interval `[0.72s - 2.00s]`, decoded as `"It's all over."`.
   - At `0.70`: Detected interval `[0.78s - 1.70s]`, decoded as `"We've fallen over."`. The peak Silero VAD probability reached in this recording is approximately **`0.738`**.
   - At `0.74` and `0.75`: The peak probability falls below the threshold. **Zero segments are produced**, decoding is skipped entirely, execution finishes in `0.023s` (a 10x speedup), and no hallucination occurs.

3. **Quiet Diagnostic Recordings (`cat1_karnataka_cm_1.wav` & `cat1_karnataka_cm_2.wav`):**
   - Neither recording contains human speech. They were recorded as silent diagnostic noise tests.
   - `cat1_karnataka_cm_2.wav` is completely clean (0 segments) across all thresholds.
   - `cat1_karnataka_cm_1.wav` contains a high-amplitude mechanical/acoustic pop whose Silero probability exceeds `0.75`, continuing to produce `"Put in there, you learn my message."` across all tested thresholds.

---

## 4. Part C — Quiet-Speech Evidence Gap Analysis

### 4.1 Inspection Findings
- A comprehensive search of the codebase and test assets confirmed that **no verified quiet, soft-spoken, or whispered speech audio exists** in the repository.
- The existing fixtures consist solely of:
  - 5 normal-volume spoken queries (`cat2` and `cat3`).
  - 2 silent diagnostic noise recordings (`cat1`).
  - 1 ambient room noise recording (`cat4`).
- **Evidence Gap:** We have empirical confirmation that `0.74` and `0.75` preserve normal-volume speech and reject ambient noise. However, we have **zero empirical data** on whether `0.74` or `0.75` prematurely clips or suppresses:
  - Soft or tired human voices.
  - Whispered commands.
  - Distant speech (e.g., 2–3 meters away from the microphone).

### 4.2 Recommended Controlled Future Recording Protocol
Before any threshold above `0.70` can be deployed to production, a dedicated evaluation corpus must be collected following this protocol:
1. **Acoustic Conditions:**
   - **Condition A (Soft Voice):** Normal vocal tone spoken at ~45–50 dBA sound pressure level (SPL) at 0.5m.
   - **Condition B (Whisper):** Whispered speech at ~35–40 dBA SPL at 0.5m.
   - **Condition C (Far-Field):** Normal vocal tone spoken at a distance of 2.0m.
2. **Standard Lexicon:**
   - Use standard query sentences:
     - *"Who is the chief minister of Karnataka?"*
     - *"Set a timer for fifteen minutes."*
     - *"What is the weather in Bengaluru?"*
3. **Evaluation Metric:**
   - Measure Silero peak speech probability on each utterance.
   - Confirm segment boundary onset (`speech_pad_ms` preservation) and verify `WER == 0%` relative to baseline.

---

## 5. Part D — Decision Criteria & Final Recommendation

### 5.1 Decision Criteria Evaluation
- **Criterion 1 (Noise Rejection):** `0.74` and `0.75` completely eliminate the ambient noise hallucination on `cat4_ambient_silence.wav`, whereas `0.70` does not.
- **Criterion 2 (Speech Preservation):** `0.70`, `0.74`, and `0.75` all preserve 100% of the current valid spoken fixtures.
- **Criterion 3 (Quiet-Speech Safety):** Cannot be verified due to the quiet-speech evidence gap identified in Part C.
- **Stage 1.5H Instruction:** *"If the current fixtures cannot establish the trade-off, recommend keeping 0.70 provisionally and gathering better evidence later rather than raising it blindly."*

### 5.2 Recommendation
1. **Maintain Production Threshold at `0.70` Provisionally:**
   - Do not raise the production default threshold to `0.74` or `0.75` at this time.
   - Although `0.74`/`0.75` cleanly suppresses `cat4_ambient_silence.wav`, raising it without quiet-speech evidence introduces an unquantified risk of dropping soft human utterances in real-world deployment.
2. **Runtime Overrides Available Immediately:**
   - The existing architecture already supports overriding the threshold without code changes via the environment variable:
     ```bash
     $env:ARIS_WHISPER_VAD_THRESHOLD="0.75"
     ```
   - Operators experiencing ambient noise hallucinations in noisy environments can opt-in to `0.75` immediately via environment configuration.
3. **Defensive Input Validation (Future Implementation):**
   - In the next implementation stage, add explicit sanitization in `AudioAgent.__init__()` to reject `NaN`, `inf`, and out-of-range thresholds (`val <= 0.0 or val >= 1.0`), preventing silent STT drops.

---

## 6. Audit Limitations & Environmental Context
- **Testing Scope:** All tests were conducted offline using Faster-Whisper `tiny.en` on CPU (`int8`) with existing WAV fixtures.
- **Physical Microphone Testing:** Not conducted during this read-only stage.
- **Hardware Target:** Tests reflect Windows x86_64 execution. Deployment to Raspberry Pi 5 requires validating that Silero ONNX runtime latency remains under 50ms per second of audio.

---

No production changes made. Awaiting operator review and explicit approval.
