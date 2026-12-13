"""ARIS 2.0 — Phase 1: Headless TTS Verification Suite.

Tests standalone speech synthesis (Piper TTS) returning standard WAV bytes
without opening laptop audio hardware, PortAudio, or sounddevice streams.
"""

import io
import os
import shutil
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch
import wave

# Ensure repo root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agents.audio_agent import AudioAgent, synthesize_wav
from core.state_manager import SilentSoundManager, SoundManager


class TestHeadlessTTSReal(unittest.TestCase):
    """Real Piper synthesis tests verifying end-to-end WAV byte generation."""

    def setUp(self):
        self.voice_model = "piper/en_GB-semaine-medium.onnx"
        self.piper_bin = AudioAgent._find_piper_binary()
        if not os.path.exists(self.voice_model):
            self.skipTest(f"Voice model not found at {self.voice_model}")
        if not os.path.exists(self.piper_bin) and not shutil.which(self.piper_bin):
            self.skipTest(f"Piper binary not found at {self.piper_bin}")

    def test_real_piper_synthesis_returns_valid_wav_bytes(self):
        """Verify real Piper synthesis produces valid, parseable RIFF WAV bytes."""
        text = "Hello, this is ARIS headless speech synthesis."
        wav_bytes = synthesize_wav(text, voice_model=self.voice_model)

        self.assertIsInstance(wav_bytes, bytes)
        self.assertGreater(len(wav_bytes), 1000, "WAV bytes must be non-empty")
        self.assertTrue(wav_bytes.startswith(b"RIFF"), "WAV bytes must start with RIFF header")
        self.assertEqual(wav_bytes[8:12], b"WAVE", "Header must declare WAVE format")

        # Parse with standard library wave module
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()

            self.assertEqual(nchannels, 1, "Must be mono audio (1 channel)")
            self.assertEqual(sampwidth, 2, "Must be 16-bit PCM (2 bytes per sample)")
            self.assertEqual(framerate, 22050, "Sample rate must match native voice model (22050 Hz)")
            self.assertGreater(nframes, 5000, "Frame count must represent meaningful audio duration")

            duration_s = nframes / framerate
            print(f"\n  [REAL TTS] Synthesized '{text[:30]}...' -> {len(wav_bytes)} bytes ({duration_s:.2f}s, {framerate} Hz)")
            self.assertGreater(duration_s, 0.5)

    def test_real_piper_synthesis_writes_output_file(self):
        """Verify output_path argument writes valid WAV bytes to disk and returns them."""
        output_file = os.path.join("scratch", "test_headless_export.wav")
        if os.path.exists(output_file):
            os.remove(output_file)

        try:
            text = "Testing file export capability."
            wav_bytes = synthesize_wav(text, voice_model=self.voice_model, output_path=output_file)

            self.assertTrue(os.path.exists(output_file), "Output file must be written to disk")
            self.assertGreater(os.path.getsize(output_file), 1000)

            with open(output_file, "rb") as f:
                disk_bytes = f.read()
            self.assertEqual(wav_bytes, disk_bytes, "Returned bytes must match bytes written to file")

            with wave.open(output_file, "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 22050)
        finally:
            if os.path.exists(output_file):
                os.remove(output_file)

    def test_audio_agent_instance_method_delegation(self):
        """Verify AudioAgent.synthesize_wav() instance method functions identically."""
        agent = AudioAgent(voice_model=self.voice_model)
        wav_bytes = agent.synthesize_wav("Testing instance method delegation.")

        self.assertIsInstance(wav_bytes, bytes)
        self.assertGreater(len(wav_bytes), 1000)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 22050)


class TestHeadlessTTSMockAndEdgeCases(unittest.TestCase):
    """Mock-based unit tests for error handling, edge cases, and hardware isolation."""

    def test_empty_and_whitespace_input_returns_empty_bytes(self):
        """Empty, whitespace, None, and non-speakable inputs must return b"" without launching subprocess."""
        with patch("subprocess.Popen") as mock_popen:
            self.assertEqual(synthesize_wav(""), b"")
            self.assertEqual(synthesize_wav("   "), b"")
            self.assertEqual(synthesize_wav("\t\n"), b"")
            self.assertEqual(synthesize_wav(None), b"")
            self.assertEqual(synthesize_wav("@#$%^&*()"), b"")
            mock_popen.assert_not_called()

    def test_zero_hardware_access(self):
        """Verify that synthesize_wav never accesses sounddevice or PortAudio hardware."""
        import sounddevice as sd

        with patch.object(sd, "play") as mock_play, \
             patch.object(sd, "RawOutputStream") as mock_raw_out, \
             patch.object(sd, "OutputStream") as mock_out, \
             patch.object(sd, "InputStream") as mock_in:

            wav_bytes = synthesize_wav("Zero hardware access verification.")
            self.assertGreater(len(wav_bytes), 0)

            mock_play.assert_not_called()
            mock_raw_out.assert_not_called()
            mock_out.assert_not_called()
            mock_in.assert_not_called()

    def test_missing_voice_model_returns_empty_bytes(self):
        """Non-existent voice model file must log error and return b"" gracefully."""
        res = synthesize_wav("Test text", voice_model="nonexistent/fake_model.onnx")
        self.assertEqual(res, b"")

    def test_missing_piper_binary_returns_empty_bytes(self):
        """Non-existent piper binary must log error and return b"" gracefully."""
        with patch.object(AudioAgent, "_find_piper_binary", return_value="fake_piper_bin_that_does_not_exist"):
            res = synthesize_wav("Test text")
            self.assertEqual(res, b"")

    def test_subprocess_failure_exit_code(self):
        """Subprocess returning non-zero exit code must be cleaned up and return b""."""
        mock_proc = MagicMock()
        mock_proc.communicate.return_value = (b"", b"Error: model corrupt")
        mock_proc.returncode = 1
        mock_proc.poll.return_value = 1

        with patch("subprocess.Popen", return_value=mock_proc):
            res = synthesize_wav("Test text")
            self.assertEqual(res, b"")

    def test_subprocess_timeout_expired_reaped_cleanly(self):
        """Timeout during Piper synthesis must reap process and return b""."""
        mock_proc = MagicMock()
        mock_proc.communicate.side_effect = subprocess.TimeoutExpired(cmd=["piper"], timeout=1.0)
        mock_proc.poll.return_value = None

        with patch("subprocess.Popen", return_value=mock_proc), \
             patch.object(AudioAgent, "_reap_process") as mock_reap:

            res = synthesize_wav("Test text", timeout=1.0)
            self.assertEqual(res, b"")
            mock_reap.assert_called()

    def test_sample_rate_detection_from_json(self):
        """Verify get_voice_model_sample_rate reads JSON config if present."""
        rate = AudioAgent.get_voice_model_sample_rate("piper/en_GB-semaine-medium.onnx")
        self.assertEqual(rate, 22050)

        # Missing JSON returns default
        fallback_rate = AudioAgent.get_voice_model_sample_rate("nonexistent/model.onnx", default_rate=16000)
        self.assertEqual(fallback_rate, 16000)


class TestSilentSoundManager(unittest.TestCase):
    """Verify SilentSoundManager provides a 100% silent, non-blocking interface."""

    def test_silent_sound_manager_inheritance_and_methods(self):
        """SilentSoundManager must implement SoundManager API without hardware calls."""
        mgr = SilentSoundManager()
        self.assertIsInstance(mgr, SoundManager)

        import sounddevice as sd
        with patch.object(sd, "play") as mock_play:
            mgr.play_sound("sounds/greeting_sounds/greeting_1.wav")
            mgr.play_greeting()
            mgr.play_ack()
            mgr.play_error()
            mock_play.assert_not_called()

    def test_silent_sound_manager_thinking_loop_noop(self):
        """Thinking sound loop in SilentSoundManager must not spawn active worker threads."""
        mgr = SilentSoundManager()
        mgr.start_thinking_sound_loop()
        self.assertIsNone(mgr._thinking_thread)
        self.assertFalse(mgr.thinking_sound_active.is_set())
        mgr.stop_thinking_sound_loop()


class TestDesktopTTSUnchanged(unittest.TestCase):
    """Verify existing desktop application TTS methods and signatures remain unmodified."""

    def test_desktop_speak_signature_and_attributes(self):
        """AudioAgent.speak must preserve original signature and attributes."""
        agent = AudioAgent()
        self.assertTrue(hasattr(agent, "speak"))
        self.assertTrue(hasattr(agent, "enqueue_tts"))
        self.assertTrue(hasattr(agent, "start_tts_worker"))
        self.assertTrue(hasattr(agent, "stop_tts_worker"))
        self.assertTrue(hasattr(agent, "interrupt_tts"))
        self.assertTrue(hasattr(agent, "wait_for_tts"))
        self.assertTrue(hasattr(agent, "is_tts_busy"))
        self.assertTrue(hasattr(agent, "synthesize_wav"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
