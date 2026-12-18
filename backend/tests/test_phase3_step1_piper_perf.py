"""Phase 3 Step 1 regression tests: Persistent Piper TTS optimization, queue bounds, cancellation, and cleanup."""

import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import wave

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import agents.audio_agent as audio_agent_mod  # noqa: E402
from agents.audio_agent import (  # noqa: E402
    DEFAULT_PIPER_VOICE_MODEL,
    InvalidVoiceModelError,
    preload_piper_voice,
    shutdown_piper_pool,
    synthesize_wav,
)
from backend.audio_service import AudioService  # noqa: E402
from backend.config import BackendConfig  # noqa: E402
from backend.server import create_app  # noqa: E402


class TestPhase3Step1PiperPerformance(unittest.IsolatedAsyncioTestCase):
    """Verifies single-load persistent Piper reuse, queue bounds, cancellation, shutdown, and security."""

    def setUp(self):
        shutdown_piper_pool()

    def tearDown(self):
        shutdown_piper_pool()

    def test_model_loaded_once_and_reused_across_calls(self):
        """PiperVoice loads once and is reused for bare, relative, and default calls without spawning Popen."""
        orig_runtime = audio_agent_mod._PiperVoiceRuntime
        if orig_runtime is None:
            self.skipTest("In-process piper Python runtime not installed.")

        load_count = 0
        orig_loader = audio_agent_mod._load_piper_voice_instance

        def _counting_load(*args, **kwargs):
            nonlocal load_count
            load_count += 1
            return orig_loader(*args, **kwargs)

        with mock.patch.object(audio_agent_mod, "_load_piper_voice_instance", side_effect=_counting_load), \
             mock.patch("agents.audio_agent.subprocess.Popen") as popen_mock:
            self.assertTrue(preload_piper_voice(DEFAULT_PIPER_VOICE_MODEL))
            w1 = synthesize_wav("Hello ARIS.")
            w2 = synthesize_wav("Testing bare name reuse.", voice_model="en_GB-semaine-medium.onnx")
            w3 = synthesize_wav("Testing canonical reuse.", voice_model="piper/en_GB-semaine-medium.onnx")

            self.assertEqual(load_count, 1)
            self.assertEqual(audio_agent_mod._PIPER_POOL.cached_voice_count, 1)
            popen_mock.assert_not_called()

            for wav_bytes in (w1, w2, w3):
                self.assertTrue(wav_bytes.startswith(b"RIFF"))
                with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                    self.assertEqual((wf.getnchannels(), wf.getsampwidth(), wf.getframerate()), (1, 2, 22050))
                    self.assertGreater(wf.getnframes(), 0)

    def test_cancellation_aborts_chunks_and_skips_file_output(self):
        """Pre-cancelled or mid-stream cancelled synthesis returns empty bytes and writes no disk output."""
        with tempfile.TemporaryDirectory(prefix="aris_p3_cancel_") as tmp:
            out_wav = Path(tmp) / "should_not_exist.wav"
            ev = threading.Event()
            ev.set()
            res = synthesize_wav("Cancelled before run.", output_path=str(out_wav), cancel_event=ev)
            self.assertEqual(res, b"")
            self.assertFalse(out_wav.exists())

            # Simulate mid-chunk cancellation inside PiperVoice.synthesize generator
            class _FakeChunk:
                def __init__(self, pcm: bytes):
                    self.audio_int16_bytes = pcm

            mid_ev = threading.Event()

            class _SlowVoice:
                def synthesize(self, _text):
                    yield _FakeChunk(b"\x01\x00" * 64)
                    mid_ev.set()
                    yield _FakeChunk(b"\x02\x00" * 64)

            fake_runtime = mock.MagicMock()
            fake_runtime.load.return_value = _SlowVoice()
            shutdown_piper_pool()
            with mock.patch.object(audio_agent_mod, "_PiperVoiceRuntime", fake_runtime):
                res_mid = synthesize_wav("Two chunks.", output_path=str(out_wav), cancel_event=mid_ev)
                self.assertEqual(res_mid, b"")
                self.assertFalse(out_wav.exists())

    def test_invalid_path_rejected_even_when_cache_warm(self):
        """Step 6 validation always rejects unsafe models even after valid model is cached."""
        preload_piper_voice(DEFAULT_PIPER_VOICE_MODEL)
        self.assertGreaterEqual(audio_agent_mod._PIPER_POOL.cached_voice_count, 1)
        for bad in ("../evil.onnx", "C:\\evil.onnx", "\\\\srv\\share\\a.onnx", "wakeword.onnx", "piper/en_GB-semaine-medium.onnx.json"):
            with self.assertRaises(InvalidVoiceModelError):
                synthesize_wav("Should fail.", voice_model=bad)

    async def test_audio_service_concurrent_serialization_queue_bounds_and_shutdown(self):
        """AudioService serializes concurrent synthesis, enforces queue cap, isolates owners, and cleans up."""
        svc = AudioService(voice_model=DEFAULT_PIPER_VOICE_MODEL, max_queued_tts=2)
        svc.initialize(preload_tts=True)
        try:
            r_a, r_b = await asyncio.gather(
                svc.synthesize_to_cache("Hello Alice.", owner_client_id="alice", session_id="alice:1"),
                svc.synthesize_to_cache("Hello Bob.", owner_client_id="bob", session_id="bob:1"),
            )
            self.assertIsNotNone(r_a)
            self.assertIsNotNone(r_b)
            self.assertTrue(r_a.wav_bytes.startswith(b"RIFF"))
            self.assertTrue(r_b.wav_bytes.startswith(b"RIFF"))
            self.assertTrue(svc.is_owner(r_a, "alice"))
            self.assertFalse(svc.is_owner(r_a, "bob"))
            self.assertTrue(svc.is_owner(r_b, "bob"))
            self.assertFalse(svc.is_owner(r_b, "alice"))

            # Verify asyncio cancellation sets cancel_event and avoids orphaned cache writes
            started = threading.Event()
            release = threading.Event()

            def _slow_synth(text, voice_model=DEFAULT_PIPER_VOICE_MODEL, cancel_event=None):
                started.set()
                release.wait(timeout=2.0)
                if cancel_event is not None and cancel_event.is_set():
                    return b""
                return b"RIFFfakewavdata"

            before_count = len(svc.cache._items)
            with mock.patch("backend.audio_service.synthesize_wav", side_effect=_slow_synth):
                task = asyncio.create_task(
                    svc.synthesize_to_cache("Cancel me", owner_client_id="alice", session_id="alice:1")
                )
                await asyncio.to_thread(started.wait, 2.0)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                release.set()
            self.assertEqual(len(svc.cache._items), before_count)

            # Verify queue cap drops excess work cleanly without raising or unbounded queuing
            with svc._tts_queue_lock:
                svc._tts_pending = 2
            try:
                overflow = await svc.synthesize_to_cache("Overloaded", owner_client_id="alice")
                self.assertIsNone(overflow)
            finally:
                with svc._tts_queue_lock:
                    svc._tts_pending = 0
        finally:
            svc.shutdown()
            self.assertEqual(len(svc.cache._items), 0)
            self.assertEqual(audio_agent_mod._PIPER_POOL.cached_voice_count, 0)

    async def test_audio_endpoint_owner_isolation_with_persistent_piper(self):
        """HTTP /api/audio/{id}.wav preserves owner isolation with real cached persistent Piper WAV."""
        svc = AudioService(voice_model=DEFAULT_PIPER_VOICE_MODEL)
        svc.initialize(preload_tts=True)
        try:
            cached = await svc.synthesize_to_cache("Owner bound clip.", owner_client_id="web-alice", session_id="alice:s1")
            self.assertIsNotNone(cached)

            cfg = BackendConfig(
                host="127.0.0.1",
                port=8000,
                client_keys=json.dumps(
                    {
                        "p3-alice": {"client_id": "web-alice", "client_type": "web"},
                        "p3-bob": {"client_id": "web-bob", "client_type": "web"},
                    }
                ),
            )
            app = create_app(config=cfg, audio_service=svc, auto_initialize_bridge=False)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
                ok_res = await client.get(f"/api/audio/{cached.audio_id}.wav", headers={"X-ARIS-API-Key": "p3-alice"})
                self.assertEqual(ok_res.status_code, 200)
                self.assertTrue(ok_res.content.startswith(b"RIFF"))

                deny_res = await client.get(f"/api/audio/{cached.audio_id}.wav", headers={"X-ARIS-API-Key": "p3-bob"})
                self.assertEqual(deny_res.status_code, 403)
        finally:
            svc.shutdown()


if __name__ == "__main__":
    unittest.main()
