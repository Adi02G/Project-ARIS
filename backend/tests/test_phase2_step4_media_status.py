"""Phase 2 Step 4 regression tests: Media Ownership, Status Minimization, and WS Event Isolation."""

import asyncio
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest

import httpx
import uvicorn
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agents.media_agent import MediaAgent
from backend.aris_bridge import ARISBridge
from backend.config import BackendConfig
from backend.server import create_app
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import SilentSoundManager, StateManager
from memory.memory_manager import MemoryManager
from memory.sqlite_memory import SQLiteMemoryStore
from tools.media_player import MockMediaPlayer
from tools.media_search import MockMediaSearch


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _FakeLLMManager:
    def __init__(self):
        self.text_model = "gemma3:1b"
        self.vision_model = "moondream"

    def chat_stream(self, messages, model=None):
        user_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user_text = msg.get("content", "")
                break
        yield {"message": {"content": f"Echo: {user_text}"}}

    def chat(self, messages, model=None, options=None):
        return "Summary reply"


async def _drain_ws(ws, timeout: float = 0.3, limit: int = 20):
    items = []
    for _ in range(limit):
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        except asyncio.TimeoutError:
            break
        items.append(json.loads(raw))
    return items


class TestStep4MediaAndStatusSecurity(unittest.IsolatedAsyncioTestCase):
    """Verifies media session ownership, /api/status minimization, and WS media/device isolation."""

    CLIENT_KEYS = json.dumps(
        {
            "s4-key-alice": {"client_id": "web-alice", "client_type": "web"},
            "s4-key-bob": {"client_id": "web-bob", "client_type": "web"},
            "s4-key-limited": {"client_id": "api-limited", "client_type": "api_client", "scopes": ["chat"]},
            "s4-key-sensor": {"client_id": "wroom-1", "client_type": "esp32_wroom"},
        }
    )
    DEVICE_KEYS = json.dumps(
        {
            "esp32-s3-1": "s4-dev-token-1",
            "esp32-s3-2": "s4-dev-token-2",
        }
    )

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step4_ms_", ignore_cleanup_errors=True)
        db_path = Path(self.tmp_dir.name) / "step4_ms.db"
        self.store = SQLiteMemoryStore(db_path=db_path)
        self.mem_mgr = MemoryManager(store=self.store)
        self.llm = _FakeLLMManager()
        self.media_agent = MediaAgent(media_search=MockMediaSearch(), media_player=MockMediaPlayer())
        self.state_mgr = StateManager(sound_manager=SilentSoundManager())
        self.orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=self.llm,
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(llm_manager=self.llm),
            media_agent=self.media_agent,
            memory_manager=self.mem_mgr,
            fact_extractor=None,
        )
        self.bridge = ARISBridge(orchestrator=self.orch, state_manager=self.state_mgr, request_timeout_seconds=10.0)
        self.port = _pick_free_port()
        cfg = BackendConfig(
            host="127.0.0.1",
            port=self.port,
            log_level="WARNING",
            client_keys=self.CLIENT_KEYS,
            device_keys=self.DEVICE_KEYS,
            allowed_device_ids=("esp32-s3-1", "esp32-s3-2"),
        )
        self.app = create_app(config=cfg, bridge=self.bridge, auto_initialize_bridge=False)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.server_task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await self.server_task
        self.bridge.shutdown()
        self.store.close()
        self.tmp_dir.cleanup()

    async def test_media_ownership_and_ws_isolation_across_clients(self):
        base_http = f"http://127.0.0.1:{self.port}"
        base_ws = f"ws://127.0.0.1:{self.port}"
        hdr_a = {"X-ARIS-API-Key": "s4-key-alice"}
        hdr_b = {"X-ARIS-API-Key": "s4-key-bob"}
        hdr_lim = {"X-ARIS-API-Key": "s4-key-limited"}
        hdr_dev1 = {"X-ARIS-Device-Token": "s4-dev-token-1"}

        async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
            t_a = (await client.post("/api/auth/ws-ticket", headers=hdr_a)).json()["ticket"]
            t_b = (await client.post("/api/auth/ws-ticket", headers=hdr_b)).json()["ticket"]

            async with websockets.connect(f"{base_ws}/ws/web?ticket={t_a}") as ws_a, \
                       websockets.connect(f"{base_ws}/ws/web?ticket={t_b}") as ws_b, \
                       websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1", additional_headers=hdr_dev1) as dev_ws:
                await _drain_ws(ws_a, 0.2)
                await _drain_ws(ws_b, 0.2)
                await _drain_ws(dev_ws, 0.2)

                # Unauthenticated and chat-only media requests rejected
                self.assertEqual((await client.get("/api/media/status")).status_code, 401)
                self.assertEqual((await client.post("/api/media/control", json={"action": "play", "query": "x"})).status_code, 401)
                self.assertEqual((await client.get("/api/media/status", headers=hdr_lim)).status_code, 403)
                self.assertEqual(
                    (await client.post("/api/media/control", headers=hdr_lim, json={"action": "play", "query": "x"})).status_code,
                    403,
                )
                # Invalid media action rejected (422)
                self.assertEqual(
                    (await client.post("/api/media/control", headers=hdr_a, json={"action": "eject"})).status_code,
                    422,
                )

                # 1. Alice starts playback via /api/chat -> Alice owns media session
                r_play_a = await client.post(
                    "/api/chat",
                    headers=hdr_a,
                    json={"message": "play Starboy", "source": "web", "speak": False},
                )
                self.assertEqual(r_play_a.status_code, 200)
                self.assertIn("Now playing Starboy", r_play_a.json()["response"])

                # Alice's WS receives media_update; Bob's WS and ESP32 WS receive ZERO media_update or track titles
                msgs_a = await _drain_ws(ws_a, 0.35)
                msgs_b = await _drain_ws(ws_b, 0.25)
                msgs_d = await _drain_ws(dev_ws, 0.25)
                media_a = [m for m in msgs_a if m.get("type") == "media_update"]
                self.assertEqual(len(media_a), 1)
                self.assertEqual(media_a[0]["state"], "PLAYING")
                self.assertEqual(media_a[0]["track"]["title"], "Starboy")
                self.assertEqual([m for m in msgs_b if m.get("type") == "media_update"], [])
                self.assertNotIn("Starboy", json.dumps(msgs_b))
                self.assertNotIn("Starboy", json.dumps(msgs_d))

                # 2. Bob CANNOT read Alice's track details via /api/media/status or /api/status
                st_a = (await client.get("/api/media/status", headers=hdr_a)).json()
                st_b = (await client.get("/api/media/status", headers=hdr_b)).json()
                self.assertEqual(st_a["state"], "PLAYING")
                self.assertEqual(st_a["track"]["title"], "Starboy")
                self.assertEqual(st_b["state"], "IDLE")
                self.assertIsNone(st_b["track"])

                status_b = (await client.get("/api/status", headers=hdr_b)).json()
                self.assertEqual(status_b["media"]["state"], "IDLE")
                self.assertIsNone(status_b["media"]["track"])
                self.assertEqual(status_b["aris_agent"]["media_state"], "IDLE")

                # 3. Bob CANNOT control Alice's playback (play, pause, resume, stop) via REST OR chat
                for act, q in (("pause", None), ("resume", None), ("stop", None), ("play", "Other Song")):
                    payload = {"action": act}
                    if q:
                        payload["query"] = q
                    r_hijack = await client.post("/api/media/control", headers=hdr_b, json=payload)
                    self.assertEqual(r_hijack.status_code, 403, f"Expected 403 for Bob action={act}")

                r_chat_hijack = await client.post(
                    "/api/chat",
                    headers=hdr_b,
                    json={"message": "stop the music", "source": "web", "speak": False},
                )
                self.assertEqual(r_chat_hijack.status_code, 403)

                # 4. Alice controls her own playback (pause, resume, stop) and WS routes only to Alice
                self.assertEqual(
                    (await client.post("/api/media/control", headers=hdr_a, json={"action": "pause"})).json()["state"],
                    "PAUSED",
                )
                self.assertEqual(
                    (await client.post("/api/media/control", headers=hdr_a, json={"action": "resume"})).json()["state"],
                    "PLAYING",
                )
                self.assertEqual(
                    (await client.post("/api/media/control", headers=hdr_a, json={"action": "stop"})).json()["state"],
                    "STOPPED",
                )
                msgs_a2 = await _drain_ws(ws_a, 0.3)
                msgs_b2 = await _drain_ws(ws_b, 0.25)
                self.assertTrue(any(m.get("type") == "media_update" and m.get("state") == "STOPPED" for m in msgs_a2))
                self.assertEqual([m for m in msgs_b2 if m.get("type") == "media_update"], [])

                # 5. Now that playback is stopped, Bob can start his own session cleanly
                r_bob_play = await client.post(
                    "/api/media/control",
                    headers=hdr_b,
                    json={"action": "play", "query": "Blinding Lights"},
                )
                self.assertEqual(r_bob_play.status_code, 200)
                self.assertEqual(r_bob_play.json()["state"], "PLAYING")
                # Alice now cannot stop Bob's session
                self.assertEqual(
                    (await client.post("/api/media/control", headers=hdr_a, json={"action": "stop"})).status_code,
                    403,
                )

    async def test_api_status_and_ws_device_status_minimization(self):
        base_http = f"http://127.0.0.1:{self.port}"
        base_ws = f"ws://127.0.0.1:{self.port}"
        hdr_a = {"X-ARIS-API-Key": "s4-key-alice"}
        hdr_lim = {"X-ARIS-API-Key": "s4-key-limited"}
        hdr_sensor = {"X-ARIS-API-Key": "s4-key-sensor"}
        hdr_dev1 = {"X-ARIS-Device-Token": "s4-dev-token-1"}
        hdr_dev2 = {"X-ARIS-Device-Token": "s4-dev-token-2"}

        async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
            t_a = (await client.post("/api/auth/ws-ticket", headers=hdr_a)).json()["ticket"]
            t_lim = (await client.post("/api/auth/ws-ticket", headers=hdr_lim)).json()["ticket"]

            async with websockets.connect(f"{base_ws}/ws/web?ticket={t_a}") as ws_a, \
                       websockets.connect(f"{base_ws}/ws/web?ticket={t_lim}") as ws_lim, \
                       websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1", additional_headers=hdr_dev1) as dev1, \
                       websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-2", additional_headers=hdr_dev2) as dev2:
                await dev1.send(json.dumps({"type": "heartbeat", "rssi": -52, "battery_pct": 91}))
                await dev2.send(json.dumps({"type": "heartbeat", "rssi": -64, "battery_pct": 77}))
                _ = await _drain_ws(dev1, 0.2)
                _ = await _drain_ws(dev2, 0.2)

                # Limited WS (no sensors:read) never receives device_id or device telemetry in device_status
                lim_events = await _drain_ws(ws_lim, 0.3)
                lim_dev_evts = [m for m in lim_events if m.get("type") == "device_status"]
                self.assertTrue(len(lim_dev_evts) >= 1)
                for evt in lim_dev_evts:
                    self.assertEqual(evt.get("devices"), [])
                    self.assertNotIn("device_id", evt)

                # Full web WS receives sanitized telemetry without internal timing fields
                a_events = await _drain_ws(ws_a, 0.3)
                a_dev_evts = [m for m in a_events if m.get("type") == "device_status" and m.get("devices")]
                self.assertTrue(len(a_dev_evts) >= 1)
                for d in a_dev_evts[-1]["devices"]:
                    self.assertNotIn("last_audio_event_at", d)
                    self.assertNotIn("last_heartbeat_at", d)
                    self.assertNotIn("connected_at", d)

                # Sensor-only wroom client blocked from /api/status (403); unauth blocked (401)
                self.assertEqual((await client.get("/api/status")).status_code, 401)
                self.assertEqual((await client.get("/api/status", headers=hdr_sensor)).status_code, 403)

                # Web client /api/status omits global client_ids and internal device timing telemetry
                st_a = (await client.get("/api/status", headers=hdr_a)).json()
                self.assertNotIn("client_ids", st_a["web_clients"])
                self.assertEqual(st_a["web_clients"]["connected_count"], 2)
                self.assertEqual(st_a["esp32_devices"]["connected_count"], 2)
                for d in st_a["esp32_devices"]["devices"]:
                    self.assertNotIn("last_audio_event_at", d)
                    self.assertNotIn("last_heartbeat_at", d)
                    self.assertNotIn("connected_at", d)
                    self.assertNotIn("last_state", d)

                # Restricted api-limited client gets empty devices list in /api/status
                st_lim = (await client.get("/api/status", headers=hdr_lim)).json()
                self.assertEqual(st_lim["esp32_devices"]["devices"], [])

                # Device 1 querying /api/status sees ONLY its own device entry, never esp32-s3-2
                st_dev1 = (await client.get("/api/status", headers=hdr_dev1)).json()
                dev_ids_seen = [d["device_id"] for d in st_dev1["esp32_devices"]["devices"]]
                self.assertEqual(dev_ids_seen, ["esp32-s3-1"])

                # Authorized ESP32 chat continues working normally
                await dev1.send(json.dumps({"type": "chat", "message": "Hello ESP32", "speak": False}))
                dev_msgs = await _drain_ws(dev1, 0.5)
                self.assertTrue(any(m.get("type") == "assistant_response" for m in dev_msgs))


if __name__ == "__main__":
    unittest.main()
