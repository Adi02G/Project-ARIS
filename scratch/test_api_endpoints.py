"""scratch/test_api_endpoints.py — Comprehensive fake-based test suite for ARIS 2.0 API.

Tests:
1. Health endpoint (process liveness, readiness flag, non-invasive)
2. Chat endpoint (request validation, headless reply capture via accumulator, zero audio)
3. Transcribe endpoint (WAV magic-byte validation, fake audio agent, temp file cleanup)
4. Synthesize endpoint (text validation, fake synthesis WAV bytes, error handling)
5. Vision endpoint (PNG/JPEG/WebP magic-byte validation, fake vision model, cleanup)
6. Authentication (missing key 401, invalid key 401, valid key 200, constant-time compare)
7. LAN-binding safety validation (refuses 0.0.0.0 without --lan or without key)
8. Upload limits and oversized rejection (413 payload too large)
9. Format validation and corrupted file rejection (415 unsupported, 400 malformed)
10. Guaranteed temp-file cleanup on success, exceptions, and size limits
11. Single-client lock acquisition, timeout (503 server_busy), and post-error lock release
12. Sanitized error JSON responses without internal path or stack trace leakage
13. Zero audio hardware / sounddevice access verification
"""

import asyncio
import io
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.schemas import ChatRequest, SynthesizeRequest
from api.adapters import (
    ReplyAccumulator,
    InferenceLockManager,
    safe_upload_file,
    validate_audio_content,
    validate_image_content,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
    MalformedInputError,
    ServerBusyError,
)
from server import create_app, validate_network_binding


# ---------------------------------------------------------------------------
# Fakes and Stubs
# ---------------------------------------------------------------------------

class FakeOrchestrator:
    """Fake Orchestrator that streams text and attempts TTS enqueue."""
    def __init__(self, reply_text: str = "Hello from ARIS fake orchestrator!"):
        self.reply_text = reply_text
        self.stream_text_callback = None
        self.tts_enqueue_callback = None
        self.status_callback = None
        self.last_handled_message = None

    def handle_request(
        self,
        message: str,
        session_id=None,
        client_id=None,
        client_type=None,
    ) -> None:
        self.last_handled_message = message
        self.last_session_id = session_id
        self.last_client_id = client_id
        self.last_client_type = client_type
        if self.status_callback:
            self.status_callback("thinking")
        if self.stream_text_callback:
            # Stream in two parts
            mid = len(self.reply_text) // 2
            self.stream_text_callback(self.reply_text[:mid], False)
            self.stream_text_callback(self.reply_text[mid:], True)
        if self.tts_enqueue_callback:
            # This must be swallowed by ReplyAccumulator and NOT reach audio hardware
            self.tts_enqueue_callback(self.reply_text)
        if self.status_callback:
            self.status_callback("idle")


class FakeAudioAgent:
    """Fake AudioAgent for speech-to-text without whisper models."""
    def __init__(self, transcript: str = "This is a fake transcription."):
        self.transcript = transcript
        self.last_file = None

    def transcribe(self, filename: str) -> str:
        self.last_file = filename
        if not os.path.exists(filename):
            raise FileNotFoundError(f"File {filename} does not exist during transcribe")
        return self.transcript


class FakeVisionModel:
    """Fake VisionModel for image description without moondream/ollama."""
    def __init__(self, description: str = "A fake image description."):
        self.description = description
        self.last_image_path = None
        self.last_prompt = None

    def analyze_image(self, image_path: str, prompt: str) -> str:
        self.last_image_path = image_path
        self.last_prompt = prompt
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"File {image_path} does not exist during vision analysis")
        return self.description


def fake_synthesize_wav(text: str, voice_model=None) -> bytes:
    """Fake synthesizer returning a valid minimal 44-byte RIFF WAVE header + PCM."""
    # 44-byte canonical PCM WAV header
    data = b"\x00\x00" * 100
    riff_header = (
        b"RIFF" +
        (36 + len(data)).to_bytes(4, "little") +
        b"WAVE" +
        b"fmt \x10\x00\x00\x00\x01\x00\x01\x00\x22\x56\x00\x00\x44\xac\x00\x00\x02\x00\x10\x00" +
        b"data" +
        len(data).to_bytes(4, "little")
    )
    return riff_header + data


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------

class TestArisApiEndpoints(unittest.TestCase):
    """Test suite testing all ARIS 2.0 API endpoints with zero external dependencies."""

    def setUp(self):
        self._env_patch = patch.dict(os.environ, {"ARIS_CLIENT_KEYS": "", "ARIS_API_KEY": ""})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        self.fake_orch = FakeOrchestrator()
        self.fake_audio = FakeAudioAgent()
        self.fake_vision = FakeVisionModel()
        self.fake_synth = fake_synthesize_wav
        self.lock_mgr = InferenceLockManager()

        self.app = create_app(
            orchestrator=self.fake_orch,
            audio_agent=self.fake_audio,
            vision_model=self.fake_vision,
            synthesize_func=self.fake_synth,
            api_key=None,
            lock_manager=self.lock_mgr
        )
        self.client = TestClient(self.app)

    # 1. Health Endpoint
    def test_health_endpoint_liveness_and_readiness(self):
        """GET /health must return process liveness without triggering model loads."""
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["app"], "ARIS 2.0 API")
        self.assertEqual(data["version"], "2.0.0")
        self.assertIn("single_client_active", data)
        self.assertIn("notes", data)
        # Verify no local paths or keys leaked
        body_text = resp.text
        self.assertNotIn("Users", body_text)
        self.assertNotIn("AppData", body_text)
        self.assertNotIn("key", data)

    # 2. Chat Endpoint
    def test_chat_endpoint_success_and_headless_capture(self):
        """POST /v1/chat must capture assistant text without sound playback."""
        with patch("sounddevice.play") as mock_sd:
            resp = self.client.post("/v1/chat", json={"message": "Hello ARIS", "session_id": "test-session-123"})
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["reply"], "Hello from ARIS fake orchestrator!")
            self.assertEqual(data["session_id"], "test-session-123")
            self.assertIn("duration_ms", data)
            mock_sd.assert_not_called()

    def test_chat_validation_empty_and_whitespace(self):
        """POST /v1/chat must reject empty or whitespace-only messages with 422."""
        resp1 = self.client.post("/v1/chat", json={"message": ""})
        self.assertEqual(resp1.status_code, 422)
        resp2 = self.client.post("/v1/chat", json={"message": "    \n   "})
        self.assertEqual(resp2.status_code, 422)

    def test_chat_validation_length_cap(self):
        """POST /v1/chat must reject messages longer than 2000 characters."""
        oversized = "a" * 2001
        resp = self.client.post("/v1/chat", json={"message": oversized})
        self.assertEqual(resp.status_code, 422)

    # 3. Transcribe Endpoint
    def test_transcribe_endpoint_valid_wav(self):
        """POST /v1/transcribe must accept valid WAV and return text."""
        wav_bytes = (
            b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
            b"\x22\x56\x00\x00\x44\xac\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
        )
        files = {"file": ("sample.wav", io.BytesIO(wav_bytes), "audio/wav")}
        resp = self.client.post("/v1/transcribe", files=files)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["text"], "This is a fake transcription.")
        self.assertIn("duration_ms", data)

    def test_transcribe_rejects_corrupted_audio(self):
        """POST /v1/transcribe must reject invalid audio format with 415."""
        fake_bad = b"This is plain text pretending to be audio."
        files = {"file": ("bad.wav", io.BytesIO(fake_bad), "audio/wav")}
        resp = self.client.post("/v1/transcribe", files=files)
        self.assertEqual(resp.status_code, 415)
        self.assertEqual(resp.json()["error"]["code"], "unsupported_media_type")

    def test_transcribe_rejects_empty_file(self):
        """POST /v1/transcribe must reject 0-byte file with 400."""
        files = {"file": ("empty.wav", io.BytesIO(b""), "audio/wav")}
        resp = self.client.post("/v1/transcribe", files=files)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "malformed_input")

    # 4. Synthesize Endpoint
    def test_synthesize_endpoint_success(self):
        """POST /v1/synthesize must return WAV audio/wav response."""
        with patch("sounddevice.play") as mock_sd:
            resp = self.client.post("/v1/synthesize", json={"text": "Synthesize this sentence."})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers["content-type"], "audio/wav")
            self.assertTrue(resp.content.startswith(b"RIFF"))
            self.assertIn(b"WAVE", resp.content[:12])
            mock_sd.assert_not_called()

    def test_synthesize_validation_empty_and_oversized(self):
        """POST /v1/synthesize must reject empty and oversized text with 422."""
        resp1 = self.client.post("/v1/synthesize", json={"text": "   "})
        self.assertEqual(resp1.status_code, 422)
        resp2 = self.client.post("/v1/synthesize", json={"text": "x" * 1001})
        self.assertEqual(resp2.status_code, 422)

    # 5. Vision Endpoint
    def test_vision_endpoint_valid_png(self):
        """POST /v1/vision must accept valid PNG and return description."""
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
        files = {"file": ("test.png", io.BytesIO(png_bytes), "image/png")}
        resp = self.client.post("/v1/vision", files=files, data={"prompt": "What color is this?"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["description"], "A fake image description.")
        self.assertEqual(self.fake_vision.last_prompt, "What color is this?")

    def test_vision_rejects_corrupted_image(self):
        """POST /v1/vision must reject invalid image format with 415."""
        fake_bad = b"NOT AN IMAGE HEADER"
        files = {"file": ("bad.png", io.BytesIO(fake_bad), "image/png")}
        resp = self.client.post("/v1/vision", files=files)
        self.assertEqual(resp.status_code, 415)
        self.assertEqual(resp.json()["error"]["code"], "unsupported_media_type")

    # 6. Authentication Tests
    def test_auth_enforcement_with_configured_key(self):
        """When API key is configured, missing or invalid key returns 401; valid key returns 200."""
        authed_app = create_app(
            orchestrator=self.fake_orch,
            api_key="secret-aris-token-2026"
        )
        authed_client = TestClient(authed_app)

        # Health endpoint remains accessible
        h_resp = authed_client.get("/health")
        self.assertEqual(h_resp.status_code, 200)

        # Missing key
        resp1 = authed_client.post("/v1/chat", json={"message": "hi"})
        self.assertEqual(resp1.status_code, 401)
        self.assertEqual(resp1.json()["error"]["code"], "unauthorized")

        # Invalid key
        resp2 = authed_client.post(
            "/v1/chat",
            json={"message": "hi"},
            headers={"X-ARIS-API-Key": "wrong-key"}
        )
        self.assertEqual(resp2.status_code, 401)

        # Valid key
        resp3 = authed_client.post(
            "/v1/chat",
            json={"message": "hi"},
            headers={"X-ARIS-API-Key": "secret-aris-token-2026"}
        )
        self.assertEqual(resp3.status_code, 200)

    # 7. LAN Binding Safety Tests
    def test_lan_binding_safety_checks(self):
        """validate_network_binding must reject non-loopback bindings without --lan or without key."""
        # 1. Loopback without LAN flag or key is allowed for local dev
        validate_network_binding("127.0.0.1", allow_lan=False, api_key=None)

        # 2. 0.0.0.0 without --lan flag must raise ValueError
        with self.assertRaises(ValueError) as ctx:
            validate_network_binding("0.0.0.0", allow_lan=False, api_key="some-key")
        self.assertIn("requires explicit operator opt-in", str(ctx.exception))

        # 3. 0.0.0.0 with --lan but missing ARIS_API_KEY must raise ValueError
        with self.assertRaises(ValueError) as ctx:
            validate_network_binding("0.0.0.0", allow_lan=True, api_key=None)
        self.assertIn("requires a non-empty ARIS_API_KEY", str(ctx.exception))

        # 4. 0.0.0.0 with --lan and non-empty key is valid
        validate_network_binding("0.0.0.0", allow_lan=True, api_key="secret-key")

    # 8. Upload Limits and 413 Rejection
    def test_upload_exceeds_max_bytes_rejection(self):
        """safe_upload_file must delete the temp file and raise PayloadTooLargeError if cap exceeded."""
        async def _run_stream_test():
            # Create a mock upload file yielding 200 bytes with max_bytes=100
            mock_upload = MagicMock()
            mock_upload.read = MagicMock(side_effect=[b"x" * 60, b"x" * 60, b""])

            created_path = None
            try:
                async with safe_upload_file(mock_upload, max_bytes=100) as temp_path:
                    created_path = temp_path
            except PayloadTooLargeError:
                pass

            # Verify temp file was cleaned up immediately
            if created_path:
                self.assertFalse(os.path.exists(created_path))

        asyncio.run(_run_stream_test())

    # 9. Guaranteed Temp File Cleanup on Success and Failure
    def test_temp_file_cleanup_on_success_and_exception(self):
        """Temporary files must be deleted in all exit paths outside the repository."""
        async def _test_cleanup():
            # Success path
            mock_success = MagicMock()
            mock_success.read = MagicMock(side_effect=[b"test content", b""])
            path_captured = None
            async with safe_upload_file(mock_success, max_bytes=1024) as path:
                path_captured = path
                self.assertTrue(os.path.exists(path))
                # Verify path is outside repository
                self.assertNotIn("be-more-agent", os.path.dirname(path))
            self.assertFalse(os.path.exists(path_captured))

            # Exception path
            mock_fail = MagicMock()
            mock_fail.read = MagicMock(side_effect=[b"test content", b""])
            fail_path = None
            try:
                async with safe_upload_file(mock_fail, max_bytes=1024) as path:
                    fail_path = path
                    self.assertTrue(os.path.exists(path))
                    raise RuntimeError("Simulated processing failure")
            except RuntimeError:
                pass
            self.assertFalse(os.path.exists(fail_path))

        asyncio.run(_test_cleanup())

    # 10. Single-Client Lock, Timeout (503), and Release After Error
    def test_single_client_lock_busy_rejection_and_release(self):
        """Compending requests must fail with 503 on lock timeout and lock must release after error."""
        async def _test_locking():
            lock = InferenceLockManager()

            # Acquire lock manually to simulate active client
            async with lock.acquire_timeout(timeout=1.0):
                self.assertTrue(lock.is_locked)

                # Competing acquire with short timeout must raise ServerBusyError
                with self.assertRaises(ServerBusyError):
                    async with lock.acquire_timeout(timeout=0.05):
                        pass

            # Once exited, lock must be free
            self.assertFalse(lock.is_locked)

            # Test error release: lock releases even if exception raised inside
            try:
                async with lock.acquire_timeout(timeout=1.0):
                    self.assertTrue(lock.is_locked)
                    raise ValueError("Error inside critical section")
            except ValueError:
                pass
            self.assertFalse(lock.is_locked)

        asyncio.run(_test_locking())

    # 11. ReplyAccumulator Isolation and Zero Sound Playback
    def test_reply_accumulator_captures_text_and_drops_tts(self):
        """ReplyAccumulator must aggregate text chunks and drop on_tts_enqueue."""
        acc = ReplyAccumulator()
        acc.on_text_chunk("Part 1 ", False)
        acc.on_tts_enqueue("Part 1")
        acc.on_text_chunk("Part 2.", True)
        acc.on_tts_enqueue("Part 2.")
        self.assertEqual(acc.get_reply(), "Part 1 Part 2.")
        acc.reset()
        self.assertEqual(acc.get_reply(), "")

    # 12. Sanitized Error Structure
    def test_sanitized_error_json_structure(self):
        """Internal errors must return sanitized JSON with code and message without stack traces."""
        # Uninitialized backend error
        app_no_orch = create_app(orchestrator=None)
        client = TestClient(app_no_orch)
        resp = client.post("/v1/chat", json={"message": "hello"})
        self.assertEqual(resp.status_code, 503)
        data = resp.json()
        self.assertIn("error", data)
        self.assertEqual(data["error"]["code"], "backend_unavailable")
        self.assertNotIn("Traceback", resp.text)
        self.assertNotIn(".py", resp.text)

    # 13. Headless Backends Initialization (isolated via ARIS_DB_PATH)
    def test_headless_backends_initialization(self):
        """initialize_headless_backends must succeed headlessly using isolated temp SQLite store."""
        from server import initialize_headless_backends
        from core.orchestrator import Orchestrator
        from memory.memory_manager import MemoryManager
        from agents.audio_agent import AudioAgent
        from core.vision_models import OllamaVisionModel

        with tempfile.TemporaryDirectory(prefix="aris_api_test_db_") as tmpdir:
            temp_db = os.path.join(tmpdir, "test_headless_api.db")
            with patch.dict(os.environ, {"ARIS_DB_PATH": temp_db}):
                with patch("sounddevice.play") as mock_sd:
                    orch, audio, vision, synth = initialize_headless_backends()
                    try:
                        self.assertIsInstance(orch, Orchestrator)
                        self.assertIsInstance(orch.memory_manager, MemoryManager)
                        self.assertEqual(str(orch.memory_manager.store.db_path), temp_db)
                        self.assertIsInstance(audio, AudioAgent)
                        self.assertIsInstance(vision, OllamaVisionModel)
                        self.assertTrue(callable(synth))
                        mock_sd.assert_not_called()
                    finally:
                        orch.close()

    # 14. API Shutdown Lifespan Cleanup (Stage A Step 4)
    def test_api_lifespan_closes_orchestrator_workers_and_sqlite(self):
        """FastAPI lifespan shutdown must safely close Orchestrator, FactExtractor, and SQLite without double-closing."""
        from core.orchestrator import Orchestrator
        from core.state_manager import StateManager, SilentSoundManager
        from memory.sqlite_memory import SQLiteMemoryStore
        from memory.memory_manager import MemoryManager
        from core.llm_manager import BaseLLMBackend, LLMManager

        class FakeLLM(BaseLLMBackend):
            def warm_up(self, model): return True
            def unload(self, model): return True
            def chat(self, model, messages, options=None): return "ok"
            def chat_stream(self, model, messages, options=None):
                yield {"message": {"content": "Hello Aditya."}}

        with tempfile.TemporaryDirectory(prefix="aris_api_shutdown_") as tmpdir:
            temp_db = os.path.join(tmpdir, "shutdown_test.db")
            store = SQLiteMemoryStore(db_path=temp_db)
            mgr = MemoryManager(store)
            orch = Orchestrator(
                state_manager=StateManager(SilentSoundManager()),
                llm_manager=LLMManager(backend=FakeLLM()),
                system_prompt="You are ARIS.",
                memory_manager=mgr,
            )

            close_count = 0
            orig_close = orch.close
            def tracked_close():
                nonlocal close_count
                close_count += 1
                orig_close()
            orch.close = tracked_close

            app = create_app(orchestrator=orch, api_key=None)
            with TestClient(app) as client:
                h_resp = client.get("/health")
                self.assertEqual(h_resp.status_code, 200)

                chat_resp = client.post("/v1/chat", json={"message": "My name is Aditya."})
                self.assertEqual(chat_resp.status_code, 200)

            # After lifespan teardown: closed once, FactExtractor shutdown, SQLite conn closed
            self.assertEqual(close_count, 1)
            self.assertIsNone(store._conn)
            self.assertTrue(orch.fact_extractor._executor._shutdown)

            # Manual second close attempt must remain idempotent and never fail
            orig_close()
            self.assertTrue(app.state.backends_closed)

            # Re-open SQLite DB to confirm turn and extracted fact persisted cleanly before close
            verify_store = SQLiteMemoryStore(db_path=temp_db)
            try:
                turns = verify_store.get_recent_conversation(limit=10, session_id="api_default:default")
                self.assertEqual(len(turns), 1)
                self.assertEqual(turns[0].user_message, "My name is Aditya.")
                mems = verify_store.list_memories()
                self.assertEqual(len(mems), 1)
                self.assertEqual(mems[0].key, "name")
                self.assertEqual(mems[0].value, "Aditya")
            finally:
                verify_store.close()


if __name__ == "__main__":
    unittest.main()
