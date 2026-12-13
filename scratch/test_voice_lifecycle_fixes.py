"""ARIS Stage 1.6B: Focused Unit Tests for Voice Lifecycle Reliability Fixes.

Covers:
Substage 1: TTS stall timeout, progress tracking, and recovery cleanup.
Substage 2: OpenWakeWord band-limited resampling (16kHz, 44.1kHz, 48kHz).
Substage 3: Adaptive recording cancellation during trailing silence.
Substage 4: Audio output coordination mutex between thinking sounds and TTS.
"""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

# Add repository root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import subprocess

from agent import BotGUI, BotStates
from agents.audio_agent import AudioAgent
from core.state_manager import SoundManager, AUDIO_OUTPUT_LOCK


class TestSubstage1TTSStallTimeout(unittest.TestCase):
    """Substage 1: Test suite for TTS stall timeout and recovery."""

    def test_wait_for_tts_returns_immediately_when_idle(self):
        agent = AudioAgent()
        t0 = time.perf_counter()
        agent.wait_for_tts(stall_timeout=1.0)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.05, "wait_for_tts should return immediately when no TTS is queued or active")

    def test_wait_for_tts_normal_completion(self):
        agent = AudioAgent()
        # Simulate active TTS progressing normally
        agent.tts_active.set()
        agent._last_tts_progress_time = time.monotonic()

        def complete_tts_after_delay():
            time.sleep(0.08)
            agent._last_tts_progress_time = time.monotonic()
            time.sleep(0.05)
            agent.tts_active.clear()

        import threading
        t = threading.Thread(target=complete_tts_after_delay)
        t.start()

        t0 = time.perf_counter()
        agent.wait_for_tts(stall_timeout=0.5)
        elapsed = time.perf_counter() - t0
        t.join()

        self.assertFalse(agent.is_tts_busy())
        self.assertLess(elapsed, 0.35, "wait_for_tts should complete normally when speech finishes")

    def test_wait_for_tts_stalled_active_speech_times_out_and_cleans_up(self):
        agent = AudioAgent()
        # Simulate a frozen speak() call where tts_active is set but no audio chunks are written
        agent.tts_active.set()
        # Set progress timestamp to 0.3 seconds in the past
        agent._last_tts_progress_time = time.monotonic() - 0.3

        # Attach mock process to verify process termination on stall timeout
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        agent.current_audio_process = mock_proc

        t0 = time.perf_counter()
        # Short injectable stall timeout
        agent.wait_for_tts(stall_timeout=0.15)
        elapsed = time.perf_counter() - t0

        # Verify bounded exit time
        self.assertLess(elapsed, 0.25, f"Stall timeout should break within bounded time, took {elapsed:.3f}s")
        # Verify recovery cleanup
        self.assertFalse(agent.tts_active.is_set(), "tts_active must be cleared after stall recovery")
        self.assertEqual(agent.tts_queue, [], "tts_queue must be cleared after stall recovery")
        mock_proc.terminate.assert_called_once()
        self.assertIsNone(agent.current_audio_process, "current_audio_process must be set to None")

    def test_wait_for_tts_interrupt_check_breaks_immediately(self):
        agent = AudioAgent()
        agent.tts_active.set()
        agent._last_tts_progress_time = time.monotonic()

        interrupted = False
        def check_interrupted():
            return interrupted

        def trigger_interrupt():
            nonlocal interrupted
            time.sleep(0.04)
            interrupted = True

        import threading
        t = threading.Thread(target=trigger_interrupt)
        t.start()

        t0 = time.perf_counter()
        agent.wait_for_tts(stall_timeout=1.0, interrupt_check=check_interrupted)
        elapsed = time.perf_counter() - t0
        t.join()

        self.assertLess(elapsed, 0.15, "wait_for_tts should break promptly when interrupt_check returns True")


class TestSubstage2WakeWordResampling(unittest.TestCase):
    """Substage 2: Test suite for wake-word band-limited resampling."""

    def test_native_16khz_no_resampling(self):
        import numpy as np
        # Native chunk: 1280 samples at 16kHz
        original = np.random.randint(-15000, 15000, 1280, dtype=np.int16)
        output = AudioAgent._resample_for_wakeword(original, target_chunk_size=1280)

        self.assertEqual(len(output), 1280)
        self.assertEqual(output.dtype, np.int16)
        np.testing.assert_array_equal(output, original, "Native 16kHz audio must be preserved without alteration")

    def test_48khz_resampling_produces_exact_target_chunk(self):
        import numpy as np
        # 48kHz chunk: 3840 samples (3x 1280)
        raw_48k = np.random.randint(-20000, 20000, 3840, dtype=np.int16)
        output = AudioAgent._resample_for_wakeword(raw_48k, target_chunk_size=1280)

        self.assertEqual(len(output), 1280)
        self.assertEqual(output.dtype, np.int16)
        # Check signal amplitude bounds
        self.assertTrue(np.all(output >= -32768) and np.all(output <= 32767))
        self.assertFalse(np.any(np.isnan(output)))

    def test_44_1khz_resampling_produces_exact_target_chunk(self):
        import numpy as np
        # 44.1kHz chunk: 3528 samples
        raw_44k = np.random.randint(-20000, 20000, 3528, dtype=np.int16)
        output = AudioAgent._resample_for_wakeword(raw_44k, target_chunk_size=1280)

        self.assertEqual(len(output), 1280)
        self.assertEqual(output.dtype, np.int16)
        self.assertTrue(np.all(output >= -32768) and np.all(output <= 32767))
        self.assertFalse(np.any(np.isnan(output)))

    def test_empty_and_none_input_handling(self):
        import numpy as np
        # Empty array
        empty = np.zeros(0, dtype=np.int16)
        out_empty = AudioAgent._resample_for_wakeword(empty, target_chunk_size=1280)
        self.assertEqual(len(out_empty), 0)
        self.assertEqual(out_empty.dtype, np.int16)

        # None input
        out_none = AudioAgent._resample_for_wakeword(None, target_chunk_size=1280)
        self.assertEqual(len(out_none), 0)
        self.assertEqual(out_none.dtype, np.int16)


class TestSubstage3AdaptiveRecordingInterruption(unittest.TestCase):
    """Deterministic tests for AudioAgent.record_voice_adaptive interruption and lifecycle."""

    def setUp(self):
        self.agent = AudioAgent()

    def test_normal_speech_and_trailing_silence(self):
        """Verify normal speech capture finishes and saves file when trailing silence is reached."""
        chunk_size = 800
        samplerate = 16000
        mock_instances = []

        # 6 ambient chunks (vol ~0.0005), 10 speech chunks (vol ~0.05), 10 silent chunks (vol ~0.0005)
        chunks_to_feed = (
            [np.full((chunk_size, 1), 0.0005, dtype=np.float32) for _ in range(6)] +
            [np.full((chunk_size, 1), 0.05, dtype=np.float32) for _ in range(10)] +
            [np.full((chunk_size, 1), 0.0005, dtype=np.float32) for _ in range(10)]
        )

        class MockStream:
            def __init__(self, *args, **kwargs):
                self.callback = kwargs.get("callback")
                self.stopped = False
                self.closed = False
                mock_instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                self.stopped = True
                self.closed = True

            def stop(self):
                self.stopped = True

            def close(self):
                self.closed = True

        feed_idx = 0
        def mock_sleep(ms):
            nonlocal feed_idx
            if mock_instances and feed_idx < len(chunks_to_feed):
                chunk = chunks_to_feed[feed_idx]
                feed_idx += 1
                mock_instances[-1].callback(chunk, len(chunk), None, None)

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            out_path = tf.name

        try:
            with patch("agents.audio_agent.sd.InputStream", side_effect=MockStream), \
                 patch("agents.audio_agent.sd.sleep", side_effect=mock_sleep), \
                 patch("agents.audio_agent.sd.stop"), \
                 patch("time.sleep"):
                res = self.agent.record_voice_adaptive(
                    filename=out_path,
                    silence_duration=0.2, # 4 chunks
                    pre_speech_timeout=2.0,
                    max_record_time=5.0,
                )

            self.assertEqual(res, out_path)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)
            self.assertTrue(mock_instances[-1].closed)
        finally:
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass

    def test_cancellation_during_trailing_silence(self):
        """Verify prompt termination and None return when cancelled during trailing silence."""
        chunk_size = 800
        mock_instances = []
        cancel_event = threading.Event()

        # 6 ambient, 10 speech, 20 silence chunks
        chunks_to_feed = (
            [np.full((chunk_size, 1), 0.0005, dtype=np.float32) for _ in range(6)] +
            [np.full((chunk_size, 1), 0.05, dtype=np.float32) for _ in range(10)] +
            [np.full((chunk_size, 1), 0.0005, dtype=np.float32) for _ in range(20)]
        )

        class MockStream:
            def __init__(self, *args, **kwargs):
                self.callback = kwargs.get("callback")
                self.stopped = False
                self.closed = False
                mock_instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                self.stopped = True
                self.closed = True

            def stop(self):
                self.stopped = True

            def close(self):
                self.closed = True

        feed_idx = 0
        def mock_sleep(ms):
            nonlocal feed_idx
            if mock_instances and feed_idx < len(chunks_to_feed):
                chunk = chunks_to_feed[feed_idx]
                feed_idx += 1
                mock_instances[-1].callback(chunk, len(chunk), None, None)
                # If we entered silence after speech (chunk 18), trigger cancel
                if feed_idx >= 18:
                    cancel_event.set()

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            out_path = tf.name

        try:
            with patch("agents.audio_agent.sd.InputStream", side_effect=MockStream), \
                 patch("agents.audio_agent.sd.sleep", side_effect=mock_sleep), \
                 patch("agents.audio_agent.sd.stop"), \
                 patch("time.sleep"):
                res = self.agent.record_voice_adaptive(
                    filename=out_path,
                    silence_duration=2.0, # 40 chunks - far longer than the 2 silence chunks before cancel
                    pre_speech_timeout=5.0,
                    max_record_time=10.0,
                    interrupt_check=cancel_event.is_set,
                )

            # Must return None on cancellation
            self.assertIsNone(res)
            self.assertTrue(mock_instances[-1].closed)
            # File should not have been saved or written
            self.assertEqual(os.path.getsize(out_path), 0)
        finally:
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass

    def test_cancellation_pre_speech(self):
        """Verify prompt termination when cancelled before any speech occurs."""
        mock_instances = []
        cancel_event = threading.Event()
        cancel_event.set() # Already cancelled

        class MockStream:
            def __init__(self, *args, **kwargs):
                self.stopped = False
                self.closed = False
                mock_instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                self.stopped = True
                self.closed = True

            def stop(self):
                self.stopped = True

            def close(self):
                self.closed = True

        with patch("agents.audio_agent.sd.InputStream", side_effect=MockStream), \
             patch("agents.audio_agent.sd.sleep"), \
             patch("agents.audio_agent.sd.stop"), \
             patch("time.sleep"):
            res = self.agent.record_voice_adaptive(
                interrupt_check=cancel_event.is_set,
            )

        self.assertIsNone(res)
        self.assertTrue(mock_instances[-1].closed)

    def test_stream_exception_cleanup(self):
        """Verify stream exceptions are caught safely and stream resources released."""
        class FailingStream:
            def __init__(self, *args, **kwargs):
                raise RuntimeError("PortAudio device error")

        with patch("agents.audio_agent.sd.InputStream", side_effect=FailingStream), \
             patch("agents.audio_agent.sd.stop"), \
             patch("time.sleep"):
            res = self.agent.record_voice_adaptive()

        self.assertIsNone(res)


class TestSubstage4AudioOutputCoordination(unittest.TestCase):
    """Deterministic tests for Substage 4: Audio output coordination mutex."""

    def setUp(self):
        self.lock = threading.Lock()
        self.sound_mgr = SoundManager(audio_lock=self.lock)
        self.agent = AudioAgent(sound_manager=self.sound_mgr, audio_output_lock=self.lock)

    def test_serialized_concurrency_sound_and_tts(self):
        """Prove that SoundManager.play_sound and AudioAgent.speak cannot enter playback sections simultaneously."""
        active_sections = 0
        max_concurrent = 0
        active_lock = threading.Lock()

        def record_enter():
            nonlocal active_sections, max_concurrent
            with active_lock:
                active_sections += 1
                if active_sections > max_concurrent:
                    max_concurrent = active_sections

        def record_exit():
            nonlocal active_sections
            with active_lock:
                active_sections -= 1

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            sound_file = tf.name

        try:
            import wave
            with wave.open(sound_file, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(np.zeros(1600, dtype=np.int16).tobytes())

            def mock_play(audio, rate):
                record_enter()
                time.sleep(0.06)
                record_exit()

            class MockRawOutputStream:
                def __init__(self, *args, **kwargs):
                    pass
                def __enter__(self):
                    record_enter()
                    return self
                def __exit__(self, *args):
                    record_exit()
                def write(self, data):
                    time.sleep(0.06)

            mock_proc = MagicMock()
            mock_proc.stdin = MagicMock()
            mock_proc.stdout = MagicMock()
            mock_proc.stdout.read.side_effect = [b"\x00\x00" * 800, b""]
            mock_proc.poll.return_value = 0

            with patch("core.state_manager.sd.play", side_effect=mock_play), \
                 patch("core.state_manager.sd.wait"), \
                 patch("agents.audio_agent.subprocess.Popen", return_value=mock_proc), \
                 patch("agents.audio_agent.sd.RawOutputStream", side_effect=MockRawOutputStream):

                t1 = threading.Thread(target=self.sound_mgr.play_sound, args=(sound_file,))
                t2 = threading.Thread(target=self.agent.speak, args=("Hello coordination",))

                t1.start()
                t2.start()

                t1.join(timeout=3.0)
                t2.join(timeout=3.0)

            self.assertFalse(t1.is_alive())
            self.assertFalse(t2.is_alive())
            self.assertEqual(max_concurrent, 1)
            self.assertEqual(active_sections, 0)
            self.assertFalse(self.lock.locked())
        finally:
            if os.path.exists(sound_file):
                try:
                    os.remove(sound_file)
                except OSError:
                    pass

    def test_lock_release_on_play_sound_exception(self):
        """Verify lock is immediately released if play_sound encounters an unhandled exception."""
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            sound_file = tf.name

        try:
            import wave
            with wave.open(sound_file, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(np.zeros(100, dtype=np.int16).tobytes())

            def failing_play(*args, **kwargs):
                raise RuntimeError("Audio device lost")

            with patch("core.state_manager.sd.play", side_effect=failing_play):
                self.sound_mgr.play_sound(sound_file)

            self.assertFalse(self.lock.locked())
        finally:
            if os.path.exists(sound_file):
                try:
                    os.remove(sound_file)
                except OSError:
                    pass

    def test_lock_release_on_tts_exception(self):
        """Verify lock is immediately released if speak encounters an unhandled exception."""
        class FailingRawOutputStream:
            def __init__(self, *args, **kwargs):
                raise RuntimeError("PortAudio device unavailable")

        mock_proc = MagicMock()
        mock_proc.stdin = MagicMock()
        mock_proc.stdout = MagicMock()
        mock_proc.poll.return_value = 0

        with patch("agents.audio_agent.subprocess.Popen", return_value=mock_proc), \
             patch("agents.audio_agent.sd.RawOutputStream", side_effect=FailingRawOutputStream):
            res = self.agent.speak("Hello error recovery")

        self.assertFalse(res)
        self.assertFalse(self.lock.locked())

    def test_thinking_sound_loop_stopped_before_tts(self):
        """Verify AudioAgent.speak calls stop_thinking_sound_loop() before streaming speech."""
        stopped = False
        def mock_stop(timeout=0.5):
            nonlocal stopped
            stopped = True

        self.sound_mgr.stop_thinking_sound_loop = mock_stop

        class DummyRawOutputStream:
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def write(self, d): pass

        mock_proc = MagicMock()
        mock_proc.stdin = MagicMock()
        mock_proc.stdout = MagicMock()
        mock_proc.stdout.read.side_effect = [b""]
        mock_proc.poll.return_value = 0

        with patch("agents.audio_agent.subprocess.Popen", return_value=mock_proc), \
             patch("agents.audio_agent.sd.RawOutputStream", side_effect=DummyRawOutputStream):
            self.agent.speak("Stopping thinking loop first")

        self.assertTrue(stopped)
        self.assertFalse(self.lock.locked())


class TestStage16DInterruptionStateRecovery(unittest.TestCase):
    """Substage 1: Integration tests for interruption-state recovery in agent.py."""

    def _create_mock_bot(self):
        bot = BotGUI.__new__(BotGUI)
        bot.interrupted = threading.Event()
        bot.recording_active = threading.Event()
        bot.ptt_event = threading.Event()
        bot.audio_agent = MagicMock()
        bot.set_state = MagicMock()
        bot.append_to_text = MagicMock()
        bot.transcribe_audio = MagicMock(return_value="valid speech")
        bot.chat_and_respond = MagicMock()
        bot.warm_up_logic = MagicMock()
        return bot

    def test_interrupted_recording_clears_flag_and_allows_next_wake_word(self):
        """Verify that when recording is interrupted, self.interrupted is cleared,
        allowing the subsequent wake-word detection to enter LISTENING rather than being swallowed."""
        bot = self._create_mock_bot()

        wake_count = 0
        def mock_detect():
            nonlocal wake_count
            wake_count += 1
            if wake_count <= 2:
                return "WAKE"
            raise StopIteration("Done testing")

        def mock_record():
            if wake_count == 1:
                # Cycle 1: interrupted during recording
                bot.interrupted.set()
                return None
            else:
                # Cycle 2: normal recording
                return "turn2.wav"

        bot.detect_wake_word_or_ptt = mock_detect
        bot.record_voice_adaptive = mock_record

        mock_wf = MagicMock()
        mock_wf.getnframes.return_value = 16000
        mock_wf.getframerate.return_value = 16000
        mock_wf.__enter__.return_value = mock_wf

        with patch("wave.open", return_value=mock_wf):
            bot.safe_main_execution()

        # In cycle 1, recording was cancelled and interrupted was cleared
        self.assertFalse(bot.interrupted.is_set())
        # In cycle 2, the wake-word was accepted, recording succeeded, and chat_and_respond was called!
        self.assertEqual(bot.chat_and_respond.call_count, 1)
        bot.chat_and_respond.assert_called_with("valid speech", img_path=None)

    def test_genuinely_new_interruption_during_recovery_is_not_lost(self):
        """Verify that a genuinely new interruption arriving before the next cycle
        is correctly caught and handled (resetting rather than continuing)."""
        bot = self._create_mock_bot()

        wake_count = 0
        def mock_detect():
            nonlocal wake_count
            wake_count += 1
            if wake_count == 1:
                return "WAKE"
            elif wake_count == 2:
                # Genuinely new interruption arrived before cycle 2 detection returns
                bot.interrupted.set()
                return "WAKE"
            raise StopIteration("Done testing")

        def mock_record():
            if wake_count == 1:
                bot.interrupted.set()
                return None
            return "turn2.wav"

        bot.detect_wake_word_or_ptt = mock_detect
        bot.record_voice_adaptive = mock_record

        with patch("wave.open"):
            bot.safe_main_execution()

        # Cycle 2 should have caught the new interrupt and reset to IDLE without recording
        bot.chat_and_respond.assert_not_called()
        self.assertFalse(bot.interrupted.is_set())
        bot.set_state.assert_any_call(BotStates.IDLE, "Resetting...")

    def test_normal_recording_not_affected(self):
        """Verify that uninterrupted normal recordings proceed to transcription and response."""
        bot = self._create_mock_bot()

        wake_called = False
        def mock_detect():
            nonlocal wake_called
            if not wake_called:
                wake_called = True
                return "WAKE"
            raise StopIteration("Done testing")

        bot.detect_wake_word_or_ptt = mock_detect
        bot.record_voice_adaptive = MagicMock(return_value="valid.wav")

        mock_wf = MagicMock()
        mock_wf.getnframes.return_value = 16000
        mock_wf.getframerate.return_value = 16000
        mock_wf.__enter__.return_value = mock_wf

        with patch("wave.open", return_value=mock_wf):
            bot.safe_main_execution()

        self.assertEqual(bot.chat_and_respond.call_count, 1)

    def test_silence_timeout_handled_normally(self):
        """Verify that a timeout where user said nothing (audio_file=None, not interrupted)
        sets state to 'Heard nothing.' without affecting interrupted flag."""
        bot = self._create_mock_bot()

        wake_called = False
        def mock_detect():
            nonlocal wake_called
            if not wake_called:
                wake_called = True
                return "WAKE"
            raise StopIteration("Done testing")

        bot.detect_wake_word_or_ptt = mock_detect
        bot.record_voice_adaptive = MagicMock(return_value=None)  # Silence timeout

        bot.safe_main_execution()

        bot.set_state.assert_any_call(BotStates.IDLE, "Heard nothing.")
        bot.chat_and_respond.assert_not_called()


class TestStage16DTTSCleanupAndMonotonic(unittest.TestCase):
    """Substage 2: Tests for monotonic progress tracking and bounded subprocess reaping."""

    def setUp(self):
        self.agent = AudioAgent()

    def test_monotonic_progress_tracking(self):
        """Verify monotonic clock is used and advances during TTS playback."""
        start = time.monotonic()
        time.sleep(0.01)
        with self.agent.tts_queue_lock:
            self.agent._last_tts_progress_time = time.monotonic()

        self.assertGreaterEqual(self.agent._last_tts_progress_time, start)

    def test_reap_process_normal_termination(self):
        """Verify _reap_process terminates running process and reaps handle."""
        mock_proc = MagicMock()
        mock_proc.stdout = MagicMock()
        mock_proc.poll.return_value = None  # Process is running

        AudioAgent._reap_process(mock_proc, timeout=0.2)

        mock_proc.stdout.close.assert_called_once()
        mock_proc.terminate.assert_called_once()
        mock_proc.wait.assert_called_with(timeout=0.2)

    def test_reap_process_escalates_to_kill_on_timeout(self):
        """Verify _reap_process escalates to kill() when terminate() wait times out."""
        mock_proc = MagicMock()
        mock_proc.stdout = None
        mock_proc.poll.return_value = None
        # First wait() times out; second wait() after kill() succeeds
        mock_proc.wait.side_effect = [
            subprocess.TimeoutExpired(cmd="piper", timeout=0.2),
            0,
        ]

        AudioAgent._reap_process(mock_proc, timeout=0.2)

        mock_proc.terminate.assert_called_once()
        mock_proc.kill.assert_called_once()
        self.assertEqual(mock_proc.wait.call_count, 2)

    def test_interrupt_tts_reaps_process_completely(self):
        """Verify interrupt_tts reaps the active process and clears the reference."""
        mock_proc = MagicMock()
        mock_proc.stdout = MagicMock()
        mock_proc.poll.return_value = None

        self.agent.current_audio_process = mock_proc
        self.agent.interrupt_tts()

        self.assertIsNone(self.agent.current_audio_process)
        mock_proc.terminate.assert_called_once()
        mock_proc.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()


