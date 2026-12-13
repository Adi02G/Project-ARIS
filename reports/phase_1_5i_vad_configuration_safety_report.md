# Stage 1.5I: VAD Configuration Safety Report (CONTROLLED IMPLEMENTATION)

**Date:** 2026-10-21  
**Author:** ARIS Speech-to-Text Pipeline Working Group  
**Status:** Completed (CONTROLLED IMPLEMENTATION)  
**Target File:** `agents/audio_agent.py`  
**Test Suite:** `scratch/test_whisper_vocabulary_hint.py`  

---

## 1. Executive Summary

Stage 1.5I resolved critical configuration vulnerabilities identified during the Stage 1.5H VAD audit in [agents/audio_agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py). The implementation adds strict, fail-fast input validation for Voice Activity Detection (VAD) thresholds without changing the production default threshold (`0.70`) or disturbing runtime transcription behavior for valid configurations.

### Summary of Changes:
1. **Default Threshold Preserved:** `DEFAULT_WHISPER_VAD_THRESHOLD` remains fixed at `0.70`.
2. **Fail-Fast Boundary Validation:** Implemented `AudioAgent._validate_vad_threshold()` enforcing that VAD thresholds must be finite numeric values strictly within the open interval `(0.0, 1.0)`.
3. **Rejection of Unsafe Float Values:** Explicitly rejects `float("nan")`, `float("inf")`, and `float("-inf")`, preventing the silent suppression of speech observed when `threshold = NaN`.
4. **Actionable Error Messages:** Replaced silent fallback on invalid environment variables with explicit, descriptive `ValueError` exceptions, ensuring operators are immediately alerted to configuration errors rather than running silently with unintended defaults.
5. **Constructor & Environment Parity:** Both constructor arguments (`vad_threshold`) and environment variables (`ARIS_WHISPER_VAD_THRESHOLD`) are validated under identical safety criteria.
6. **Precedence Maintained:** Explicit constructor argument > Environment variable > Default constant.
7. **Regression Testing:** Extended `scratch/test_whisper_vocabulary_hint.py` with 10 focused test scenarios covering defaults, overrides, boundaries, `NaN`/`inf`, and transcription parameter preservation. All 23 tests passed in 0.005s.

---

## 2. Problem Statement & Prior Vulnerabilities

The Stage 1.5H audit revealed several failure modes in previous threshold parsing:
- **Silent Speech Suppression via NaN:** Python's `float("nan")` parsed successfully without raising `ValueError`. When passed to Silero VAD, comparisons (`prob >= nan`) evaluated to `False` for every audio chunk, silently muting all user speech and returning empty strings (`""`) without log warnings or errors.
- **Silent VAD Filter Bypass via Negative Infinity:** `float("-inf")` and values `< 0.0` caused `prob >= -inf` to always evaluate to `True`, effectively bypassing VAD filtering and passing all background noise to Whisper.
- **Silent Fallback Concealing Configuration Errors:** When `ARIS_WHISPER_VAD_THRESHOLD` contained invalid strings (e.g. `"0.7.0"`, `"abc"`), the code silently fell back to `0.70` without warning, concealing operator typos.
- **Constructor Exception Inconsistency:** Non-numeric constructor arguments caused unhandled `ValueError` crashes without context, while out-of-range floats passed silently.

---

## 3. Implementation Details

### 3.1 Code Modifications in `agents/audio_agent.py`

#### 1. Import `math`
Added `import math` to standard library imports in [agents/audio_agent.py:L11](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L11).

#### 2. Configuration Resolution in `__init__`
Updated lines 91–105 of [agents/audio_agent.py](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L91-L105):
```python
        # STT VAD Threshold Configuration (Candidate: 0.70)
        # Precedence:
        # 1. Explicit constructor argument vad_threshold (if supplied).
        # 2. Environment variable ARIS_WHISPER_VAD_THRESHOLD (if set).
        # 3. DEFAULT_WHISPER_VAD_THRESHOLD (0.70).
        # Fail-fast validation: Only finite numeric values strictly in (0.0, 1.0) are accepted.
        # Malformed strings, NaN, infinity, and out-of-range values raise ValueError.
        if vad_threshold is not None:
            self.vad_threshold = self._validate_vad_threshold(
                vad_threshold, source="constructor argument 'vad_threshold'"
            )
        else:
            env_vad = os.getenv("ARIS_WHISPER_VAD_THRESHOLD")
            if env_vad is not None:
                self.vad_threshold = self._validate_vad_threshold(
                    env_vad.strip(), source="environment variable 'ARIS_WHISPER_VAD_THRESHOLD'"
                )
            else:
                self.vad_threshold = DEFAULT_WHISPER_VAD_THRESHOLD
```

#### 3. Validation Helper `_validate_vad_threshold`
Added static method to `AudioAgent` in [agents/audio_agent.py:L109-137](file:///d:/Projects%202026/ARIS/be-more-agent/agents/audio_agent.py#L109-L137):
```python
    @staticmethod
    def _validate_vad_threshold(val: Any, source: str = "vad_threshold") -> float:
        """Validate and return a VAD threshold value.

        Must be a finite numeric value strictly greater than 0.0 and strictly less than 1.0.
        Raises ValueError with an actionable message if invalid.
        """
        try:
            parsed = float(val)
        except (ValueError, TypeError) as e:
            raise ValueError(
                f"Invalid VAD threshold from {source}: {val!r}. "
                f"Expected a finite numeric value strictly between 0.0 and 1.0."
            ) from e

        if math.isnan(parsed) or math.isinf(parsed):
            raise ValueError(
                f"Invalid VAD threshold from {source}: {val!r}. "
                f"Threshold cannot be NaN or infinity; must be finite."
            )

        if not (0.0 < parsed < 1.0):
            raise ValueError(
                f"Invalid VAD threshold from {source}: {parsed}. "
                f"Threshold must be strictly greater than 0.0 and strictly less than 1.0 (exclusive)."
            )

        return parsed
```

### 3.2 Policy Verification
- **Unset Environment Variable:** When `ARIS_WHISPER_VAD_THRESHOLD` is not set, `AudioAgent` continues to use `DEFAULT_WHISPER_VAD_THRESHOLD` (`0.70`).
- **Valid Explicit Configuration:** Finite numeric values between `0.0` and `1.0` (e.g. `0.74`, `0.75`, `"0.75"`) are accepted and passed directly to Faster-Whisper's `vad_parameters={"threshold": ...}`.
- **Invalid Configuration:** Any invalid configuration (non-numeric, NaN, infinity, `<= 0.0`, `>= 1.0`) raises a descriptive `ValueError` during initialization, preventing execution under corrupted or unintended acoustic parameters.

---

## 4. Regression & Unit Test Verification

### 4.1 Focused STT/VAD Test Suite
The unit test suite in [scratch/test_whisper_vocabulary_hint.py](file:///d:/Projects%202026/ARIS/be-more-agent/scratch/test_whisper_vocabulary_hint.py) was expanded with a dedicated `TestWhisperVADConfigurationSafety` test class and new transcription invocation assertions covering the 10 required test criteria:

| # | Requirement | Test Method | Test Inputs | Result |
| :--- | :--- | :--- | :--- | :--- |
| **1** | Default threshold is 0.70 | `test_default_vad_threshold_is_0_70` | Unset env, no constructor arg | **PASS** (`agent.vad_threshold == 0.70`) |
| **2** | Valid constructor overrides | `test_valid_constructor_overrides` | `0.50`, `0.70`, `0.74`, `0.75`, `0.85`, `0.01`, `0.99`, `"0.65"` | **PASS** |
| **3** | Valid environment overrides | `test_valid_environment_overrides` | `"0.50"`, `"0.70"`, `"0.74"`, `"0.75"`, `"0.85"`, `" 0.72 "` | **PASS** |
| **4** | Invalid non-numeric env values | `test_invalid_non_numeric_environment_values_raise_value_error` | `"abc"`, `"none"`, `""`, `" "`, `"0.7.0"`, `"$0.70"`, `"true"`, `"null"` | **PASS** (`ValueError` raised) |
| **5** | `nan`, `inf`, and `-inf` | `test_nan_and_infinity_environment_values_raise_value_error` | `"nan"`, `"NaN"`, `"NAN"`, `"inf"`, `"-inf"`, `"+inf"`, `"Infinity"`, `"-Infinity"` | **PASS** (`ValueError` raised) |
| **6** | Thresholds at 0.0 and 1.0 | `test_boundary_thresholds_0_and_1_raise_value_error` | `0.0`, `1.0`, `"0.0"`, `"1.0"`, `"0"`, `"1"` (via constructor & env) | **PASS** (`ValueError` raised) |
| **7** | Thresholds below 0.0 and above 1.0 | `test_out_of_range_thresholds_raise_value_error` | `-0.01`, `-0.5`, `-10.0`, `1.01`, `1.5`, `100.0`, `"-0.5"`, `"1.5"` | **PASS** (`ValueError` raised) |
| **8** | Invalid constructor values | `test_invalid_constructor_values_raise_value_error` | `"abc"`, `""`, `" "`, `"0.7.0"`, `float("nan")`, `float("inf")`, `float("-inf")`, `[0.70]`, `{"threshold": 0.70}` | **PASS** (`ValueError` raised) |
| **9** | Valid thresholds passed unchanged | `test_valid_threshold_passed_to_whisper` | `0.70`, `0.74`, `0.75` | **PASS** (`vad_parameters={"threshold": th}`) |
| **10** | Vocabulary hint & flags preserved | `test_valid_threshold_passed_to_whisper` | Assertions on `initial_prompt`, `vad_filter`, `condition_on_previous_text` | **PASS** (all kwargs intact) |

### 4.2 Test Runner Output
Command executed:
```powershell
.\venv\Scripts\python.exe -m unittest -v scratch/test_whisper_vocabulary_hint.py
```
Output:
```
test_disabled_hinting_passes_none_to_whisper (scratch.test_whisper_vocabulary_hint.TestWhisperTranscriptionInvocation.test_disabled_hinting_passes_none_to_whisper) ... ok
test_existing_vad_and_condition_arguments_remain_unchanged (scratch.test_whisper_vocabulary_hint.TestWhisperTranscriptionInvocation.test_existing_vad_and_condition_arguments_remain_unchanged) ... ok
test_transcription_exception_returns_empty_string (scratch.test_whisper_vocabulary_hint.TestWhisperTranscriptionInvocation.test_transcription_exception_returns_empty_string) ... ok
test_valid_threshold_passed_to_whisper (scratch.test_whisper_vocabulary_hint.TestWhisperTranscriptionInvocation.test_valid_threshold_passed_to_whisper) ... ok
test_whisper_transcription_receives_expected_initial_prompt (scratch.test_whisper_vocabulary_hint.TestWhisperTranscriptionInvocation.test_whisper_transcription_receives_expected_initial_prompt) ... ok
test_boundary_thresholds_0_and_1_raise_value_error (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_boundary_thresholds_0_and_1_raise_value_error) ... ok
test_constructor_overrides_environment (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_constructor_overrides_environment) ... ok
test_default_vad_threshold_is_0_70 (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_default_vad_threshold_is_0_70) ... ok
test_invalid_constructor_values_raise_value_error (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_invalid_constructor_values_raise_value_error) ... ok
test_invalid_non_numeric_environment_values_raise_value_error (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_invalid_non_numeric_environment_values_raise_value_error) ... ok
test_nan_and_infinity_environment_values_raise_value_error (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_nan_and_infinity_environment_values_raise_value_error) ... ok
test_out_of_range_thresholds_raise_value_error (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_out_of_range_thresholds_raise_value_error) ... ok
test_valid_constructor_overrides (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_valid_constructor_overrides) ... ok
test_valid_environment_overrides (scratch.test_whisper_vocabulary_hint.TestWhisperVADConfigurationSafety.test_valid_environment_overrides) ... ok
test_constructor_disable_values_resolve_to_none (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_constructor_disable_values_resolve_to_none) ... ok
test_custom_constructor_vad_threshold (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_custom_constructor_vad_threshold) ... ok
test_custom_constructor_value_precedence (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_custom_constructor_value_precedence) ... ok
test_custom_environment_prompt_is_honored (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_custom_environment_prompt_is_honored) ... ok
test_custom_environment_vad_threshold (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_custom_environment_vad_threshold) ... ok
test_default_configuration_selects_approved_prompt (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_default_configuration_selects_approved_prompt) ... ok
test_default_vad_threshold_is_0_70 (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_default_vad_threshold_is_0_70) ... ok
test_environment_disable_values_resolve_to_none (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_environment_disable_values_resolve_to_none) ... ok
test_explicit_programmatic_none_disables_hinting (scratch.test_whisper_vocabulary_hint.TestWhisperVocabularyHintConfiguration.test_explicit_programmatic_none_disables_hinting) ... ok

----------------------------------------------------------------------
Ran 23 tests in 0.005s

OK
```

### 4.3 Downstream Regression Suites
- `scratch/test_live_routing.py`: **23/23 tests passed** (0.051s).
- `scratch/test_search_relevance_gate.py`: **25/25 tests passed** (0.079s).

---

## 5. File Diff Summary

### Modified File: `agents/audio_agent.py`
```diff
@@ -8,6 +8,7 @@
 5. Wake-word detection (openwakeword)
 """
 
+import math
 import os
 import re
 import shutil
@@ -85,17 +85,20 @@
         # STT VAD Threshold Configuration (Candidate: 0.70)
         # Precedence:
         # 1. Explicit constructor argument vad_threshold (if supplied).
-        # 2. Environment variable ARIS_WHISPER_VAD_THRESHOLD (if set and valid float).
+        # 2. Environment variable ARIS_WHISPER_VAD_THRESHOLD (if set).
         # 3. DEFAULT_WHISPER_VAD_THRESHOLD (0.70).
+        # Fail-fast validation: Only finite numeric values strictly in (0.0, 1.0) are accepted.
+        # Malformed strings, NaN, infinity, and out-of-range values raise ValueError.
         if vad_threshold is not None:
-            self.vad_threshold = float(vad_threshold)
+            self.vad_threshold = self._validate_vad_threshold(
+                vad_threshold, source="constructor argument 'vad_threshold'"
+            )
         else:
             env_vad = os.getenv("ARIS_WHISPER_VAD_THRESHOLD")
             if env_vad is not None:
-                try:
-                    self.vad_threshold = float(env_vad.strip())
-                except ValueError:
-                    self.vad_threshold = DEFAULT_WHISPER_VAD_THRESHOLD
+                self.vad_threshold = self._validate_vad_threshold(
+                    env_vad.strip(), source="environment variable 'ARIS_WHISPER_VAD_THRESHOLD'"
+                )
             else:
                 self.vad_threshold = DEFAULT_WHISPER_VAD_THRESHOLD
 
@@ -102,6 +102,35 @@
         self.oww_model = None
 
+    @staticmethod
+    def _validate_vad_threshold(val: Any, source: str = "vad_threshold") -> float:
+        """Validate and return a VAD threshold value.
+
+        Must be a finite numeric value strictly greater than 0.0 and strictly less than 1.0.
+        Raises ValueError with an actionable message if invalid.
+        """
+        try:
+            parsed = float(val)
+        except (ValueError, TypeError) as e:
+            raise ValueError(
+                f"Invalid VAD threshold from {source}: {val!r}. "
+                f"Expected a finite numeric value strictly between 0.0 and 1.0."
+            ) from e
+
+        if math.isnan(parsed) or math.isinf(parsed):
+            raise ValueError(
+                f"Invalid VAD threshold from {source}: {val!r}. "
+                f"Threshold cannot be NaN or infinity; must be finite."
+            )
+
+        if not (0.0 < parsed < 1.0):
+            raise ValueError(
+                f"Invalid VAD threshold from {source}: {parsed}. "
+                f"Threshold must be strictly greater than 0.0 and strictly less than 1.0 (exclusive)."
+            )
+
+        return parsed
+
```

---

Stage 1.5I complete. Configuration safety changes and tests await operator review. No live ARIS verification performed.
