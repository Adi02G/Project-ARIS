"""ARIS Stage 1.5D — Automated Unit Test Suite for Faster-Whisper Vocabulary Hinting.

Validates:
1. Default configuration selects the approved domain hint.
2. Custom environment prompt is honored.
3. Explicit disable strings ('none', '0', empty, whitespace, mixed-case) resolve to None.
4. Programmatic initial_prompt=None explicitly disables hinting (precedence over env/default).
5. Custom constructor value takes precedence over environment variable.
6. Faster-Whisper transcribe() receives the resolved initial_prompt.
7. Faster-Whisper transcribe() preserves condition_on_previous_text=False and vad_filter=True.
8. Disabled hinting passes initial_prompt=None, preserving baseline transcription behavior.
"""

import os
import unittest
from unittest.mock import MagicMock, patch

from agents.audio_agent import (
    AudioAgent,
    DEFAULT_WHISPER_INITIAL_PROMPT,
    DEFAULT_WHISPER_VAD_THRESHOLD,
)


class TestWhisperVocabularyHintConfiguration(unittest.TestCase):
    """Test suite for initial_prompt configuration, environment overrides, and precedence."""

    def setUp(self):
        # Clean environment before each test
        self.orig_env = os.environ.get("ARIS_WHISPER_INITIAL_PROMPT")
        if "ARIS_WHISPER_INITIAL_PROMPT" in os.environ:
            del os.environ["ARIS_WHISPER_INITIAL_PROMPT"]

    def tearDown(self):
        # Restore environment
        if self.orig_env is not None:
            os.environ["ARIS_WHISPER_INITIAL_PROMPT"] = self.orig_env
        elif "ARIS_WHISPER_INITIAL_PROMPT" in os.environ:
            del os.environ["ARIS_WHISPER_INITIAL_PROMPT"]

    # 1. Default configuration selects the approved prompt
    def test_default_configuration_selects_approved_prompt(self):
        agent = AudioAgent()
        self.assertEqual(agent.initial_prompt, DEFAULT_WHISPER_INITIAL_PROMPT)
        self.assertIn("Karnataka", agent.initial_prompt)
        self.assertIn("Bengaluru", agent.initial_prompt)
        self.assertIn("Chief Minister", agent.initial_prompt)
        self.assertIn("North Dakota", agent.initial_prompt)
        self.assertIn("biology", agent.initial_prompt)
        self.assertIn("API", agent.initial_prompt)

    # 2. A custom environment prompt is honored
    def test_custom_environment_prompt_is_honored(self):
        custom = "Custom voice assistant hint in London. Topics: Parliament, science."
        os.environ["ARIS_WHISPER_INITIAL_PROMPT"] = custom
        agent = AudioAgent()
        self.assertEqual(agent.initial_prompt, custom)

    # 3. Explicit disable values ('none', '0', whitespace-padded/case-varied) resolve to None
    def test_environment_disable_values_resolve_to_none(self):
        disable_candidates = [
            "none",
            "None",
            "NONE",
            "  none  ",
            "0",
            "  0  ",
            "",
            "   ",
        ]
        for val in disable_candidates:
            with self.subTest(disable_val=val):
                os.environ["ARIS_WHISPER_INITIAL_PROMPT"] = val
                agent = AudioAgent()
                self.assertIsNone(agent.initial_prompt, f"Value '{val}' should map to None, got {agent.initial_prompt}")

    # 4. Explicit programmatic initial_prompt=None disables hinting
    def test_explicit_programmatic_none_disables_hinting(self):
        # Even when environment variable specifies a prompt, constructor None must win
        os.environ["ARIS_WHISPER_INITIAL_PROMPT"] = "Active Environment Hint"
        agent = AudioAgent(initial_prompt=None)
        self.assertIsNone(agent.initial_prompt)

    # 5. Custom constructor value is handled according to documented precedence
    def test_custom_constructor_value_precedence(self):
        # Constructor value overrides environment variable
        os.environ["ARIS_WHISPER_INITIAL_PROMPT"] = "Environment Hint"
        agent = AudioAgent(initial_prompt="Constructor Hint Override")
        self.assertEqual(agent.initial_prompt, "Constructor Hint Override")

    def test_constructor_disable_values_resolve_to_none(self):
        for val in ["none", "0", "   None  "]:
            with self.subTest(val=val):
                agent = AudioAgent(initial_prompt=val)
                self.assertIsNone(agent.initial_prompt)

    # VAD Threshold configuration tests
    def test_default_vad_threshold_is_0_70(self):
        agent = AudioAgent()
        self.assertEqual(agent.vad_threshold, DEFAULT_WHISPER_VAD_THRESHOLD)
        self.assertEqual(agent.vad_threshold, 0.70)

    def test_custom_constructor_vad_threshold(self):
        agent = AudioAgent(vad_threshold=0.85)
        self.assertEqual(agent.vad_threshold, 0.85)

    def test_custom_environment_vad_threshold(self):
        os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = "0.75"
        try:
            agent = AudioAgent()
            self.assertEqual(agent.vad_threshold, 0.75)
        finally:
            del os.environ["ARIS_WHISPER_VAD_THRESHOLD"]


class TestWhisperTranscriptionInvocation(unittest.TestCase):
    """Test suite verifying Faster-Whisper transcribe() arguments and runtime behavior."""

    def setUp(self):
        if "ARIS_WHISPER_INITIAL_PROMPT" in os.environ:
            del os.environ["ARIS_WHISPER_INITIAL_PROMPT"]

    # 6. The Whisper transcription call receives the expected initial_prompt
    @patch("os.path.exists", return_value=False)  # Ensure whisper.cpp binary is not used
    def test_whisper_transcription_receives_expected_initial_prompt(self, mock_exists):
        agent = AudioAgent()
        mock_model = MagicMock()
        mock_seg = MagicMock()
        mock_seg.text = " Who is the governor of North Dakota?"
        mock_model.transcribe.return_value = ([mock_seg], None)
        agent._whisper_model = mock_model

        result = agent.transcribe("dummy.wav")

        self.assertEqual(result, "Who is the governor of North Dakota?")
        mock_model.transcribe.assert_called_once()
        kwargs = mock_model.transcribe.call_args.kwargs
        self.assertEqual(kwargs.get("initial_prompt"), DEFAULT_WHISPER_INITIAL_PROMPT)

    # 7. Existing vad_filter=True and condition_on_previous_text=False arguments remain unchanged
    @patch("os.path.exists", return_value=False)
    def test_existing_vad_and_condition_arguments_remain_unchanged(self, mock_exists):
        agent = AudioAgent()
        mock_model = MagicMock()
        mock_model.transcribe.return_value = ([], None)
        agent._whisper_model = mock_model

        agent.transcribe("dummy.wav")

        mock_model.transcribe.assert_called_once()
        kwargs = mock_model.transcribe.call_args.kwargs
        self.assertFalse(kwargs.get("condition_on_previous_text"), "condition_on_previous_text must be False")
        self.assertTrue(kwargs.get("vad_filter"), "vad_filter must be True")
        self.assertEqual(kwargs.get("vad_parameters"), {"threshold": 0.70})

    # 8. Disabled hinting passes initial_prompt=None, preserving the baseline path
    @patch("os.path.exists", return_value=False)
    def test_disabled_hinting_passes_none_to_whisper(self, mock_exists):
        agent = AudioAgent(initial_prompt=None)
        mock_model = MagicMock()
        mock_seg = MagicMock()
        mock_seg.text = " Who is the governor of the Delta?"
        mock_model.transcribe.return_value = ([mock_seg], None)
        agent._whisper_model = mock_model

        result = agent.transcribe("dummy.wav")

        self.assertEqual(result, "Who is the governor of the Delta?")
        mock_model.transcribe.assert_called_once()
        kwargs = mock_model.transcribe.call_args.kwargs
        self.assertIsNone(kwargs.get("initial_prompt"), "initial_prompt must be None when disabled")
        self.assertFalse(kwargs.get("condition_on_previous_text"))
        self.assertTrue(kwargs.get("vad_filter"))

    # 9 & 10. Valid thresholds are passed to Faster-Whisper unchanged with vocabulary hint and flags preserved
    @patch("os.path.exists", return_value=False)
    def test_valid_threshold_passed_to_whisper(self, mock_exists):
        for th in [0.70, 0.74, 0.75]:
            with self.subTest(threshold=th):
                agent = AudioAgent(vad_threshold=th)
                mock_model = MagicMock()
                mock_model.transcribe.return_value = ([], None)
                agent._whisper_model = mock_model

                agent.transcribe("dummy.wav")

                mock_model.transcribe.assert_called_once()
                kwargs = mock_model.transcribe.call_args.kwargs
                self.assertEqual(kwargs.get("vad_parameters"), {"threshold": th})
                self.assertTrue(kwargs.get("vad_filter"))
                self.assertFalse(kwargs.get("condition_on_previous_text"))
                self.assertEqual(kwargs.get("initial_prompt"), DEFAULT_WHISPER_INITIAL_PROMPT)

    # Error handling preserves existing resilience
    @patch("os.path.exists", return_value=False)
    def test_transcription_exception_returns_empty_string(self, mock_exists):
        agent = AudioAgent()
        mock_model = MagicMock()
        mock_model.transcribe.side_effect = RuntimeError("Inference execution failure")
        agent._whisper_model = mock_model

        result = agent.transcribe("error.wav")
        self.assertEqual(result, "")


class TestWhisperVADConfigurationSafety(unittest.TestCase):
    """Test suite for VAD threshold configuration validation, safety checks, and edge cases."""

    def setUp(self):
        self.orig_env = os.environ.get("ARIS_WHISPER_VAD_THRESHOLD")
        if "ARIS_WHISPER_VAD_THRESHOLD" in os.environ:
            del os.environ["ARIS_WHISPER_VAD_THRESHOLD"]

    def tearDown(self):
        if self.orig_env is not None:
            os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = self.orig_env
        elif "ARIS_WHISPER_VAD_THRESHOLD" in os.environ:
            del os.environ["ARIS_WHISPER_VAD_THRESHOLD"]

    # 1. Default threshold is 0.70
    def test_default_vad_threshold_is_0_70(self):
        agent = AudioAgent()
        self.assertEqual(agent.vad_threshold, DEFAULT_WHISPER_VAD_THRESHOLD)
        self.assertEqual(agent.vad_threshold, 0.70)

    # 2. Valid constructor overrides
    def test_valid_constructor_overrides(self):
        valid_cases = [0.50, 0.70, 0.74, 0.75, 0.85, 0.01, 0.99, "0.65"]
        for val in valid_cases:
            with self.subTest(val=val):
                agent = AudioAgent(vad_threshold=val)
                self.assertAlmostEqual(agent.vad_threshold, float(val))

    # 3. Valid environment overrides
    def test_valid_environment_overrides(self):
        valid_env_cases = ["0.50", "0.70", "0.74", "0.75", "0.85", "  0.72  "]
        for env_val in valid_env_cases:
            with self.subTest(env_val=env_val):
                os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = env_val
                agent = AudioAgent()
                self.assertAlmostEqual(agent.vad_threshold, float(env_val.strip()))

    # Precedence: Constructor overrides environment
    def test_constructor_overrides_environment(self):
        os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = "0.75"
        agent = AudioAgent(vad_threshold=0.80)
        self.assertEqual(agent.vad_threshold, 0.80)

    # 4. Invalid non-numeric environment values
    def test_invalid_non_numeric_environment_values_raise_value_error(self):
        invalid_envs = ["abc", "none", "", "   ", "0.7.0", "$0.70", "true", "null"]
        for env_val in invalid_envs:
            with self.subTest(env_val=env_val):
                os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = env_val
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent()
                self.assertIn("Invalid VAD threshold from environment variable", str(ctx.exception))

    # 5. nan, inf, and -inf in environment
    def test_nan_and_infinity_environment_values_raise_value_error(self):
        nan_inf_cases = ["nan", "NaN", "NAN", "inf", "-inf", "+inf", "Infinity", "-Infinity"]
        for env_val in nan_inf_cases:
            with self.subTest(env_val=env_val):
                os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = env_val
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent()
                self.assertTrue(
                    "NaN or infinity" in str(ctx.exception) or "Invalid VAD threshold" in str(ctx.exception),
                    f"Unexpected error message: {ctx.exception}",
                )

    # 6. Thresholds at 0.0 and 1.0 (boundary conditions)
    def test_boundary_thresholds_0_and_1_raise_value_error(self):
        boundary_cases = [0.0, 1.0, "0.0", "1.0", "0", "1"]
        for val in boundary_cases:
            with self.subTest(boundary_val=val):
                # Via constructor
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent(vad_threshold=val)
                self.assertIn("strictly greater than 0.0 and strictly less than 1.0", str(ctx.exception))

                # Via environment
                os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = str(val)
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent()
                self.assertIn("strictly greater than 0.0 and strictly less than 1.0", str(ctx.exception))

    # 7. Thresholds below 0.0 and above 1.0
    def test_out_of_range_thresholds_raise_value_error(self):
        out_of_range_cases = [-0.01, -0.5, -10.0, 1.01, 1.5, 100.0, "-0.5", "1.5"]
        for val in out_of_range_cases:
            with self.subTest(out_of_range_val=val):
                # Via constructor
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent(vad_threshold=val)
                self.assertIn("strictly greater than 0.0 and strictly less than 1.0", str(ctx.exception))

                # Via environment
                os.environ["ARIS_WHISPER_VAD_THRESHOLD"] = str(val)
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent()
                self.assertIn("strictly greater than 0.0 and strictly less than 1.0", str(ctx.exception))

    # 8. Invalid constructor values, including non-numeric
    def test_invalid_constructor_values_raise_value_error(self):
        invalid_constructor_cases = [
            "abc",
            "",
            "   ",
            "0.7.0",
            float("nan"),
            float("inf"),
            float("-inf"),
            [0.70],
            {"threshold": 0.70},
        ]
        for val in invalid_constructor_cases:
            with self.subTest(invalid_val=val):
                with self.assertRaises(ValueError) as ctx:
                    AudioAgent(vad_threshold=val)
                self.assertIn("Invalid VAD threshold from constructor argument", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

