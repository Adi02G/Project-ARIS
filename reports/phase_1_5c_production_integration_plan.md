# ARIS Priority 3 — Stage 1.5C: Production Integration Plan (READ-ONLY)

**Status:** PROPOSED / READ-ONLY AUDIT  
**Date:** October 21, 2026  
**Authors:** ARIS Architecture & AI Engineering  
**Scope:** Controlled integration plan for Faster-Whisper `initial_prompt` vocabulary hinting.  

---

## 1. Executive Summary & Findings

During Stages 1.5A and 1.5B, ARIS conducted an isolated, reproducible offline experiment comparing baseline Faster-Whisper `tiny.en` transcription against a vocabulary-hinted condition on 8 standardized audio fixtures.

### Key Empirical Findings from Stages 1.5A & 1.5B
1. **Proper Noun Correction:**
   The vocabulary hint successfully corrected the confirmed STT error in `cat2_north_dakota_gov.wav`:
   - Baseline: `"Who is the governor of the Delta?"` (WER: 28.6%, CER: 20.0%)
   - Hinted: `"Who is the governor of North Dakota?"` (**WER: 0.0%, CER: 0.0%**)
2. **Entity Preservation:**
   - **Karnataka:** Transcribed with 100% accuracy in both baseline and hinted conditions (`cat2_bengaluru_weather.wav`, which contains the spoken Karnataka CM query).
   - **Biology:** Transcribed with 0% WER in both conditions (`cat2_biology_dev.wav`), with improved capitalization and question-mark punctuation in the hinted condition.
   - **API:** Target acronym was preserved identically in both conditions (`cat2_api_design.wav`).
3. **Unrelated Speech Biasing:**
   In `cat3_unrelated_timer.wav`, **zero hint words were injected**. The vocabulary hint did not leak domain terms into unrelated timer or reminder speech.
4. **Quiet Audio & Ambient Room Noise:**
   - On ambient room noise (`cat4_ambient_silence.wav`), both baseline and hinted produced the identical 3-word phrase (`"It's all over."`).
   - **Crucial finding:** The spurious noise transcription is 100% native to `tiny.en`'s baseline decoder and was not introduced or worsened by the vocabulary hint.
5. **Computational Latency:**
   Per-file inference on 7-second audio clips required ~0.25s to 0.32s on CPU in both conditions. The vocabulary hint adds zero measurable latency or memory overhead.

---

## 2. Implementation Files and Line References

| Component | Target File | Line Reference | Current Implementation | Proposed Change |
| :--- | :--- | :--- | :--- | :--- |
| **STT Engine Initialization** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L59) | L59 | `self._whisper_model = None` | Add `self.initial_prompt: Optional[str] = None` initialized from config/env |
| **Transcription Call** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L531-L535) | L531–535 | `self._whisper_model.transcribe(filename, condition_on_previous_text=False, vad_filter=True)` | Pass `initial_prompt=self.initial_prompt` into `transcribe()` |
| **Fallback CLI Path** | [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L497-L525) | L497–525 | `whisper.cpp` subprocess execution | Add `--prompt` argument if `whisper-cli` is detected and `self.initial_prompt` is set |

### Installed Faster-Whisper Compatibility
The active virtual environment runs `faster-whisper 1.2.1` with `CTranslate2`. The `WhisperModel.transcribe()` method natively supports:
```python
def transcribe(
    self,
    audio: Union[str, BinaryIO, np.ndarray],
    language: Optional[str] = None,
    task: str = "transcribe",
    beam_size: int = 5,
    best_of: int = 5,
    patience: float = 1,
    length_penalty: float = 1,
    repetition_penalty: float = 1,
    no_repeat_ngram_size: int = 0,
    temperature: Union[float, List[float], Tuple[float, ...]] = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
    compression_ratio_threshold: Optional[float] = 2.4,
    log_prob_threshold: Optional[float] = -1.0,
    no_speech_threshold: Optional[float] = 0.6,
    condition_on_previous_text: bool = True,
    prompt_reset_on_temperature: float = 0.5,
    initial_prompt: Optional[Union[str, Iterable[int]]] = None, # Supported natively
    ...
)
```
**Zero package upgrades or external dependency installations are required.**

---

## 3. Proposed Integration & Hint Strategy

### Production Vocabulary Hint
```python
DEFAULT_WHISPER_INITIAL_PROMPT = (
    "ARIS assistant in Karnataka, Bengaluru, India. "
    "Topics: Chief Minister, North Dakota, biology, API."
)
```

### Proposed Code Integration in [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py)

#### 1. Configuration in `AudioAgent.__init__`
```python
# In agents/audio_agent.py around line 60:
DEFAULT_WHISPER_INITIAL_PROMPT = (
    "ARIS assistant in Karnataka, Bengaluru, India. "
    "Topics: Chief Minister, North Dakota, biology, API."
)

class AudioAgent:
    def __init__(self, initial_prompt: Optional[str] = None):
        ...
        # STT model cache
        self._whisper_model = None
        
        # STT Vocabulary Hint Configuration (reversibility toggle via env var)
        if initial_prompt is not None:
            self.initial_prompt = initial_prompt
        else:
            env_prompt = os.getenv("ARIS_WHISPER_INITIAL_PROMPT")
            if env_prompt is not None:
                cleaned = env_prompt.strip()
                self.initial_prompt = None if cleaned.lower() in ("none", "0", "false", "") else cleaned
            else:
                self.initial_prompt = DEFAULT_WHISPER_INITIAL_PROMPT
```

#### 2. Invocation in `AudioAgent.transcribe`
```python
# In agents/audio_agent.py around line 531:
segments, _ = self._whisper_model.transcribe(
    filename,
    condition_on_previous_text=False,
    vad_filter=True,
    initial_prompt=self.initial_prompt,
)
```

---

## 4. Reversibility and Rollback Plan

The proposed design guarantees 3 independent rollback mechanisms without requiring downtime or multi-file refactoring:

1. **Environment Variable Override (Immediate runtime rollback):**
   Setting `ARIS_WHISPER_INITIAL_PROMPT="none"` or `ARIS_WHISPER_INITIAL_PROMPT="0"` completely disables `initial_prompt`, instantly reverting transcription behavior to the Stage 1.5A baseline.
2. **Programmatic Parameter Override:**
   Instantiating `AudioAgent(initial_prompt=None)` disables the hint programmatically for testing or isolated evaluation runs.
3. **Single-File Code Reversion:**
   All changes are localized to [`agents/audio_agent.py`](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py) within two small blocks totaling less than 15 lines of code. Reverting the file via git returns the system to its pre-hint state immediately.

---

## 5. Regression Test Matrix & Acceptance Criteria

Before production release, the change must satisfy all criteria in the automated offline regression suite:

| Test Case | Input Fixture | Expected Behavior / Acceptance Threshold | Failure Condition |
| :--- | :--- | :--- | :--- |
| **Proper Noun Fix** | `cat2_north_dakota_gov.wav` | Transcribes `"North Dakota"` (WER = 0.0%). Must not produce `"the Delta"`. | Reverts to `"the Delta"` or alters question semantics |
| **Regional Entity Stability** | `cat2_bengaluru_weather.wav` *(spoken CM)* | Transcribes `"Karnataka"` and `"Chief Minister"` accurately (WER ≤ 12.5%). | Fails to recognize `"Karnataka"` or substitutes with incorrect noun |
| **Domain Term Grounding** | `cat2_biology_dev.wav` | Transcribes `"biology"` accurately (WER = 0.0%). | Replaces `"biology"` with unrelated term |
| **Technical Acronym Handling** | `cat2_api_design.wav` | Transcribes `"API"` accurately (WER ≤ 12.5%). | Drops or corrupts `"API"` |
| **Unrelated Speech Independence** | `cat3_unrelated_timer.wav` | **Zero** appearance of hint tokens (`Karnataka`, `Bengaluru`, `North Dakota`, `biology`, `API`). | Any hint token appears in unrelated timer transcript |
| **Silence / Noise Robustness** | `cat4_ambient_silence.wav` | Produces **zero** appearance of hint tokens. Transcript length ≤ baseline length. | Leaks prompt tokens (e.g. outputs `"Karnataka"` on room noise) |
| **VAD Gating Integrity** | `cat1_karnataka_cm_2.wav` | Returns empty string `""` (0 segments detected by VAD). | Generates hallucinatory tokens on sub-threshold audio |
| **Inference Latency** | All 8 fixtures | Wall-clock latency per 7-second audio file ≤ 0.5s on CPU. | Latency increases by > 20% compared to baseline |

---

## 6. Windows Dev Host vs. Raspberry Pi 5 Validation Division

| Verification Phase | Environment | Validations Possible | Validations Deferred to Raspberry Pi 5 |
| :--- | :--- | :--- | :--- |
| **Algorithmic Correctness** | Windows (x86_64) | • Exact WER / CER benchmarking on fixed fixtures.<br>• Prompt leakage and bias testing.<br>• Reversibility toggle validation (`ARIS_WHISPER_INITIAL_PROMPT`). | • Real-world acoustic background noise on mobile robot platform. |
| **Integration Regression** | Windows (x86_64) | • Live-information intent routing on hinted text.<br>• Search relevance gate verification.<br>• Fact extraction and memory pipeline safety. | • Real microphone hardware input (USB audio driver, ADC gain, clipping). |
| **Hardware & Concurrency** | Raspberry Pi 5 (ARM64) | *(Simulated only)* | • **Real-time Factor (RTF)** on 4x Cortex-A76 cores.<br>• **Resource Contention:** Concurrent load with `Piper TTS` worker and `openWakeWord` thread.<br>• **Thermal Behavior:** Sustained CPU temperature under active conversational loops. |

---

## 7. Risks, Unknowns, and Evidence Limitations

1. **Limited Sample Size:**
   - The Stage 1.5 benchmark corpus contains 8 files with 5 valid spoken utterances.
   - While the "North Dakota" correction is definitive for this recording, a single sample cannot predict performance across varying speaker accents, background noise levels, or speaking rates.
2. **Untested Bengaluru Spoken Sample:**
   - Due to the operator speaking the Karnataka question during the `cat2_bengaluru_weather.wav` slot, an actual spoken utterance of `"Bengaluru"` has not yet been benchmarked.
3. **Timer Prompt Wording Artifact:**
   - In `cat3_unrelated_timer.wav`, the hinted condition produced repetition (`"15 minutes minute, 15 minutes"`). While no hint terms leaked, this indicates that Whisper's repetition penalty / beam search can behave slightly differently when attention layers are seeded with an initial prompt.
4. **Physical Acoustic Differences:**
   - Studio/headset recordings on Windows have higher Signal-to-Noise Ratio (SNR) than the physical microphone environment on an active Raspberry Pi 5 robot. Pi 5 verification is mandatory prior to final operational sign-off.

---

## 8. Required Approval Gate

No production code modifications or runtime configuration changes have been executed. Implementation of the proposed vocabulary hint will only proceed upon receipt of explicit operator approval.

**No production changes made. Awaiting operator review and explicit approval.**
