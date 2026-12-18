"""ARIS Phase 3 — Step 3E: Faster-Whisper STT Performance & Lifecycle Test Suite.

Covers:
- Step 2: Validated cpu_threads default, CPU count edge cases, overrides [1..8], fallback (4 -> 2 -> 1),
          non-thread error propagation, CPU/int8 and MKL env preservation
- Step 3: Validated beam_size (default 5, override 1/5, invalid rejection), VAD/prompt/option preservation
- Step 4: Thread-safe lazy init (single model under concurrency), concurrent transcribe serialization,
          unload waiting for active inference, reinit after unload, init failure recovery, CLI cache,
          direct AudioAgent callers
- Step 5: Dedicated single-worker ThreadPoolExecutor, bounded pending queue, queue-full STTQueueFullError,
          cancellation keeping worker/queue occupancy while native call runs, queued cancellation skipping work,
          exception propagation & recovery, shutdown draining active and cancelling queued work
- Step 6: ARIS_PRELOAD_STT default True, explicit False, invalid handling, preload failure lazy recovery,
          shutdown unloading Whisper while preserving Piper cleanup
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.audio_agent import (
    AudioAgent,
    DEFAULT_WHISPER_INITIAL_PROMPT,
    DEFAULT_WHISPER_VAD_THRESHOLD,
    _build_whisper_thread_candidates,
    default_whisper_cpu_threads,
    resolve_whisper_beam_size,
    resolve_whisper_cpu_threads,
)
from backend.audio_service import AudioService, STTQueueFullError
from backend.server import _resolve_preload_stt, create_app


def _make_fake_segment(text: str):
    return types.SimpleNamespace(text=text)


def _make_fake_whisper_module(factory):
    mod = types.ModuleType("faster_whisper")
    mod.WhisperModel = factory
    return mod


def _make_agent(**kwargs) -> AudioAgent:
    with patch.object(AudioAgent, "resolve_input_device", return_value=None):
        return AudioAgent(**kwargs)


class TestStep2WhisperCpuThreads(unittest.TestCase):
    """Step 2 tests for validated cpu_threads config, fallback, and MKL/int8 preservation."""

    def test_default_cpu_threads_and_edge_cases(self):
        self.assertEqual(default_whisper_cpu_threads(16), 4)
        self.assertEqual(default_whisper_cpu_threads(8), 4)
        self.assertEqual(default_whisper_cpu_threads(4), 4)
        self.assertEqual(default_whisper_cpu_threads(2), 2)
        self.assertEqual(default_whisper_cpu_threads(1), 1)
        self.assertEqual(default_whisper_cpu_threads(0), 2)
        self.assertEqual(default_whisper_cpu_threads(None), default_whisper_cpu_threads())

    def test_env_override_validation_and_bounds(self):
        for valid in ("1", "2", "4", "6", "8"):
            with patch.dict(os.environ, {"ARIS_WHISPER_CPU_THREADS": valid}, clear=False):
                self.assertEqual(resolve_whisper_cpu_threads(cpu_count=16), int(valid))

        for bad in ("0", "-1", "9", "32", "abc", "2.5"):
            with patch.dict(os.environ, {"ARIS_WHISPER_CPU_THREADS": bad}, clear=False):
                self.assertEqual(resolve_whisper_cpu_threads(cpu_count=16), 4, f"Bad value {bad!r} should default to 4")

        self.assertEqual(resolve_whisper_cpu_threads(explicit=True, cpu_count=16), 4)
        self.assertEqual(resolve_whisper_cpu_threads(explicit=3.5, cpu_count=16), 4)
        self.assertEqual(_build_whisper_thread_candidates(4), (4, 2, 1))
        self.assertEqual(_build_whisper_thread_candidates(6), (6, 2, 1))
        self.assertEqual(_build_whisper_thread_candidates(2), (2, 1))
        self.assertEqual(_build_whisper_thread_candidates(1), (1,))

    def test_thread_fallback_preserves_cpu_int8_and_mkl_env(self):
        attempts = []

        def fake_ctor(model_name, **kwargs):
            attempts.append((model_name, dict(kwargs)))
            if kwargs["cpu_threads"] > 2:
                raise RuntimeError("Invalid cpu_threads configuration")
            m = MagicMock()
            m.transcribe.return_value = ([_make_fake_segment("ok")], None)
            return m

        agent = _make_agent(whisper_cpu_threads=4)
        agent._whisper_cli_available = False
        env_clean = {k: v for k, v in os.environ.items() if k not in ("MKL_DISABLE_FAST_MM", "MKL_NUM_THREADS")}
        with patch.dict(os.environ, env_clean, clear=True), patch.dict(
            sys.modules, {"faster_whisper": _make_fake_whisper_module(fake_ctor)}
        ):
            self.assertEqual(agent.transcribe("dummy.wav"), "ok")
            self.assertEqual(os.environ.get("MKL_DISABLE_FAST_MM"), "1")
            self.assertIsNone(os.environ.get("MKL_NUM_THREADS"))

        self.assertEqual([a[1]["cpu_threads"] for a in attempts], [4, 2])
        for model_name, kw in attempts:
            self.assertEqual(model_name, "tiny.en")
            self.assertEqual(kw["device"], "cpu")
            self.assertEqual(kw["compute_type"], "int8")
            self.assertTrue(kw["local_files_only"])

    def test_non_thread_init_error_is_not_swallowed_as_thread_fallback(self):
        attempts = []

        def fake_ctor(model_name, **kwargs):
            attempts.append(kwargs["cpu_threads"])
            raise RuntimeError("corrupt model weights")

        agent = _make_agent(whisper_cpu_threads=4)
        agent._whisper_cli_available = False
        with patch.dict(sys.modules, {"faster_whisper": _make_fake_whisper_module(fake_ctor)}):
            with self.assertRaisesRegex(RuntimeError, "corrupt model weights"):
                agent.preload_whisper()
        self.assertEqual(attempts, [4])
        self.assertIsNone(agent._whisper_model)


class TestStep3WhisperBeamSize(unittest.TestCase):
    """Step 3 tests for validated beam_size and preserved STT options."""

    def test_beam_size_resolution_and_validation(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARIS_WHISPER_BEAM_SIZE", None)
            self.assertEqual(resolve_whisper_beam_size(), 5)
        with patch.dict(os.environ, {"ARIS_WHISPER_BEAM_SIZE": "1"}, clear=False):
            self.assertEqual(resolve_whisper_beam_size(), 1)
        with patch.dict(os.environ, {"ARIS_WHISPER_BEAM_SIZE": "5"}, clear=False):
            self.assertEqual(resolve_whisper_beam_size(), 5)
        for bad in ("0", "2", "3", "10", "-1", "fast", "1.0"):
            with patch.dict(os.environ, {"ARIS_WHISPER_BEAM_SIZE": bad}, clear=False):
                self.assertEqual(resolve_whisper_beam_size(), 5, f"Expected fallback 5 for {bad!r}")
        self.assertEqual(resolve_whisper_beam_size(explicit=True), 5)

    def test_transcribe_passes_explicit_beam_and_preserves_vad_and_prompt(self):
        fake_model = MagicMock()
        fake_model.transcribe.return_value = ([_make_fake_segment("hello world")], None)

        for beam in (5, 1):
            agent = _make_agent(whisper_beam_size=beam)
            agent._whisper_cli_available = False
            agent._whisper_model = fake_model
            res = agent.transcribe("sample.wav")
            self.assertEqual(res, "hello world")
            kw = fake_model.transcribe.call_args.kwargs
            self.assertEqual(kw["beam_size"], beam)
            self.assertFalse(kw["condition_on_previous_text"])
            self.assertTrue(kw["vad_filter"])
            self.assertEqual(kw["vad_parameters"], {"threshold": DEFAULT_WHISPER_VAD_THRESHOLD})
            self.assertEqual(kw["initial_prompt"], DEFAULT_WHISPER_INITIAL_PROMPT)


class TestStep4WhisperLifecycleAndThreadSafety(unittest.TestCase):
    """Step 4 tests for thread-safe init, serialization, unload, reinit, recovery, and CLI cache."""

    def test_concurrent_first_init_loads_exactly_one_model(self):
        created = 0
        count_lock = threading.Lock()
        barrier = threading.Barrier(4)

        def fake_ctor(*args, **kwargs):
            nonlocal created
            time.sleep(0.06)
            with count_lock:
                created += 1
            m = MagicMock()
            m.transcribe.return_value = ([_make_fake_segment("single")], None)
            return m

        agent = _make_agent(whisper_cpu_threads=4)
        agent._whisper_cli_available = False

        results = []
        with patch.dict(sys.modules, {"faster_whisper": _make_fake_whisper_module(fake_ctor)}):
            def worker():
                barrier.wait()
                results.append(agent.transcribe("a.wav"))

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=3.0)

        self.assertEqual(created, 1)
        self.assertEqual(results, ["single", "single", "single", "single"])

    def test_concurrent_transcribe_is_serialized_on_direct_caller(self):
        lock = threading.Lock()
        active = 0
        max_active = 0

        def fake_transcribe(*args, **kwargs):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            with lock:
                active -= 1
            return ([_make_fake_segment("ok")], None)

        fake_model = MagicMock()
        fake_model.transcribe.side_effect = fake_transcribe
        agent = _make_agent()
        agent._whisper_cli_available = False
        agent._whisper_model = fake_model

        threads = [threading.Thread(target=agent.transcribe, args=("a.wav",)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=3.0)
        self.assertEqual(max_active, 1)

    def test_unload_waits_for_active_inference_and_allows_reinit(self):
        entered = threading.Event()
        release = threading.Event()
        load_count = 0

        def fake_ctor(*args, **kwargs):
            nonlocal load_count
            load_count += 1
            m = MagicMock()

            def _tr(*a, **kw):
                entered.set()
                release.wait(timeout=2.0)
                return ([_make_fake_segment("done")], None)

            m.transcribe.side_effect = _tr
            return m

        agent = _make_agent()
        agent._whisper_cli_available = False
        with patch.dict(sys.modules, {"faster_whisper": _make_fake_whisper_module(fake_ctor)}):
            t = threading.Thread(target=agent.transcribe, args=("slow.wav",))
            t.start()
            self.assertTrue(entered.wait(timeout=2.0))

            # Active inference must prevent unload on short timeout.
            self.assertFalse(agent.unload_whisper(timeout=0.05))
            self.assertIsNotNone(agent._whisper_model)

            release.set()
            t.join(timeout=2.0)

            self.assertTrue(agent.unload_whisper(timeout=1.0, closing=False))
            self.assertIsNone(agent._whisper_model)

            # Reinitialize after non-closing unload works cleanly.
            release.set()
            self.assertEqual(agent.transcribe("again.wav"), "done")
            self.assertEqual(load_count, 2)

            # Closing unload prevents new inferences safely.
            self.assertTrue(agent.unload_whisper(timeout=1.0, closing=True))
            self.assertEqual(agent.transcribe("after_close.wav"), "")

    def test_init_failure_does_not_corrupt_state_and_allows_recovery(self):
        calls = 0

        def fake_ctor(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("transient init failure")
            m = MagicMock()
            m.transcribe.return_value = ([_make_fake_segment("recovered")], None)
            return m

        agent = _make_agent()
        agent._whisper_cli_available = False
        with patch.dict(sys.modules, {"faster_whisper": _make_fake_whisper_module(fake_ctor)}):
            self.assertEqual(agent.transcribe("a.wav"), "")
            self.assertIsNone(agent._whisper_model)
            self.assertEqual(agent.transcribe("a.wav"), "recovered")
            self.assertIsNotNone(agent._whisper_model)

    def test_cli_availability_is_cached(self):
        agent = _make_agent()
        fake_model = MagicMock()
        fake_model.transcribe.return_value = ([_make_fake_segment("ok")], None)
        agent._whisper_model = fake_model

        with patch("agents.audio_agent.os.path.exists", return_value=False) as mock_exists:
            agent.transcribe("1.wav")
            agent.transcribe("2.wav")
            agent.transcribe("3.wav")
        self.assertEqual(mock_exists.call_count, 1)


class TestStep5BoundedSTTWorker(unittest.IsolatedAsyncioTestCase):
    """Step 5 tests for dedicated single worker, bounded queue, cancellation, and shutdown."""

    async def test_single_worker_queue_bound_and_queue_full_error(self):
        entered = threading.Event()
        release = threading.Event()

        def fake_transcribe(path):
            if path == "job0":
                entered.set()
                release.wait(timeout=2.0)
            return f"tx:{path}"

        agent = MagicMock()
        agent.transcribe.side_effect = fake_transcribe
        svc = AudioService(audio_agent=agent, max_queued_stt=2)

        t0 = asyncio.create_task(svc.transcribe_file("job0"))
        await asyncio.to_thread(entered.wait, 2.0)
        t1 = asyncio.create_task(svc.transcribe_file("job1"))
        await asyncio.sleep(0.05)

        # Queue capacity (2) is now full: 1 active + 1 queued.
        self.assertEqual(svc.stt_pending_count, 2)
        with self.assertRaises(STTQueueFullError):
            await svc.transcribe_file("overflow")

        release.set()
        self.assertEqual(await t0, "tx:job0")
        self.assertEqual(await t1, "tx:job1")
        self.assertEqual(svc.stt_pending_count, 0)
        self.assertEqual(svc.stt_inflight_count, 0)
        svc.shutdown()

    async def test_caller_cancellation_preserves_worker_occupancy_and_skips_queued(self):
        entered = threading.Event()
        release = threading.Event()
        executed = []

        def fake_transcribe(path):
            executed.append(path)
            if path == "active":
                entered.set()
                release.wait(timeout=2.0)
            return f"ok:{path}"

        agent = MagicMock()
        agent.transcribe.side_effect = fake_transcribe
        svc = AudioService(audio_agent=agent, max_queued_stt=2)

        t_active = asyncio.create_task(svc.transcribe_file("active"))
        await asyncio.to_thread(entered.wait, 2.0)
        t_queued = asyncio.create_task(svc.transcribe_file("queued"))
        await asyncio.sleep(0.05)

        # Cancel active caller; native worker is still running so slot MUST stay occupied!
        t_active.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t_active
        self.assertEqual(svc.stt_inflight_count, 1)
        self.assertEqual(svc.stt_pending_count, 2)
        with self.assertRaises(STTQueueFullError):
            await svc.transcribe_file("should_be_rejected")

        # Cancel queued caller before it starts; it must be skipped on the worker.
        t_queued.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t_queued

        release.set()
        await asyncio.sleep(0.15)
        self.assertEqual(svc.stt_pending_count, 0)
        self.assertEqual(svc.stt_inflight_count, 0)
        self.assertEqual(executed, ["active"])

        # Recovers cleanly afterward.
        self.assertEqual(await svc.transcribe_file("after"), "ok:after")
        svc.shutdown()

    async def test_exception_propagation_and_recovery(self):
        agent = MagicMock()
        agent.transcribe.side_effect = [RuntimeError("boom"), "healthy"]
        svc = AudioService(audio_agent=agent, max_queued_stt=2)

        with self.assertRaisesRegex(RuntimeError, "boom"):
            await svc.transcribe_file("bad")
        self.assertEqual(svc.stt_pending_count, 0)
        self.assertEqual(await svc.transcribe_file("good"), "healthy")
        svc.shutdown()

    async def test_shutdown_drains_active_cancels_queued_and_unloads_whisper(self):
        entered = threading.Event()
        release = threading.Event()
        order = []

        def fake_transcribe(path):
            order.append(f"start:{path}")
            if path == "active":
                entered.set()
                release.wait(timeout=2.0)
            order.append(f"end:{path}")
            return "ok"

        agent = MagicMock()
        agent.transcribe.side_effect = fake_transcribe
        agent.unload_whisper.side_effect = lambda **kw: order.append("unload_whisper") or True
        svc = AudioService(audio_agent=agent, max_queued_stt=3)

        t_active = asyncio.create_task(svc.transcribe_file("active"))
        await asyncio.to_thread(entered.wait, 2.0)
        t_queued = asyncio.create_task(svc.transcribe_file("queued"))
        await asyncio.sleep(0.05)

        shutdown_thread = threading.Thread(target=svc.shutdown)
        shutdown_thread.start()
        time.sleep(0.05)
        release.set()
        shutdown_thread.join(timeout=3.0)

        # New work rejected after shutdown.
        with self.assertRaises(STTQueueFullError):
            await svc.transcribe_file("late")

        # Active finished before unload; queued never ran.
        self.assertIn("end:active", order)
        self.assertNotIn("start:queued", order)
        self.assertLess(order.index("end:active"), order.index("unload_whisper"))
        t_active.cancel()
        t_queued.cancel()
        try:
            await t_active
        except BaseException:
            pass
        try:
            await t_queued
        except BaseException:
            pass


class TestStep6BackendPreloadAndShutdown(unittest.TestCase):
    """Step 6 tests for ARIS_PRELOAD_STT parsing, preload recovery, and shutdown cleanup."""

    def test_resolve_preload_stt(self):
        self.assertTrue(_resolve_preload_stt(None, default=True))
        self.assertTrue(_resolve_preload_stt("", default=True))
        for t in ("1", "true", "TRUE", "yes", "on"):
            self.assertTrue(_resolve_preload_stt(t, default=False))
        for f in ("0", "false", "FALSE", "no", "off"):
            self.assertFalse(_resolve_preload_stt(f, default=True))
        self.assertTrue(_resolve_preload_stt("invalid_value", default=True))

    def test_audio_service_preload_failure_falls_back_lazily_and_shutdown_cleans_both(self):
        agent = MagicMock()
        agent.preload_whisper.side_effect = RuntimeError("preload unavailable")
        agent.transcribe.return_value = "lazy ok"
        svc = AudioService(audio_agent=agent)

        with patch("backend.audio_service.shutdown_piper_pool") as mock_piper_down, patch(
            "backend.audio_service.resolve_piper_voice_model"
        ), patch("backend.audio_service.AudioAgent.get_voice_model_sample_rate", return_value=22050):
            # Must not crash initialization when preload fails.
            svc.initialize(preload_tts=False, preload_stt=True)
            agent.preload_whisper.assert_called_once()
            self.assertEqual(asyncio.run(svc.transcribe_file("x.wav")), "lazy ok")
            svc.shutdown()
            agent.unload_whisper.assert_called_once_with(timeout=5.0, closing=True)
            mock_piper_down.assert_called_once()

    def test_create_app_lifespan_respects_preload_stt_env(self):
        from fastapi.testclient import TestClient

        stub_bridge = MagicMock()
        stub_aud = MagicMock()
        init_calls = []

        def fake_init(preload_tts=False, preload_stt=False):
            init_calls.append((preload_tts, preload_stt))

        stub_aud.initialize.side_effect = fake_init
        stub_aud.ready = True

        # Default (unset) -> preload_stt=True
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARIS_PRELOAD_STT", None)
            app = create_app(bridge=stub_bridge, audio_service=stub_aud, auto_initialize_bridge=True)
            with TestClient(app):
                pass
        self.assertEqual(init_calls[-1], (True, True))

        # Explicit false -> preload_stt=False
        with patch.dict(os.environ, {"ARIS_PRELOAD_STT": "false"}, clear=False):
            app = create_app(bridge=stub_bridge, audio_service=stub_aud, auto_initialize_bridge=True)
            with TestClient(app):
                pass
        self.assertEqual(init_calls[-1], (True, False))
        self.assertEqual(stub_aud.shutdown.call_count, 2)


if __name__ == "__main__":
    unittest.main()
