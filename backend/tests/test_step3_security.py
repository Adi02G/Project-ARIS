"""Phase 1 Step 3 security tests: identity, WS tickets, duplicate/hijack protection, device auth, DB v3, and audio binding."""

import asyncio
import json
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("MKL_DISABLE_FAST_MM", "1")

from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

import httpx
import uvicorn
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.aris_bridge import ARISBridge
from backend.audio_service import AudioCache, AudioService, CachedAudio
from backend.config import BackendConfig
from backend.connection_manager import ConnectionManager, DuplicateConnectionError
from backend.device_manager import DeviceManager, TelemetryValidationError
from backend.security import WebSocketTicketStore
from backend.server import create_app
from core.intent_router import IntentRouter
from core.llm_manager import BaseLLMBackend, LLMManager
from core.orchestrator import Orchestrator
from core.state_manager import SilentSoundManager, StateManager
from memory.memory_interface import SessionNotFoundError, SessionOwnershipError
from memory.memory_manager import MemoryManager, authorize_session
from memory.sqlite_memory import CURRENT_SCHEMA_VERSION, SQLiteMemoryStore


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _EchoLLMBackend(BaseLLMBackend):
    def warm_up(self, model: str) -> bool:
        return True

    def unload(self, model: str) -> bool:
        return True

    def chat(self, model: str, messages: list, options=None) -> str:
        return "Hello! Verified response."

    def chat_stream(self, model: str, messages: list, options=None):
        user_text = messages[-1]["content"] if messages else ""
        yield {"message": {"content": f"Echo: {user_text}"}}


class _StubAudioService:
    def __init__(self, transcript: str = "hello from verified user"):
        self.ready = True
        self.transcript = transcript
        self._cache = AudioCache()

    async def transcribe_file(self, _path: str) -> str:
        return self.transcript

    async def synthesize_to_cache(
        self,
        _text: str,
        owner_client_id: str = "",
        session_id=None,
    ) -> CachedAudio:
        wav_bytes = (
            b"RIFF\x26\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
            b"\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00"
            b"\x02\x00\x10\x00data\x02\x00\x00\x00\x00\x00"
        )
        return self._cache.put(
            wav_bytes,
            sample_rate=16000,
            owner_client_id=owner_client_id,
            session_id=session_id,
        )

    def get_cached_audio(self, audio_id: str):
        return self._cache.get(audio_id)

    @staticmethod
    def is_owner(cached: CachedAudio, client_id) -> bool:
        return AudioService.is_owner(cached, client_id)


def _build_isolated_bridge(tmp_dir: str):
    db_path = Path(tmp_dir) / "step3_security.db"
    store = SQLiteMemoryStore(db_path=db_path)
    mem_mgr = MemoryManager(store=store)
    llm_mgr = LLMManager(backend=_EchoLLMBackend())
    state_mgr = StateManager(sound_manager=SilentSoundManager())
    orch = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="You are ARIS.",
        intent_router=IntentRouter(),
        memory_manager=mem_mgr,
        chat_memory=True,
    )
    bridge = ARISBridge(request_timeout_seconds=10.0)
    bridge._orchestrator = orch
    bridge._state_manager = state_mgr
    bridge._register_state_listener()
    bridge._initialized = True
    return bridge, store, mem_mgr


class TestStep3DatabaseAndTicketUnit(unittest.TestCase):
    """Synchronous unit tests for SQLite v3 migration, ownership isolation, and WS ticket lifecycle."""

    def test_v2_to_v3_migration_locks_legacy_and_scopes_memories(self):
        with tempfile.TemporaryDirectory(prefix="aris_v3_mig_") as tmp_dir:
            db_path = Path(tmp_dir) / "legacy_v2.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);
                INSERT INTO schema_version VALUES (1, 1.0), (2, 2.0);
                CREATE TABLE memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL COLLATE NOCASE,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}'
                );
                INSERT INTO memories (category, key, value, confidence, created_at, updated_at)
                VALUES ('fact', 'legacy_key', 'legacy_secret_fact', 1.0, 1.0, 1.0);
                CREATE TABLE conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_message TEXT NOT NULL,
                    assistant_message TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    session_id TEXT NOT NULL DEFAULT 'legacy_default',
                    client_id TEXT NOT NULL DEFAULT 'legacy'
                );
                INSERT INTO conversations (user_message, assistant_message, timestamp, session_id, client_id)
                VALUES ('legacy prompt', 'legacy reply', 1.0, 'old_orphan_session', 'legacy');
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    client_type TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    last_active_at REAL NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE sensor_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_id TEXT NOT NULL,
                    sensor_type TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    timestamp REAL NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            conn.commit()
            conn.close()

            store = SQLiteMemoryStore(db_path=db_path)
            mgr = MemoryManager(store)
            try:
                self.assertEqual(CURRENT_SCHEMA_VERSION, 3)
                legacy_sess = mgr.get_session("old_orphan_session")
                self.assertIsNotNone(legacy_sess)
                self.assertEqual(legacy_sess.client_id, "legacy")

                # Real authenticated client cannot hijack or read migrated legacy session
                with self.assertRaises(SessionOwnershipError):
                    authorize_session(mgr, "old_orphan_session", "alice", allow_create=True)
                with self.assertRaises(SessionOwnershipError):
                    mgr.get_recent_conversation(session_id="old_orphan_session", client_id="alice")
                with self.assertRaises(SessionOwnershipError):
                    mgr.clear_conversation(session_id="old_orphan_session", client_id="alice")

                # Long-term memories are strictly isolated per client_id
                mgr.remember("profile", "name", "Alice", client_id="alice")
                self.assertEqual([m.value for m in mgr.list_memories(client_id="alice")], ["Alice"])
                self.assertEqual(mgr.list_memories(client_id="bob"), [])

                # Unregistered session rejected when allow_create=False
                with self.assertRaises(SessionNotFoundError):
                    authorize_session(mgr, "never_registered", "alice", allow_create=False)

                # Reversible schema version rollback keeps all data intact
                rolled = store.rollback_schema_v3_to_v2()
                self.assertEqual(rolled, 2)
                self.assertEqual(len(store.get_recent_conversation(session_id="old_orphan_session")), 1)
            finally:
                store.close()

    def test_ws_ticket_single_use_and_expiry(self):
        store = WebSocketTicketStore(ticket_ttl_seconds=5.0)
        from api.adapters import ClientIdentity

        ident = ClientIdentity(client_id="web-alice", client_type="web", scopes=frozenset({"chat"}))
        ticket, ttl = store.issue_ws_ticket(ident)
        self.assertGreaterEqual(len(ticket), 32)
        self.assertEqual(ttl, 5)

        first = store.consume_ws_ticket(ticket)
        self.assertIsNotNone(first)
        self.assertEqual(first.client_id, "web-alice")
        # Replay attempt fails
        self.assertIsNone(store.consume_ws_ticket(ticket))
        self.assertIsNone(store.consume_ws_ticket("forged-ticket"))

        # Loopback principal tokens are unique per browser context
        tok1, id1 = store.get_or_issue_loopback_principal()
        tok2, id2 = store.get_or_issue_loopback_principal()
        self.assertNotEqual(tok1, tok2)
        self.assertNotEqual(id1.client_id, id2.client_id)
        _, id1_again = store.get_or_issue_loopback_principal(tok1)
        self.assertEqual(id1_again.client_id, id1.client_id)

    def test_fact_extractor_cross_client_isolation_and_orchestrator_propagation(self):
        from memory.fact_extractor import FactExtractor

        with tempfile.TemporaryDirectory(prefix="aris_fact_iso_") as tmp_dir:
            bridge, store, mem_mgr = _build_isolated_bridge(tmp_dir)
            extractor = FactExtractor(memory_manager=mem_mgr)
            bridge._orchestrator.fact_extractor = extractor
            try:
                # Direct async extraction isolates owners even for identical preference text
                f_alice = extractor.process_turn_async(
                    "My name is Alice. My favorite color is blue.",
                    "Nice to meet you, Alice.",
                    client_id="web-alice",
                )
                f_bob = extractor.process_turn_async(
                    "My name is Bob. My favorite color is blue.",
                    "Nice to meet you, Bob.",
                    client_id="web-bob",
                )
                saved_a = f_alice.result(timeout=5.0)
                saved_b = f_bob.result(timeout=5.0)
                self.assertEqual({c.key for c in saved_a}, {"name", "favorite_color"})
                self.assertEqual({c.key for c in saved_b}, {"name", "favorite_color"})

                # End-to-end Orchestrator async extraction propagates client_id cleanly
                bridge._orchestrator.handle_request(
                    "My hometown is Kyoto.",
                    session_id="alice-fact-sess",
                    client_id="web-alice",
                    client_type="web",
                )
                extractor.close(wait=True)

                alice_mems = {m.key: (m.value, m.client_id) for m in mem_mgr.list_memories(client_id="web-alice")}
                bob_mems = {m.key: (m.value, m.client_id) for m in mem_mgr.list_memories(client_id="web-bob")}
                legacy_mems = mem_mgr.list_memories(client_id="legacy")

                self.assertEqual(alice_mems["name"], ("Alice", "web-alice"))
                self.assertEqual(alice_mems["city"], ("Kyoto", "web-alice"))
                self.assertEqual(bob_mems["name"], ("Bob", "web-bob"))
                self.assertNotIn("city", bob_mems)
                self.assertEqual(legacy_mems, [])

                # Cross-client context builder must never leak Alice's extracted city to Bob
                bob_ctx = mem_mgr.build_context(include_conversation=False, include_memories=True, client_id="web-bob")
                self.assertNotIn("Alice", bob_ctx)
                self.assertNotIn("Kyoto", bob_ctx)

                # Legacy namespace explicitly rejected for client-scoped fact extraction
                with self.assertRaises(ValueError):
                    extractor.process_turn("My name is Mallory.", "Hi.", client_id="legacy")
            finally:
                bridge.shutdown()


class TestStep3ConnectionManagerAndTelemetry(unittest.IsolatedAsyncioTestCase):
    """Tests duplicate WS rejection, old-socket safe disconnect, and telemetry validation."""

    async def test_duplicate_ws_rejected_and_old_socket_cannot_drop_newer(self):
        cm = ConnectionManager(send_timeout_seconds=1.0)
        ws1 = MagicMock()
        ws2 = MagicMock()
        accepted = []

        async def _accept():
            accepted.append(1)

        ws1.accept = _accept
        ws2.accept = _accept

        await cm.connect_web(ws1, client_id="alice", reject_duplicate=True)
        with self.assertRaises(DuplicateConnectionError):
            await cm.connect_web(ws2, client_id="alice", reject_duplicate=True)

        # Force replace/check socket identity guard: disconnecting ws2 (old/unregistered) must not pop ws1
        removed_wrong = await cm.disconnect_web("alice", websocket=ws2)
        self.assertFalse(removed_wrong)
        self.assertIn("alice", await cm.get_web_client_ids())

        removed_right = await cm.disconnect_web("alice", websocket=ws1)
        self.assertTrue(removed_right)
        self.assertNotIn("alice", await cm.get_web_client_ids())

    def test_device_telemetry_validation(self):
        cm = ConnectionManager()
        dm = DeviceManager(connection_manager=cm)
        dm.register_device("esp32-s3-1")

        with self.assertRaises(TelemetryValidationError):
            dm.record_heartbeat("esp32-s3-1", {"rssi": 25})
        with self.assertRaises(TelemetryValidationError):
            dm.record_heartbeat("esp32-s3-1", {"battery_pct": 150})
        with self.assertRaises(TelemetryValidationError):
            dm.record_heartbeat("esp32-s3-1", {"firmware_version": "bad version; rm -rf /"})
        with self.assertRaises(TelemetryValidationError):
            dm.handle_audio_event("esp32-s3-1", {"event": "INVALID EVENT!"})

        rec = dm.record_heartbeat("esp32-s3-1", {"rssi": -62, "battery_pct": 85, "firmware_version": "1.0.0"})
        self.assertEqual(rec.rssi, -62)
        self.assertEqual(rec.battery_pct, 85)


class TestStep3EndToEndSecurity(unittest.IsolatedAsyncioTestCase):
    """Full live-server tests for identity, IDOR, WS hijacking, ESP32 auth, and audio security."""

    CLIENT_KEYS = json.dumps(
        {
            "key-alice": {"client_id": "web-alice", "client_type": "web"},
            "key-bob": {"client_id": "web-bob", "client_type": "web"},
        }
    )
    DEVICE_KEYS = json.dumps(
        {
            "esp32-s3-1": "dev-secret-1",
        }
    )

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step3_e2e_")
        self.bridge, self.store, self.mem_mgr = _build_isolated_bridge(self.tmp_dir.name)
        self.audio_svc = _StubAudioService(transcript="check my secure reminder")
        self.port = _pick_free_port()
        cfg = BackendConfig(
            host="127.0.0.1",
            port=self.port,
            log_level="WARNING",
            client_keys=self.CLIENT_KEYS,
            device_keys=self.DEVICE_KEYS,
            allowed_device_ids=("esp32-s3-1",),
        )
        self.app = create_app(
            config=cfg,
            bridge=self.bridge,
            audio_service=self.audio_svc,
            auto_initialize_bridge=False,
        )
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.server_task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await self.server_task
        self.bridge.shutdown()
        self.tmp_dir.cleanup()

    async def test_step3_full_security_controls(self):
        base_http = f"http://127.0.0.1:{self.port}"
        base_ws = f"ws://127.0.0.1:{self.port}"
        hdr_a = {"X-ARIS-API-Key": "key-alice"}
        hdr_b = {"X-ARIS-API-Key": "key-bob"}
        hdr_dev = {"X-ARIS-Device-Token": "dev-secret-1"}
        wav_bytes = (
            b"RIFF\x26\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
            b"\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00"
            b"\x02\x00\x10\x00data\x02\x00\x00\x00\x00\x00"
        )

        async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
            # 1. Unauthenticated callers cannot impersonate authenticated clients or read protected endpoints
            self.assertEqual((await client.post("/api/chat", json={"message": "hi", "client_id": "web-alice"})).status_code, 401)
            self.assertEqual((await client.post("/api/auth/ws-ticket")).status_code, 401)
            self.assertEqual((await client.get("/api/audio/anything.wav")).status_code, 401)

            # 2. Alice chats with spoofed client_id="web-bob" -> server binds session strictly to web-alice
            r_alice = await client.post(
                "/api/chat",
                headers=hdr_a,
                json={
                    "message": "Alice confidential note",
                    "source": "web",
                    "session_id": "alice-private-sess",
                    "client_id": "web-bob",
                    "speak": True,
                },
            )
            self.assertEqual(r_alice.status_code, 200)
            alice_body = r_alice.json()
            self.assertEqual(alice_body["session_id"], "alice-private-sess")
            self.assertIsNotNone(alice_body["audio_url"])
            audio_id_part = alice_body["audio_url"].rsplit("/", 1)[-1].removesuffix(".wav")
            self.assertGreaterEqual(len(audio_id_part), 24)
            sess_rec = self.mem_mgr.get_session("alice-private-sess")
            self.assertIsNotNone(sess_rec)
            self.assertEqual(sess_rec.client_id, "web-alice")

            # Web user trying to claim source="esp32" is rejected
            r_web_spoof_esp = await client.post(
                "/api/audio/turn",
                headers=hdr_a,
                files={"file": ("mic.wav", wav_bytes, "audio/wav")},
                data={"source": "esp32", "client_id": "esp32-s3-1"},
            )
            self.assertEqual(r_web_spoof_esp.status_code, 403)

            # 3. Client B (Bob) CANNOT access, append, or clear Alice's session
            self.assertEqual(
                (await client.get("/api/sessions/alice-private-sess/history", headers=hdr_b)).status_code,
                403,
            )
            self.assertEqual(
                (
                    await client.post(
                        "/api/chat",
                        headers=hdr_b,
                        json={"message": "Steal history", "session_id": "alice-private-sess"},
                    )
                ).status_code,
                403,
            )
            self.assertEqual(
                (await client.delete("/api/sessions/alice-private-sess", headers=hdr_b)).status_code,
                403,
            )
            # Unknown session returns 404 on history read/delete
            self.assertEqual(
                (await client.get("/api/sessions/does-not-exist/history", headers=hdr_a)).status_code,
                404,
            )
            self.assertEqual(
                (await client.delete("/api/sessions/does-not-exist", headers=hdr_a)).status_code,
                404,
            )

            # Alice CAN read her own history
            r_hist = await client.get("/api/sessions/alice-private-sess/history", headers=hdr_a)
            self.assertEqual(r_hist.status_code, 200)
            self.assertEqual(len(r_hist.json()["turns"]), 1)

            # 4. Audio endpoint security: unauthenticated 401, Bob 403, Alice 200
            self.assertEqual((await client.get(alice_body["audio_url"])).status_code, 401)
            self.assertEqual((await client.get(alice_body["audio_url"], headers=hdr_b)).status_code, 403)
            r_alice_wav = await client.get(alice_body["audio_url"], headers=hdr_a)
            self.assertEqual(r_alice_wav.status_code, 200)
            self.assertTrue(r_alice_wav.content.startswith(b"RIFF"))

            # Alice CAN clear her own session
            r_del = await client.delete("/api/sessions/alice-private-sess", headers=hdr_a)
            self.assertEqual(r_del.status_code, 200)
            self.assertEqual(r_del.json()["cleared_turns"], 1)

            # 5. WebSocket authentication: reject permanent key in query string, reject invalid ticket,
            # enforce ticket single-use, and reject duplicate active client IDs
            with self.assertRaises(Exception):
                async with websockets.connect(f"{base_ws}/ws/web?api_key=key-alice"):
                    pass
            with self.assertRaises(Exception):
                async with websockets.connect(f"{base_ws}/ws/web?ticket=invalid-ticket"):
                    pass

            ticket_a1 = (await client.post("/api/auth/ws-ticket", headers=hdr_a)).json()["ticket"]
            ticket_a2 = (await client.post("/api/auth/ws-ticket", headers=hdr_a)).json()["ticket"]
            async with websockets.connect(f"{base_ws}/ws/web?ticket={ticket_a1}") as ws_alice:
                _ = json.loads(await asyncio.wait_for(ws_alice.recv(), timeout=3.0))
                # Replay of ticket_a1 must fail
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/web?ticket={ticket_a1}"):
                        pass
                # Second ticket for SAME active user (web-alice) must be rejected as duplicate active ID
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/web?ticket={ticket_a2}"):
                        pass

                # 6. ESP32 device authentication & allowlisting
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1"):
                        pass
                with self.assertRaises(Exception):
                    async with websockets.connect(
                        f"{base_ws}/ws/device?device_id=esp32-s3-999",
                        additional_headers=hdr_dev,
                    ):
                        pass
                with self.assertRaises(Exception):
                    async with websockets.connect(
                        f"{base_ws}/ws/device?device_id=esp32-s3-1&device_token=dev-secret-1"
                    ):
                        pass

                async with websockets.connect(
                    f"{base_ws}/ws/device?device_id=esp32-s3-1",
                    additional_headers=hdr_dev,
                ) as dev_ws:
                    # Reject duplicate active device connection
                    with self.assertRaises(Exception):
                        async with websockets.connect(
                            f"{base_ws}/ws/device?device_id=esp32-s3-1",
                            additional_headers=hdr_dev,
                        ):
                            pass

                    # Authenticated ESP32 audio turn delivers audio_command ONLY to esp32-s3-1 and binds WAV to esp32-s3-1
                    r_dev_turn = await client.post(
                        "/api/audio/turn",
                        headers=hdr_dev,
                        files={"file": ("esp32.wav", wav_bytes, "audio/wav")},
                        data={"source": "esp32", "session_id": "esp32-s3-1:default", "speak": "true"},
                    )
                    self.assertEqual(r_dev_turn.status_code, 200)
                    dev_audio_url = r_dev_turn.json()["audio_url"]
                    self.assertEqual((await client.get(dev_audio_url, headers=hdr_dev)).status_code, 200)
                    self.assertEqual((await client.get(dev_audio_url, headers=hdr_a)).status_code, 403)

                    # Invalid telemetry over live WS returns invalid_telemetry error without killing socket
                    await dev_ws.send(json.dumps({"type": "heartbeat", "rssi": 500, "battery_pct": -10}))
                    tel_events = []
                    for _ in range(15):
                        pkt = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                        tel_events.append(pkt)
                        if pkt.get("type") == "error":
                            break
                    self.assertTrue(
                        any(e.get("type") == "error" and e.get("code") == "invalid_telemetry" for e in tel_events),
                        f"Missing invalid_telemetry error in {tel_events}",
                    )

    def test_frontend_uses_ws_tickets_and_auth_headers_without_url_secrets(self):
        app_js = (REPO_ROOT / "backend" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("/api/auth/ws-ticket", app_js)
        self.assertIn("buildAuthHeaders", app_js)
        self.assertIn("X-ARIS-API-Key", app_js)
        self.assertIn("X-ARIS-Client-Token", app_js)
        self.assertNotIn("?client_id=", app_js)
        self.assertNotIn("?api_key=", app_js)

    async def test_loopback_mode_still_isolates_principals_and_audio(self):
        tmp = tempfile.TemporaryDirectory(prefix="aris_step3_loopback_")
        bridge, _store, _mgr = _build_isolated_bridge(tmp.name)
        aud = _StubAudioService()
        port = _pick_free_port()
        app = create_app(
            config=BackendConfig(host="127.0.0.1", port=port, log_level="WARNING"),
            bridge=bridge,
            audio_service=aud,
            auto_initialize_bridge=False,
        )
        srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(srv.serve())
        while not srv.started:
            await asyncio.sleep(0.05)
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as c1, \
                       httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as c2:
                t1 = (await c1.post("/api/auth/ws-ticket")).json()
                t2 = (await c2.post("/api/auth/ws-ticket")).json()
                self.assertNotEqual(t1["client_id"], t2["client_id"])
                self.assertNotEqual(t1["client_token"], t2["client_token"])

                chat1 = await c1.post(
                    "/api/chat",
                    headers={"X-ARIS-Client-Token": t1["client_token"]},
                    json={"message": "Loopback private turn", "session_id": "loop-s1", "speak": True},
                )
                self.assertEqual(chat1.status_code, 200)
                audio_url = chat1.json()["audio_url"]

                # Anonymous client (no token) gets 401; second loopback client gets 403; owner gets 200
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as anon:
                    self.assertEqual((await anon.get(audio_url)).status_code, 401)
                self.assertEqual(
                    (await c2.get(audio_url, headers={"X-ARIS-Client-Token": t2["client_token"]})).status_code,
                    403,
                )
                self.assertEqual(
                    (await c1.get(audio_url, headers={"X-ARIS-Client-Token": t1["client_token"]})).status_code,
                    200,
                )
        finally:
            srv.should_exit = True
            await task
            bridge.shutdown()
            tmp.cleanup()
