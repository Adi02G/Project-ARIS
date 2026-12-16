"""Stage C3: API Authentication, Authorization, Session Ownership & ESP32 Sensor Isolation Tests."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
import sys
import tempfile
from unittest.mock import patch
import unittest

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from api.adapters import InferenceLockManager
from core.intent_router import IntentRouter
from core.llm_manager import BaseLLMBackend, LLMManager
from core.orchestrator import Orchestrator
from core.state_manager import SilentSoundManager, StateManager
from memory.memory_manager import MemoryManager
from memory.sqlite_memory import SQLiteMemoryStore
from server import create_app, validate_network_binding


class _CapturingBackend(BaseLLMBackend):
    def __init__(self):
        self.prompts = []

    def warm_up(self, model: str):
        return True

    def unload(self, model: str):
        return True

    def chat(self, model: str, messages: list, options: dict = None) -> str:
        self.prompts.append(messages)
        return "Okay."

    def chat_stream(self, model: str, messages: list, options: dict = None):
        self.prompts.append(messages)
        user_text = messages[-1]["content"] if messages else ""
        yield {"message": {"content": f"Reply to {user_text}"}}


class _FakeAudio:
    def transcribe(self, path: str) -> str:
        return "transcribed test audio"


class _FakeVision:
    def analyze_image(self, image_path: str, prompt: str) -> str:
        return "fake vision description"


def _fake_wav_bytes() -> bytes:
    data = b"\x00\x00" * 32
    return (
        b"RIFF"
        + (36 + len(data)).to_bytes(4, "little")
        + b"WAVE"
        + b"fmt \x10\x00\x00\x00\x01\x00\x01\x00\x22\x56\x00\x00\x44\xac\x00\x00\x02\x00\x10\x00"
        + b"data"
        + len(data).to_bytes(4, "little")
        + data
    )


def _fake_png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _fake_synth(text: str, voice_model: str = None) -> bytes:
    return _fake_wav_bytes()


class TestStageC3ApiIsolation(unittest.TestCase):
    """End-to-end Stage C3 tests using temp SQLite DB and injected test credentials."""

    TEST_KEYS = {
        "test-desktop-key-001": {"client_id": "desktop_local", "client_type": "desktop"},
        "test-esp32-s3-key-002": {"client_id": "esp32_s3_a", "client_type": "esp32_s3"},
        "test-esp32-wroom-key-003": {"client_id": "esp32_wroom_a", "client_type": "esp32_wroom"},
    }

    def setUp(self):
        self._env_patch = patch.dict(os.environ, {"ARIS_CLIENT_KEYS": "", "ARIS_API_KEY": ""})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_stage_c3_")
        self.db_path = os.path.join(self.tmp_dir.name, "stage_c3_test.db")
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.mgr = MemoryManager(self.store)
        self.backend = _CapturingBackend()
        self.orch = Orchestrator(
            state_manager=StateManager(SilentSoundManager()),
            llm_manager=LLMManager(backend=self.backend),
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(),
            memory_manager=self.mgr,
        )
        self.lock_mgr = InferenceLockManager()
        self.app = create_app(
            orchestrator=self.orch,
            audio_agent=_FakeAudio(),
            vision_model=_FakeVision(),
            synthesize_func=_fake_synth,
            api_key="test-legacy-key-999",
            client_keys=self.TEST_KEYS,
            lock_manager=self.lock_mgr,
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.orch.close()
        self.tmp_dir.cleanup()

    def test_authentication_missing_invalid_and_spoofed_body_ignored(self):
        # Missing key -> 401
        r_missing = self.client.post("/v1/chat", json={"message": "Hello"})
        self.assertEqual(r_missing.status_code, 401)

        # Invalid key -> 401 and secret not echoed
        bad_key = "wrong-secret-token-xyz"
        r_bad = self.client.post(
            "/v1/chat",
            headers={"X-ARIS-API-Key": bad_key},
            json={"message": "Hello"},
        )
        self.assertEqual(r_bad.status_code, 401)
        self.assertNotIn(bad_key, r_bad.text)

        # Health remains exempt
        r_health = self.client.get("/health")
        self.assertEqual(r_health.status_code, 200)

        # Spoofed client_id/client_type in body cannot override server credential identity
        r_spoof = self.client.post(
            "/v1/chat",
            headers={"X-ARIS-API-Key": "test-esp32-s3-key-002"},
            json={
                "message": "Check identity",
                "client_id": "desktop_local",
                "client_type": "desktop",
            },
        )
        self.assertEqual(r_spoof.status_code, 200)
        self.assertEqual(r_spoof.json()["session_id"], "esp32_s3_a:default")
        sess = self.mgr.get_session("esp32_s3_a:default")
        self.assertIsNotNone(sess)
        self.assertEqual(sess.client_id, "esp32_s3_a")
        self.assertEqual(sess.client_type, "esp32_s3")

    def test_client_permission_enforcement_and_legacy_key_compatibility(self):
        wroom_hdr = {"X-ARIS-API-Key": "test-esp32-wroom-key-003"}
        s3_hdr = {"X-ARIS-API-Key": "test-esp32-s3-key-002"}
        legacy_hdr = {"X-ARIS-API-Key": "test-legacy-key-999"}

        # WROOM denied chat, transcribe, synthesize, vision (403)
        self.assertEqual(self.client.post("/v1/chat", headers=wroom_hdr, json={"message": "hi"}).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/v1/transcribe",
                headers=wroom_hdr,
                files={"file": ("a.wav", io.BytesIO(_fake_wav_bytes()), "audio/wav")},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/v1/synthesize", headers=wroom_hdr, json={"text": "hello"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/v1/vision",
                headers=wroom_hdr,
                files={"file": ("a.png", io.BytesIO(_fake_png_bytes()), "image/png")},
            ).status_code,
            403,
        )

        # WROOM allowed sensor ingestion (200)
        r_wroom_sensor = self.client.post(
            "/v1/sensors/events",
            headers=wroom_hdr,
            json={"sensor_type": "motion", "payload": {"zone": "hallway"}},
        )
        self.assertEqual(r_wroom_sensor.status_code, 200)
        self.assertEqual(r_wroom_sensor.json()["client_id"], "esp32_wroom_a")

        # S3 allowed chat, transcribe, synthesize, vision (200) and denied sensors (403)
        self.assertEqual(self.client.post("/v1/chat", headers=s3_hdr, json={"message": "hi"}).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/v1/transcribe",
                headers=s3_hdr,
                files={"file": ("a.wav", io.BytesIO(_fake_wav_bytes()), "audio/wav")},
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post("/v1/synthesize", headers=s3_hdr, json={"text": "hello"}).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/v1/vision",
                headers=s3_hdr,
                files={"file": ("a.png", io.BytesIO(_fake_png_bytes()), "image/png")},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/v1/sensors/events",
                headers=s3_hdr,
                json={"sensor_type": "motion", "payload": {}},
            ).status_code,
            403,
        )

        # Legacy key allowed chat & audio/vision, denied sensors
        r_leg = self.client.post("/v1/chat", headers=legacy_hdr, json={"message": "legacy hi"})
        self.assertEqual(r_leg.status_code, 200)
        self.assertEqual(r_leg.json()["session_id"], "api_default:default")
        self.assertEqual(
            self.client.post(
                "/v1/sensors/events",
                headers=legacy_hdr,
                json={"sensor_type": "motion", "payload": {}},
            ).status_code,
            403,
        )

    def test_session_ownership_cross_client_denial_and_scoped_clear(self):
        desk_hdr = {"X-ARIS-API-Key": "test-desktop-key-001"}
        s3_hdr = {"X-ARIS-API-Key": "test-esp32-s3-key-002"}

        # Desktop creates desktop_main
        r_desk = self.client.post(
            "/v1/chat",
            headers=desk_hdr,
            json={"message": "Desktop private plan", "session_id": "desktop_main"},
        )
        self.assertEqual(r_desk.status_code, 200)
        self.assertEqual(r_desk.json()["session_id"], "desktop_main")

        # S3 cannot access or clear desktop_main -> 403
        r_hijack = self.client.post(
            "/v1/chat",
            headers=s3_hdr,
            json={"message": "Read history", "session_id": "desktop_main"},
        )
        self.assertEqual(r_hijack.status_code, 403)

        r_cross_clear = self.client.post(
            "/v1/chat",
            headers=s3_hdr,
            json={"message": "Clear conversation", "session_id": "desktop_main"},
        )
        self.assertEqual(r_cross_clear.status_code, 403)
        self.assertEqual(len(self.mgr.get_recent_conversation(limit=10, session_id="desktop_main")), 1)

        # Invalid session_id format -> 422
        r_invalid_sid = self.client.post(
            "/v1/chat",
            headers=s3_hdr,
            json={"message": "hi", "session_id": "bad session/id!"},
        )
        self.assertEqual(r_invalid_sid.status_code, 422)

    def test_concurrent_api_requests_preserve_session_isolation(self):
        desk_hdr = {"X-ARIS-API-Key": "test-desktop-key-001"}
        s3_hdr = {"X-ARIS-API-Key": "test-esp32-s3-key-002"}

        with TestClient(self.app) as conc_client:
            def send_msg(hdr, sid, msg):
                return conc_client.post("/v1/chat", headers=hdr, json={"message": msg, "session_id": sid})

            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [
                    pool.submit(send_msg, desk_hdr, "desk_conc", f"desk_msg_{i}") for i in range(4)
                ] + [
                    pool.submit(send_msg, s3_hdr, "s3_conc", f"s3_msg_{i}") for i in range(4)
                ]
                results = [f.result(timeout=15) for f in futures]

            for r in results:
                self.assertEqual(r.status_code, 200)

            desk_turns = self.mgr.get_recent_conversation(limit=20, session_id="desk_conc")
            s3_turns = self.mgr.get_recent_conversation(limit=20, session_id="s3_conc")
            self.assertEqual(len(desk_turns), 4)
            self.assertEqual(len(s3_turns), 4)
            self.assertTrue(all(t.user_message.startswith("desk_msg_") for t in desk_turns))
            self.assertTrue(all(t.user_message.startswith("s3_msg_") for t in s3_turns))

    def test_sensor_validation_isolation_and_no_inference_lock(self):
        wroom_hdr = {"X-ARIS-API-Key": "test-esp32-wroom-key-003"}

        # Invalid sensor_type -> 422
        r_bad_type = self.client.post(
            "/v1/sensors/events",
            headers=wroom_hdr,
            json={"sensor_type": "bad type!", "payload": {}},
        )
        self.assertEqual(r_bad_type.status_code, 422)

        # Oversized payload (> 4096 bytes) -> 422
        r_big = self.client.post(
            "/v1/sensors/events",
            headers=wroom_hdr,
            json={"sensor_type": "motion", "payload": {"blob": "x" * 4200}},
        )
        self.assertEqual(r_big.status_code, 422)

        # Invalid timestamp -> 422
        r_bad_ts = self.client.post(
            "/v1/sensors/events",
            headers=wroom_hdr,
            json={"sensor_type": "motion", "payload": {}, "timestamp": -5.0},
        )
        self.assertEqual(r_bad_ts.status_code, 422)

        # Sensor endpoint succeeds even while InferenceLockManager is held
        async def _check_no_lock():
            async with self.lock_mgr.acquire_timeout(timeout=1.0):
                self.assertTrue(self.lock_mgr.is_locked)
                r_ok = self.client.post(
                    "/v1/sensors/events",
                    headers=wroom_hdr,
                    json={"sensor_type": "door", "payload": {"open": True}, "timestamp": 1764020000.0},
                )
                return r_ok

        r_ok = asyncio.run(_check_no_lock())
        self.assertEqual(r_ok.status_code, 200)
        events = self.mgr.get_sensor_events(client_id="esp32_wroom_a", limit=10)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].sensor_type, "door")

        # Sensor events never enter conversation history or LLM context
        self.assertEqual(self.mgr.get_recent_conversation(limit=20), [])
        self.assertEqual(self.mgr.build_context(include_conversation=True, include_memories=True), "")

    def test_aris_client_keys_env_and_lan_binding_validation(self):
        env_json = json.dumps({
            "env-wroom-key": {"client_id": "esp32_wroom_a", "client_type": "esp32_wroom"}
        })
        validate_network_binding("0.0.0.0", True, None, client_keys=env_json)
        with self.assertRaises(ValueError):
            validate_network_binding("0.0.0.0", True, None, client_keys=None)


if __name__ == "__main__":
    unittest.main()

