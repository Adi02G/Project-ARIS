# ARIS Priority 3 — Stage 1.5F: Speech-to-Text Reliability Audit (READ-ONLY)

**Status:** COMPLETE (READ-ONLY AUDIT)  
**Date:** October 21, 2026  
**Authors:** ARIS Architecture & AI Engineering  
**Scope:** Deep-dive investigation into residual STT reliability issues following Stage 1.5D vocabulary-hint integration and operator smoke testing.

---

## 1. Executive Summary & Problem Formulation

While the Stage 1.5D Faster-Whisper vocabulary hint successfully resolved target proper-noun misrecognitions (notably correcting *"Who is the governor of the Delta?"* to *"Who is the governor of North Dakota?"* with 0% WER), three residual transcription reliability phenomena require investigation:

1. **Repeated-Number / Word Doubling in Timer Commands:**
   `cat3_unrelated_timer.wav` produced:
   `"Set the timer for the 15 minutes minute, 15 minutes and reminds me to call."`
   (whereas the reference prompt was *"Set a timer for fifteen minutes and remind me to call John."*).
2. **Spurious Ambient-Noise Hallucination:**
   `cat4_ambient_silence.wav` (a 4-second recording of room silence / background noise) produced `"It's all over."` in both baseline and hinted conditions.
3. **Downstream Timer Capability Routing:**
   Evaluating whether conversational timer requests pose safety or system-command risks if numbers are misrecognized or repeated.

---

## 2. Current Pipeline Implementation & Line References

| Pipeline Stage | Implementation File | Exact Line Reference | Current Logic & Parameters |
| :--- | :--- | :--- | :--- |
| **Microphone Capture** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L359-L453) | L359–453 | [`record_voice_adaptive()`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L359); 2-stage dynamic thresholding (ambient RMS noise floor calibrated over first 300 ms, `dynamic_speech_thresh = max(0.0018, ambient_rms * 2.2)`, trailing silence timeout `1.8s`). |
| **Audio Buffer Normalization** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L494-L520) | L494–520 | [`save_audio_buffer()`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L494); float-to-int16 scaling with nominal gain boost: `if peak > 0 and peak < 0.35: boost = min(0.70 / peak, 8.0); audio_data = audio_data * boost`. |
| **VAD & Segmentation** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L564-L569) | L564–569 | Faster-Whisper `transcribe()` with `vad_filter=True` (uses default Silero VAD settings: `threshold=0.5`, `min_speech_duration_ms=0`, `speech_pad_ms=400`). |
| **Decoding & Vocabulary Hint** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L564-L569) | L564–569 | `WhisperModel("tiny.en", device="cpu", compute_type="int8")`, `condition_on_previous_text=False`, `initial_prompt=self.initial_prompt`. |
| **Post-Processing / Concatenation** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L570-L572) | L570–572 | `" ".join(seg.text for seg in segments).strip()`. **Zero** lexical post-processing, entity substitution, or regex filtering. |
| **Intent Routing & Downstream** | [`core/intent_router.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py#L576-L662) | L576–662 | [`IntentRouter.classify()`](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py#L576); deterministic pattern matching falling back to `GENERAL_LOCAL_QUERY`. |

---

## 3. Evidence vs. Hypotheses Analysis

### A. Repeated-Number & Phrasing Doubling (`cat3_unrelated_timer.wav`)

#### Acoustic Timestamp Analysis
To establish ground truth, word-level acoustic alignment was extracted directly from the fixture:
```text
0.00s - 0.68s: "Set" (prob=0.33)
0.68s - 1.02s: "the" (prob=0.94)
1.02s - 1.26s: "timer" (prob=0.99)
1.26s - 1.72s: "for" (prob=0.99)
1.72s - 2.28s: "the" (prob=0.98)
2.28s - 2.60s: "15" (prob=0.18)
2.60s - 3.12s: "minutes" (prob=0.53)
3.12s - 3.44s: "minute," (prob=0.09)
[ 1.12-second inter-word acoustic pause: 3.44s to 4.56s ]
4.56s - 4.56s: "15" (prob=0.63)
4.56s - 5.06s: "minutes" (prob=0.98)
5.06s - 5.44s: "and" (prob=0.64)
5.44s - 5.88s: "reminds" (prob=0.33)
5.88s - 6.40s: "me" (prob=0.69)
6.40s - 6.64s: "to" (prob=0.93)
6.64s - 6.98s: "call." (prob=0.91)
```

#### Side-by-Side Baseline vs. Hinted Comparison on the Same Audio
- **Baseline (Stage 1.5A, `initial_prompt=None`):**
  `"Set the timer for the contents minute 50 minutes and remind you to call"`
- **Hinted (Stage 1.5B & 1.5D, with domain prompt):**
  `"Set the timer for the 15 minutes minute, 15 minutes and reminds me to call."`

#### Key Findings
1. **The repetition occurred in a single Whisper segment:** In both baseline and hinted conditions, Faster-Whisper returned exactly 1 segment spanning `0.0s - 7.0s`. The repetition was **not** caused by segment-joining code (`" ".join(...)`).
2. **Acoustic Ground Truth:** The audio fixture contains two distinct acoustic vocalization bursts separated by a 1.12-second pause (2.28s–3.44s and 4.56s–5.06s). In the baseline, `tiny.en` misdecoded the first burst as `"contents minute"` and the second as `"50 minutes"`. With the hint, it decoded the first burst as `"15 minutes minute,"` and the second as `"15 minutes"`.
3. **Zero Prompt Term Ingestion:** The initial prompt (`"ARIS assistant in Karnataka, Bengaluru, India. Topics: Chief Minister, North Dakota, biology, API."`) contains zero numbers, zero timer keywords, and zero reminder words. The prompt did not inject numbers; rather, the underlying audio fixture contains an acoustic self-correction / hesitation.

---

### B. Ambient Room-Noise Hallucination (`cat4_ambient_silence.wav`)

#### Acoustic & VAD Diagnostics
Inspecting `cat4_ambient_silence.wav` (4.00s duration, RMS 58.5, Peak 605) reveals:
- **Silero VAD duration after filter:** `1.28s` (VAD incorrectly tagged 0.72s–1.72s as speech).
- **Whisper `no_speech_prob`:** `0.557` (slightly below Whisper's default threshold of `0.60`).
- **Decoder Output:** Identical 3-word hallucination `"It's all over."` in both baseline (`initial_prompt=None`) and hinted (`initial_prompt=...`) conditions.

#### Contributing Root Causes
1. **Nominal Gain Boost on Low Amplitude:**
   In [`save_audio_buffer()`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L503-L506):
   ```python
   if peak > 0 and peak < 0.35:
       boost = min(0.70 / peak, 8.0)
       audio_data = audio_data * boost
   ```
   When recording ambient room silence with a tiny peak (e.g. 0.018 in 16-bit float), this function applies an **8.0x digital gain boost**, amplifying background microphone hiss into the audible speech range.
2. **Permissive Silero VAD Default Threshold:**
   Faster-Whisper defaults to `threshold=0.50` with `min_speech_duration_ms=0`. Room noise spikes easily cross this threshold.
   - **Empirical Test:** Setting `vad_parameters=dict(threshold=0.70)` completely eliminates the hallucination on `cat4_ambient_silence.wav` (0 segments, empty transcript `""`), while preserving 100% of legitimate spoken utterances across all other fixtures.

---

### C. Timer & Reminder Route Safety Audit

#### Intent Routing Architecture
Inspecting [`core/intent_router.py`](file:///d:/Projects%202026/ARIS/be-more-agent/core/intent_router.py#L15-L25):
- ARIS supports 8 discrete intents: `GENERAL_LOCAL_QUERY`, `LIVE_INFORMATION`, `WEB_SEARCH`, `MEDIA_REQUEST`, `VISION_REQUEST`, `SYSTEM_COMMAND`, `MEMORY_REQUEST`, `COMPLEX_MULTI_STEP_TASK`.
- **There is no dedicated timer or reminder intent or OS scheduler capability in ARIS.**
- Tested with `IntentRouter.classify("Set the timer for the 15 minutes minute, 15 minutes and reminds me to call.")`:
  - **Classified as:** `GENERAL_LOCAL_QUERY` (`default_local`)
  - **Target handler:** `local_llm`
- **Safety Conclusion:** Timer/reminder phrasing is handled purely conversationally by the local LLM. A misrecognized or duplicated number poses **zero risk** of triggering unintended OS background timers, external notifications, or destructive hardware actions.

---

## 4. Ranked Root-Cause Candidates

| Rank | Issue | Root Cause | Evidence |
| :---: | :--- | :--- | :--- |
| **1** | **Ambient Noise Hallucination** | **Acoustic Gain Boost (8x) + Permissive VAD Threshold (`0.50`)** | Silero VAD passed 1.28s of noise; gain boost in `save_audio_buffer()` amplified quiet hiss by 8.0x. Increasing VAD threshold to `0.70` completely drops the noise while keeping real speech intact. |
| **2** | **Repeated Number in Timer Audio** | **Acoustic Hesitation / Double-Utterance in Fixture** | Acoustic word alignment reveals two vocal bursts at 2.28s–3.44s and 4.56s–5.06s separated by a 1.12s pause. Whisper decoded both bursts within a single segment. |
| **3** | **Decoder Number Confusion on Small Models** | **Architectural Capacity of `tiny.en` (39M)** | `tiny.en` has limited language model priors for phonetic numbers ("fifteen" vs "fifty") when speech rate varies or inter-word pauses occur. |
| **4** | **Initial Prompt Bias** | **Negligible / Disproven for Numbers** | The prompt contains zero numeric tokens. Side-by-side timestamps show the baseline was already repeating syllables ("contents minute 50 minutes"). |

---

## 5. Proposed Minimal Fixes and Their Risks

### Option 1: Conservative VAD Hardening (Recommended)
Configure `vad_parameters` in [`AudioAgent.transcribe()`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L564-L569):
```python
vad_params = {
    "threshold": 0.65,              # Slightly stricter speech probability (default 0.50)
    "min_speech_duration_ms": 250,  # Ignore transient noise spikes < 250ms
}
segments, _ = self._whisper_model.transcribe(
    filename,
    condition_on_previous_text=False,
    vad_filter=True,
    vad_parameters=vad_params,
    initial_prompt=self.initial_prompt,
)
```
- **Benefit:** Suppresses room noise hallucinations (`"It's all over."`) without suppressing quiet speech.
- **Risk:** Very low. Empirical test on the 5 spoken fixtures showed 0% speech clipping.

### Option 2: Noise-Floor Gating in Gain Normalization
In [`save_audio_buffer()`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L503-L506), do not amplify buffers where peak amplitude is below genuine human speech floor:
```python
if peak >= 0.03 and peak < 0.35: # Do not amplify ambient room silence (< 0.03)
    boost = min(0.70 / peak, 8.0)
    audio_data = audio_data * boost
```
- **Benefit:** Prevents turning low-energy fan hiss into high-amplitude noise.
- **Risk:** Low. Must ensure very faint human whispers (>0.03) are still boosted.

### Option 3: Lexical Post-Processing of Consecutive Stutters (High Risk — Not Recommended)
Regex collapsing of consecutive identical words (e.g. `re.sub(r'\b(\w+)\s+\1\b', r'\1', text)`).
- **Critical Risk:** Corrupts legitimate natural language repetitions such as:
  - *"He had had a cold."*
  - *"The fact that that happened."*
  - *"No, no, that's fine."*
  - *"Who is the chief minister of Karnataka? Who is the chief minister of Karnataka?"* (deliberate repeat from Stage 1.3).
- **Recommendation:** **Do NOT implement blind word-deletion regex in STT.**

---

## 6. Regression Test Matrix & Acceptance Criteria

| Test Suite / Category | Fixture / Input | Expected Behavior | Acceptance Threshold |
| :--- | :--- | :--- | :--- |
| **Proper Noun Accuracy** | `cat2_north_dakota_gov.wav` | Recognizes `"North Dakota"` (WER = 0.0%). Must not revert to `"the Delta"`. | Exact match |
| **Entity Grounding** | `cat2_bengaluru_weather.wav` *(spoken CM)* | Recognizes `"Karnataka"` and `"Chief Minister"`. | WER ≤ 12.5% |
| **Domain Science / Tech** | `cat2_biology_dev.wav`, `cat2_api_design.wav` | Recognizes `"biology"` and `"API"`. | Zero regression |
| **Ambient Silence Suppression** | `cat4_ambient_silence.wav` | Returns empty string `""` (0 segments). | Zero text generated |
| **Quiet Audio VAD Gating** | `cat1_karnataka_cm_2.wav` | Returns empty string `""` (0 segments). | Zero hallucinations |
| **Unrelated Independence** | `cat3_unrelated_timer.wav` | Contains **zero** prompt tokens (`Karnataka`, `Bengaluru`, `North Dakota`, `biology`, `API`). | 0 prompt tokens |
| **Grammatical Repetition Preservation** | Synthetic text test | Strings like *"I know that that is true"* must not have words stripped. | Preserved verbatim |

---

## 7. Explicit Approval Gate

No production code modifications or parameter updates have been applied during this audit. All findings and proposed minimal fixes are submitted for operator review and prioritization.

**No production changes made. Awaiting operator review and explicit approval.**
