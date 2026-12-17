"""Phase 1 backend tests covering REST, WebSockets, bridge, expressions, and device handling."""

import asyncio
import json
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("MKL_DISABLE_FAST_MM", "1")
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from typing import Optional
import unittest
from unittest.mock import MagicMock

import httpx
import uvicorn
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agents.media_agent import MediaAgent
from backend.aris_bridge import ARISBridge, BridgeError, BridgeTimeoutError, BridgeUnavailableError
from backend.audio_service import AudioCache, AudioService, CachedAudio
from backend.config import BackendConfig, validate_network_binding
from tools.camera import MockCamera
from tools.media_player import MockMediaPlayer
from tools.media_search import MockMediaSearch
from backend.config import BackendConfig
from backend.connection_manager import ConnectionManager
from backend.device_manager import DeviceManager
from backend.expression_manager import Expression, ExpressionManager, SystemState
from backend.server import create_app
from core.intent_router import IntentRouter
from core.llm_manager import BaseLLMBackend, LLMManager
from core.orchestrator import Orchestrator
from core.state_manager import BotStates, SilentSoundManager, StateManager
from core.vision_models import VisionModelInterface
from agents.vision_agent import VisionAgent
from memory.memory_manager import MemoryManager
from memory.sqlite_memory import SQLiteMemoryStore


class _TestLLMBackend(BaseLLMBackend):
    """Test-only LLM backend stub (never used in production server code)."""

    def __init__(self, reply_text: str = "Hello! I am glad to assist you today.", delay_s: float = 0.0, fail: bool = False):
        self.reply_text = reply_text
        self.delay_s = delay_s
        self.fail = fail
        self.seen_messages = []

    def warm_up(self, model: str):
        return True

    def unload(self, model: str):
        return True

    def chat(self, model: str, messages: list, options: dict = None) -> str:
        if self.delay_s:
            import time
            time.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("Simulated LLM failure")
        self.seen_messages.append(messages)
        return self.reply_text

    def chat_stream(self, model: str, messages: list, options: dict = None):
        if self.delay_s:
            import time
            time.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("Simulated LLM streaming failure")
        self.seen_messages.append(messages)
        mid = max(1, len(self.reply_text) // 2)
        yield {"message": {"content": self.reply_text[:mid]}}
        yield {"message": {"content": self.reply_text[mid:]}}


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _build_test_bridge(
    tmp_dir: str,
    reply_text: str = "Hello! I am glad to help you.",
    delay_s: float = 0.0,
    fail: bool = False,
    request_timeout: float = 10.0,
    media_agent: MediaAgent = None,
    vision_agent: VisionAgent = None,
) -> tuple[ARISBridge, SQLiteMemoryStore]:
    db_path = os.path.join(tmp_dir, "aris_phase1_test.db")
    store = SQLiteMemoryStore(db_path=db_path)
    mem_mgr = MemoryManager(store=store)
    state_mgr = StateManager(sound_manager=SilentSoundManager())
    llm_mgr = LLMManager(backend=_TestLLMBackend(reply_text=reply_text, delay_s=delay_s, fail=fail))
    router = IntentRouter(llm_manager=llm_mgr)
    orch = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt="You are ARIS.",
        intent_router=router,
        vision_agent=vision_agent,
        media_agent=media_agent,
        memory_manager=mem_mgr,
        chat_memory=True,
    )
    bridge = ARISBridge(
        expression_manager=ExpressionManager(),
        request_timeout_seconds=request_timeout,
        orchestrator=orch,
        state_manager=state_mgr,
    )
    return bridge, store


class TestBackendConfigAndExpressions(unittest.TestCase):
    """Tests for configuration loading and lightweight expression selection."""

    def test_config_from_env_and_secret_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "ARIS_BACKEND_HOST=127.0.0.1\n"
                "ARIS_BACKEND_PORT=8123\n"
                "ARIS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:5173\n"
                "ARIS_API_KEY=super-secret-do-not-leak\n",
                encoding="utf-8",
            )
            old_env = os.environ.copy()
            try:
                for k in ("ARIS_BACKEND_HOST", "ARIS_BACKEND_PORT", "ARIS_ALLOW_LAN", "ARIS_ALLOWED_ORIGINS", "ARIS_API_KEY"):
                    os.environ.pop(k, None)
                cfg = BackendConfig.from_env(env_file=env_path)
                self.assertEqual(cfg.host, "127.0.0.1")
                self.assertFalse(cfg.allow_lan)
                self.assertEqual(cfg.port, 8123)
                self.assertEqual(cfg.allowed_origins, ["http://localhost:3000", "http://127.0.0.1:5173"])
                self.assertEqual(cfg.api_key, "super-secret-do-not-leak")
                self.assertNotIn("super-secret-do-not-leak", repr(cfg))
            finally:
                os.environ.clear()
                os.environ.update(old_env)

    def test_secure_network_binding_defaults_and_lan_guards(self):
        # Default BackendConfig must bind safely to loopback with LAN disabled
        default_cfg = BackendConfig()
        self.assertEqual(default_cfg.host, "127.0.0.1")
        self.assertFalse(default_cfg.allow_lan)
        validate_network_binding("127.0.0.1", False, None)
        validate_network_binding("localhost", False, None)
        validate_network_binding("::1", False, None)

        # Non-loopback host without allow_lan must be refused even with an API key
        with self.assertRaises(ValueError):
            validate_network_binding("0.0.0.0", False, "some-key")
        with self.assertRaises(ValueError):
            create_app(config=BackendConfig(host="0.0.0.0", allow_lan=False, api_key="some-key"), auto_initialize_bridge=False)

        # Non-loopback or allow_lan=True without API key must be refused
        with self.assertRaises(ValueError):
            validate_network_binding("0.0.0.0", True, None)
        with self.assertRaises(ValueError):
            validate_network_binding("127.0.0.1", True, "")
        with self.assertRaises(ValueError):
            create_app(config=BackendConfig(host="0.0.0.0", allow_lan=True, api_key=None), auto_initialize_bridge=False)

        # Explicit allow_lan=True + non-empty API key succeeds
        validate_network_binding("0.0.0.0", True, "strong-lan-secret")
        app = create_app(
            config=BackendConfig(host="0.0.0.0", allow_lan=True, api_key="strong-lan-secret"),
            auto_initialize_bridge=False,
        )
        self.assertIsNotNone(app)

    def test_server_cli_refuses_insecure_lan_startup(self):
        env = os.environ.copy()
        env["ARIS_BACKEND_HOST"] = "0.0.0.0"
        env.pop("ARIS_ALLOW_LAN", None)
        env["ARIS_API_KEY"] = ""
        env["ARIS_CLIENT_KEYS"] = ""
        env["ARIS_DEVICE_KEYS"] = ""

        proc1 = subprocess.run(
            [sys.executable, "-m", "backend.server"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(proc1.returncode, 0)
        self.assertIn("ARIS_ALLOW_LAN=true", proc1.stderr + proc1.stdout)

        env["ARIS_ALLOW_LAN"] = "true"
        proc2 = subprocess.run(
            [sys.executable, "-m", "backend.server"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(proc2.returncode, 0)
        self.assertIn("ARIS_API_KEY", proc2.stderr + proc2.stdout)

    def test_expression_manager_all_states_and_expressions(self):
        em = ExpressionManager()
        self.assertEqual(em.select_expression(SystemState.IDLE), Expression.NEUTRAL)
        self.assertEqual(em.select_expression(SystemState.IDLE, context={"sleeping": True}), Expression.SLEEPING)
        self.assertEqual(em.select_expression(SystemState.LISTENING), Expression.LISTENING)
        self.assertEqual(em.select_expression(SystemState.THINKING), Expression.THINKING)
        self.assertEqual(em.select_expression(BotStates.SEARCHING), Expression.THINKING)
        self.assertEqual(em.select_expression(SystemState.SPEAKING), Expression.SPEAKING)
        self.assertEqual(em.select_expression(SystemState.ERROR), Expression.ERROR)
        self.assertEqual(em.select_expression(SystemState.IDLE, "Hello! Glad to assist you."), Expression.HAPPY)
        self.assertEqual(em.select_expression(SystemState.IDLE, "Sorry, I cannot complete that."), Expression.SAD)
        self.assertEqual(em.select_expression(SystemState.IDLE, "I am not sure about that?"), Expression.CONFUSED)
        self.assertEqual(em.select_expression(SystemState.IDLE, "Wow! That is amazing!"), Expression.SURPRISED)


class TestConnectionAndDeviceManagers(unittest.IsolatedAsyncioTestCase):
    """Tests for ConnectionManager fault isolation and DeviceManager lifecycle."""

    async def test_dead_client_does_not_interrupt_healthy_clients(self):
        cm = ConnectionManager(send_timeout_seconds=1.0)
        bad_ws = MagicMock()
        good_ws = MagicMock()

        async def _accept():
            return None

        async def _fail_send(_payload):
            raise ConnectionError("Broken pipe")

        received = []

        async def _ok_send(payload):
            received.append(payload)

        bad_ws.accept = _accept
        bad_ws.send_json = _fail_send
        good_ws.accept = _accept
        good_ws.send_json = _ok_send

        bad_id = await cm.connect_web(bad_ws, client_id="bad-web")
        good_id = await cm.connect_web(good_ws, client_id="good-web")

        sent = await cm.broadcast_web({"type": "state_update", "state": "THINKING"})
        self.assertEqual(sent, 1)
        self.assertEqual(len(received), 1)
        ids = await cm.get_web_client_ids()
        self.assertNotIn(bad_id, ids)
        self.assertIn(good_id, ids)

    async def test_device_manager_reconnection_and_commands(self):
        cm = ConnectionManager(send_timeout_seconds=1.0)
        dm = DeviceManager(connection_manager=cm)
        dev_ws = MagicMock()
        dev_messages = []

        async def _accept():
            return None

        async def _send(payload):
            dev_messages.append(payload)

        dev_ws.accept = _accept
        dev_ws.send_json = _send

        await cm.connect_device(dev_ws, device_id="esp32-s3-1")
        rec1 = dm.register_device("esp32-s3-1", {"firmware_version": "0.1.0"})
        self.assertTrue(rec1.connected)
        self.assertEqual(rec1.reconnect_count, 0)

        dm.record_heartbeat("esp32-s3-1", {"rssi": -58, "battery_pct": 92})
        ack = dm.handle_audio_event("esp32-s3-1", {"event": "ptt_start"})
        self.assertTrue(ack["accepted"])

        sent_expr = await dm.send_expression_update("happy", "IDLE", device_id="esp32-s3-1")
        sent_audio = await dm.send_audio_command("play_url", "http://example.local/out.wav", device_id="esp32-s3-1")
        self.assertEqual(sent_expr, 1)
        self.assertEqual(sent_audio, 1)
        self.assertEqual(dev_messages[0]["type"], "oled_expression")
        self.assertEqual(dev_messages[0]["expression"], "happy")
        self.assertEqual(dev_messages[1]["type"], "audio_command")

        await cm.disconnect_device("esp32-s3-1", websocket=dev_ws)
        dm.mark_disconnected("esp32-s3-1")
        rec2 = dm.register_device("esp32-s3-1")
        self.assertTrue(rec2.connected)
        self.assertEqual(rec2.reconnect_count, 1)


class TestRestApiAndBridge(unittest.IsolatedAsyncioTestCase):
    """Tests for REST endpoints, real Orchestrator/Memory integration, and error handling."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_backend_test_")
        self.bridge, self.store = _build_test_bridge(self.tmp_dir.name)
        self.app = create_app(
            config=BackendConfig(host="127.0.0.1", port=8000, api_key=None),
            bridge=self.bridge,
            auto_initialize_bridge=False,
        )

    async def asyncTearDown(self):
        self.bridge.shutdown()
        self.tmp_dir.cleanup()

    async def test_health_status_and_chat_with_memory_persistence(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_health = await client.get("/api/health")
            self.assertEqual(r_health.status_code, 200)
            self.assertEqual(r_health.json()["status"], "ok")
            self.assertTrue(r_health.json()["agent_initialized"])

            r_status = await client.get("/api/status")
            self.assertEqual(r_status.status_code, 200)
            status_body = r_status.json()
            self.assertEqual(status_body["backend_status"], "running")
            self.assertTrue(status_body["aris_agent"]["initialized"])
            self.assertEqual(status_body["interaction_state"]["state"], "IDLE")

            r_chat = await client.post("/api/chat", json={"message": "Hello ARIS", "source": "web"})
            self.assertEqual(r_chat.status_code, 200)
            chat_body = r_chat.json()
            self.assertEqual(chat_body["status"], "success")
            self.assertEqual(chat_body["user_message"], "Hello ARIS")
            self.assertIn("glad to help", chat_body["response"])
            self.assertEqual(chat_body["state"], "IDLE")
            self.assertEqual(chat_body["expression"], "happy")
            self.assertIsNotNone(chat_body["conversation_id"])

            # Verify turn was persisted into SQLiteMemoryStore
            turns = self.store.get_recent_conversation(limit=5, session_id=chat_body["session_id"])
            self.assertEqual(len(turns), 1)
            self.assertEqual(turns[0].user_message, "Hello ARIS")

    async def test_error_handling_validation_unavailable_timeout_and_auth(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Blank message -> 422
            r_blank = await client.post("/api/chat", json={"message": "   ", "source": "web"})
            self.assertEqual(r_blank.status_code, 422)

        # Uninitialized bridge -> 503
        uninit_bridge = ARISBridge()
        app_uninit = create_app(
            config=BackendConfig(host="127.0.0.1", port=8000),
            bridge=uninit_bridge,
            auto_initialize_bridge=False,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_uninit), base_url="http://testserver"
        ) as client:
            r_503 = await client.post("/api/chat", json={"message": "Hello", "source": "web"})
            self.assertEqual(r_503.status_code, 503)

        # Timeout -> 504
        slow_bridge, _ = _build_test_bridge(self.tmp_dir.name + "_slow", delay_s=0.15, request_timeout=0.05)
        try:
            app_slow = create_app(
                config=BackendConfig(host="127.0.0.1", port=8000, request_timeout_seconds=0.05),
                bridge=slow_bridge,
                auto_initialize_bridge=False,
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_slow), base_url="http://testserver"
            ) as client:
                r_504 = await client.post("/api/chat", json={"message": "Hello", "source": "web"})
                self.assertEqual(r_504.status_code, 504)
            await asyncio.sleep(0.2)
        finally:
            slow_bridge.shutdown()

        # Optional API key protection -> 401 when missing, /api/health exempt
        app_auth = create_app(
            config=BackendConfig(host="127.0.0.1", port=8000, api_key="secret-phase1-key"),
            bridge=self.bridge,
            auto_initialize_bridge=False,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_auth), base_url="http://testserver"
        ) as client:
            self.assertEqual((await client.get("/api/health")).status_code, 200)
            r_unauth = await client.get("/api/status")
            self.assertEqual(r_unauth.status_code, 401)
            self.assertNotIn("secret-phase1-key", r_unauth.text)
            r_auth = await client.get("/api/status", headers={"X-ARIS-API-Key": "secret-phase1-key"})
            self.assertEqual(r_auth.status_code, 200)


class TestLiveUvicornAndWebSockets(unittest.IsolatedAsyncioTestCase):
    """Live ASGI server startup + real WebSocket /ws/web and /ws/device tests."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_ws_test_")
        self.bridge, _ = _build_test_bridge(
            self.tmp_dir.name,
            reply_text="Hello! I am glad to assist you.",
        )
        self.port = _pick_free_port()
        cfg = BackendConfig(host="127.0.0.1", port=self.port, log_level="WARNING")
        self.app = create_app(config=cfg, bridge=self.bridge, auto_initialize_bridge=False)
        uv_cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(uv_cfg)
        self.server_task = asyncio.create_task(self.server.serve())
        for _ in range(50):
            if self.server.started:
                break
            await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await self.server_task
        self.bridge.shutdown()
        self.tmp_dir.cleanup()

    async def test_websocket_web_device_chat_expressions_and_reconnect(self):
        base_http = f"http://127.0.0.1:{self.port}"
        base_ws = f"ws://127.0.0.1:{self.port}"

        async with websockets.connect(f"{base_ws}/ws/web?client_id=web-1") as web_ws:
            init_state = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
            init_dev = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
            self.assertEqual(init_state["type"], "state_update")
            self.assertEqual(init_dev["type"], "device_status")
            self.assertFalse(init_dev["connected"])

            # Connect ESP32 device
            async with websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1") as dev_ws:
                # Web client receives device_status connected=True
                dev_status_msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
                self.assertEqual(dev_status_msg["type"], "device_status")
                self.assertTrue(dev_status_msg["connected"])
                self.assertEqual(dev_status_msg["device_id"], "esp32-s3-1")

                # Device receives initial oled_expression
                init_oled = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                self.assertEqual(init_oled["type"], "oled_expression")

                # Heartbeat & audio event stub
                await dev_ws.send(json.dumps({"type": "heartbeat", "rssi": -61, "battery_pct": 88}))
                hb_ack = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                self.assertEqual(hb_ack["type"], "heartbeat_ack")

                await dev_ws.send(json.dumps({"type": "audio_event", "event": "wake_word"}))
                audio_ack = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                self.assertEqual(audio_ack["type"], "audio_event_ack")

                # Check /api/status while both connected
                async with httpx.AsyncClient(base_url=base_http) as client:
                    st = (await client.get("/api/status")).json()
                    self.assertEqual(st["web_clients"]["connected_count"], 1)
                    self.assertEqual(st["esp32_devices"]["connected_count"], 1)

                # Invalid JSON returns error without breaking socket
                await web_ws.send("{not-valid-json")
                err_msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
                self.assertEqual(err_msg["type"], "error")
                self.assertEqual(err_msg["code"], "invalid_json")

                # Web client sends chat -> receives state updates + assistant_response, device receives oled_expression
                await web_ws.send(json.dumps({"type": "chat", "message": "Hello ARIS", "source": "web"}))

                web_events = []
                for _ in range(10):
                    msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
                    web_events.append(msg)
                    if msg.get("type") == "assistant_response":
                        break
                types = [e["type"] for e in web_events]
                self.assertIn("state_update", types)
                self.assertIn("assistant_response", types)
                final_resp = [e for e in web_events if e["type"] == "assistant_response"][-1]
                self.assertEqual(final_resp["expression"], "happy")
                self.assertIn("glad to assist", final_resp["message"])

                dev_events = []
                for _ in range(10):
                    dmsg = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=5.0))
                    dev_events.append(dmsg)
                    if dmsg.get("type") == "oled_expression":
                        break
                self.assertTrue(any(e["type"] == "oled_expression" and e["expression"] == "happy" for e in dev_events))

            # Device disconnected -> web client receives device_status connected=False
            disc_msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
            self.assertEqual(disc_msg["type"], "device_status")
            self.assertFalse(disc_msg["connected"])

            # Reconnect device
            async with websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1") as dev_ws2:
                reconn_msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
                self.assertEqual(reconn_msg["type"], "device_status")
                self.assertTrue(reconn_msg["connected"])
                self.assertEqual(reconn_msg["reconnect_count"], 1)
                init_oled2 = json.loads(await asyncio.wait_for(dev_ws2.recv(), timeout=3.0))
                self.assertEqual(init_oled2["type"], "oled_expression")


class TestWebUIMediaPlaybackIntegration(unittest.IsolatedAsyncioTestCase):
    """Tests Web UI / ARISBridge media playback routing and REST/WS transport controls."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.media_agent = MediaAgent(media_search=MockMediaSearch(), media_player=MockMediaPlayer())
        self.bridge, self.store = _build_test_bridge(self.tmp_dir.name, media_agent=self.media_agent)
        self.port = _pick_free_port()
        cfg = BackendConfig(host="127.0.0.1", port=self.port, log_level="WARNING")
        app = create_app(config=cfg, bridge=self.bridge, auto_initialize_bridge=False)
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        self.server_task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await self.server_task
        self.bridge.shutdown()
        self.tmp_dir.cleanup()

    async def test_play_chat_and_media_controls(self):
        base_http = f"http://127.0.0.1:{self.port}"
        base_ws = f"ws://127.0.0.1:{self.port}"

        async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
            t_resp = await client.post("/api/auth/ws-ticket")
            self.assertEqual(t_resp.status_code, 200)
            ticket_info = t_resp.json()
            client_hdr = {"X-ARIS-Client-Token": ticket_info["client_token"]}

            async with websockets.connect(f"{base_ws}/ws/web?ticket={ticket_info['ticket']}") as web_ws:
                _ = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
                _ = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))

                r_init = await client.get("/api/media/status", headers=client_hdr)
                self.assertEqual(r_init.status_code, 200)
                self.assertTrue(r_init.json()["enabled"])
                self.assertEqual(r_init.json()["state"], "IDLE")

                r_chat = await client.post(
                    "/api/chat",
                    headers=client_hdr,
                    json={"message": "play Starboy", "source": "web", "speak": False},
                )
                self.assertEqual(r_chat.status_code, 200)
                self.assertIn("Now playing Starboy", r_chat.json()["response"])

                # Verify Web UI owner receives synchronized media_update via WebSocket
                got_media_ws = False
                for _ in range(10):
                    wmsg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=3.0))
                    if wmsg.get("type") == "media_update" and wmsg.get("state") == "PLAYING":
                        got_media_ws = True
                        break
                self.assertTrue(got_media_ws)

                r_st = await client.get("/api/media/status", headers=client_hdr)
                self.assertEqual(r_st.status_code, 200)
                self.assertEqual(r_st.json()["state"], "PLAYING")
                self.assertEqual(r_st.json()["track"]["title"], "Starboy")

                r_pause = await client.post("/api/media/control", headers=client_hdr, json={"action": "pause"})
                self.assertEqual(r_pause.status_code, 200)
                self.assertEqual(r_pause.json()["state"], "PAUSED")

                r_resume = await client.post("/api/media/control", headers=client_hdr, json={"action": "resume"})
                self.assertEqual(r_resume.status_code, 200)
                self.assertEqual(r_resume.json()["state"], "PLAYING")

                r_stop = await client.post("/api/media/control", headers=client_hdr, json={"action": "stop"})
                self.assertEqual(r_stop.status_code, 200)
                self.assertEqual(r_stop.json()["state"], "STOPPED")
                self.assertIsNone(r_stop.json()["track"])


class _TestVisionBackend(VisionModelInterface):
    """Test-only VisionModel backend stub for Web UI / VisionAgent integration."""

    def is_available(self) -> bool:
        return True

    def analyze_image(self, image_path: str, prompt: str) -> str:
        return f"I see a test scene for prompt: {prompt}"


class TestWebUIVisionIntegration(unittest.IsolatedAsyncioTestCase):
    """Tests VisionAgent wiring in ARISBridge, /api/vision/analyze upload, and chat capture."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.vision_agent = VisionAgent(camera=MockCamera(), vision_model=_TestVisionBackend())
        self.bridge, self.store = _build_test_bridge(self.tmp_dir.name, vision_agent=self.vision_agent)
        self.port = _pick_free_port()
        cfg = BackendConfig(host="127.0.0.1", port=self.port, log_level="WARNING")
        app = create_app(config=cfg, bridge=self.bridge, auto_initialize_bridge=False)
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        self.server_task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await self.server_task
        self.bridge.shutdown()
        self.tmp_dir.cleanup()

    async def test_vision_upload_validation_and_camera_chat(self):
        base_http = f"http://127.0.0.1:{self.port}"
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?"
            b"\x00\x05\xfe\x02\xfe\xdc\xccY\xe7\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
            st = (await client.get("/api/status")).json()
            self.assertTrue(st["aris_agent"]["vision_enabled"])

            bad = await client.post(
                "/api/vision/analyze",
                files={"file": ("bad.png", b"not-an-image", "image/png")},
                data={"prompt": "Describe", "speak": "false"},
            )
            self.assertEqual(bad.status_code, 415)

            ok = await client.post(
                "/api/vision/analyze",
                files={"file": ("snap.png", png_bytes, "image/png")},
                data={"prompt": "Describe this frame", "source": "web", "speak": "false"},
            )
            self.assertEqual(ok.status_code, 200)
            self.assertIn("test scene", ok.json()["response"])

            cam_chat = await client.post(
                "/api/chat",
                json={"message": "what can u see", "source": "web", "speak": False},
            )
            self.assertEqual(cam_chat.status_code, 200)
            self.assertIn("test scene", cam_chat.json()["response"])


class _TestAudioService:
    """Test-only AudioService stub returning deterministic transcript and cached WAV."""

    def __init__(self, transcript: str = "hello aris from audio"):
        self.ready = True
        self.transcript = transcript
        self._cache = AudioCache()

    async def transcribe_file(self, _path: str) -> str:
        return self.transcript

    async def synthesize_to_cache(
        self,
        _text: str,
        owner_client_id: str = "",
        session_id: Optional[str] = None,
    ) -> CachedAudio:
        # Minimal valid 44-byte RIFF/WAVE header + 2 bytes PCM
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
    def is_owner(cached: CachedAudio, client_id: Optional[str]) -> bool:
        return AudioService.is_owner(cached, client_id)


async def _drain_ws_messages(ws, idle_timeout: float = 0.25, max_items: int = 30):
    items = []
    for _ in range(max_items):
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=idle_timeout)
        except asyncio.TimeoutError:
            break
        items.append(json.loads(raw))
    return items


class TestPrivateChatAndAudioRouting(unittest.IsolatedAsyncioTestCase):
    """Phase 1 Step 2 tests: private chat/audio routing, public state sync, and browser sessions."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step2_privacy_")
        self.bridge, self.store = _build_test_bridge(self.tmp_dir.name)
        self.audio_svc = _TestAudioService(transcript="check my private notes")
        self.port = _pick_free_port()
        cfg = BackendConfig(
            host="127.0.0.1",
            port=self.port,
            log_level="WARNING",
            client_keys=json.dumps(
                {
                    "step2-key-web-a": {"client_id": "web-A", "client_type": "web"},
                    "step2-key-web-b": {"client_id": "web-B", "client_type": "web"},
                }
            ),
            device_keys=json.dumps(
                {
                    "esp32-s3-1": "step2-dev-token-1",
                    "esp32-s3-2": "step2-dev-token-2",
                }
            ),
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

    async def test_client_isolation_for_ws_rest_and_audio_urls(self):
        base_http = f"http://127.0.0.1:{self.port}"
        base_ws = f"ws://127.0.0.1:{self.port}"

        async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as ticket_client:
            t_a = (await ticket_client.post("/api/auth/ws-ticket", headers={"X-ARIS-API-Key": "step2-key-web-a"})).json()["ticket"]
            t_b = (await ticket_client.post("/api/auth/ws-ticket", headers={"X-ARIS-API-Key": "step2-key-web-b"})).json()["ticket"]

        async with (
            websockets.connect(f"{base_ws}/ws/web?ticket={t_a}") as ws_a,
            websockets.connect(f"{base_ws}/ws/web?ticket={t_b}") as ws_b,
            websockets.connect(
                f"{base_ws}/ws/device?device_id=esp32-s3-1",
                additional_headers={"X-ARIS-Device-Token": "step2-dev-token-1"},
            ) as dev_1,
            websockets.connect(
                f"{base_ws}/ws/device?device_id=esp32-s3-2",
                additional_headers={"X-ARIS-Device-Token": "step2-dev-token-2"},
            ) as dev_2,
        ):
            await _drain_ws_messages(ws_a)
            await _drain_ws_messages(ws_b)
            await _drain_ws_messages(dev_1)
            await _drain_ws_messages(dev_2)

            # 1 & 2. Client A sends WS chat -> only Client A gets assistant_response & audio_url;
            # Client B and ESP32s get only public state/expression events.
            await ws_a.send(
                json.dumps(
                    {
                        "type": "chat",
                        "message": "Client A private secret alpha",
                        "source": "web",
                        "session_id": "sess-a",
                        "speak": True,
                    }
                )
            )
            msgs_a = await _drain_ws_messages(ws_a, idle_timeout=0.5)
            msgs_b = await _drain_ws_messages(ws_b, idle_timeout=0.35)
            msgs_d1 = await _drain_ws_messages(dev_1, idle_timeout=0.35)
            msgs_d2 = await _drain_ws_messages(dev_2, idle_timeout=0.35)

            resp_a = [m for m in msgs_a if m.get("type") == "assistant_response"]
            self.assertEqual(len(resp_a), 1)
            self.assertEqual(resp_a[0]["user_message"], "Client A private secret alpha")
            self.assertEqual(resp_a[0]["session_id"], "sess-a")
            self.assertIsNotNone(resp_a[0]["audio_url"])

            self.assertEqual([m for m in msgs_b if m.get("type") == "assistant_response"], [])
            self.assertNotIn("Client A private secret alpha", json.dumps(msgs_b))
            self.assertNotIn(resp_a[0]["audio_url"], json.dumps(msgs_b))
            self.assertTrue(any(m.get("type") == "state_update" for m in msgs_b))

            for dmsgs in (msgs_d1, msgs_d2):
                self.assertEqual([m for m in dmsgs if m.get("type") == "assistant_response"], [])
                self.assertEqual([m for m in dmsgs if m.get("type") == "audio_command"], [])
                self.assertTrue(any(m.get("type") == "oled_expression" for m in dmsgs))

            # 3. Client B sends WS chat -> only Client B gets its response; Client A does not.
            await ws_b.send(
                json.dumps(
                    {
                        "type": "chat",
                        "message": "Client B private secret beta",
                        "source": "web",
                        "session_id": "sess-b",
                        "speak": True,
                    }
                )
            )
            msgs_a2 = await _drain_ws_messages(ws_a, idle_timeout=0.35)
            msgs_b2 = await _drain_ws_messages(ws_b, idle_timeout=0.5)

            resp_b = [m for m in msgs_b2 if m.get("type") == "assistant_response"]
            self.assertEqual(len(resp_b), 1)
            self.assertEqual(resp_b[0]["user_message"], "Client B private secret beta")
            self.assertEqual([m for m in msgs_a2 if m.get("type") == "assistant_response"], [])
            self.assertNotIn("Client B private secret beta", json.dumps(msgs_a2))
            self.assertNotIn(resp_b[0]["audio_url"], json.dumps(msgs_a2))

            # 4 & 8. REST /api/chat and web /api/audio/turn do not broadcast private data;
            # ESP32 /api/audio/turn routes audio_command ONLY to target device_id.
            wav_bytes = (
                b"RIFF\x26\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
                b"\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00"
                b"\x02\x00\x10\x00data\x02\x00\x00\x00\x00\x00"
            )
            async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
                r_rest = await client.post(
                    "/api/chat",
                    headers={"X-ARIS-API-Key": "step2-key-web-a"},
                    json={"message": "HTTP secret gamma", "source": "web", "session_id": "sess-rest", "speak": True},
                )
                self.assertEqual(r_rest.status_code, 200)
                rest_audio_url = r_rest.json()["audio_url"]
                self.assertIsNotNone(rest_audio_url)

                msgs_a3 = await _drain_ws_messages(ws_a, idle_timeout=0.35)
                msgs_b3 = await _drain_ws_messages(ws_b, idle_timeout=0.35)
                msgs_d1_rest = await _drain_ws_messages(dev_1, idle_timeout=0.35)
                self.assertEqual([m for m in msgs_a3 if m.get("type") == "assistant_response"], [])
                self.assertEqual([m for m in msgs_b3 if m.get("type") == "assistant_response"], [])
                self.assertNotIn("HTTP secret gamma", json.dumps(msgs_a3 + msgs_b3))
                self.assertEqual([m for m in msgs_d1_rest if m.get("type") == "audio_command"], [])

                r_esp = await client.post(
                    "/api/audio/turn",
                    headers={"X-ARIS-Device-Token": "step2-dev-token-1"},
                    files={"file": ("esp32_mic.wav", wav_bytes, "audio/wav")},
                    data={"source": "esp32", "client_id": "esp32-s3-1", "session_id": "sess-esp1", "speak": "true"},
                )
                self.assertEqual(r_esp.status_code, 200)
                esp_audio_url = r_esp.json()["audio_url"]
                self.assertIsNotNone(esp_audio_url)

                msgs_a4 = await _drain_ws_messages(ws_a, idle_timeout=0.35)
                msgs_d1_esp = await _drain_ws_messages(dev_1, idle_timeout=0.5)
                msgs_d2_esp = await _drain_ws_messages(dev_2, idle_timeout=0.35)

                self.assertEqual([m for m in msgs_a4 if m.get("type") == "assistant_response"], [])
                self.assertNotIn(esp_audio_url, json.dumps(msgs_a4))
                self.assertTrue(
                    any(m.get("type") == "audio_command" and m.get("audio_url") == esp_audio_url for m in msgs_d1_esp)
                )
                self.assertEqual([m for m in msgs_d2_esp if m.get("type") == "audio_command"], [])
                self.assertEqual([m for m in msgs_d2_esp if m.get("type") == "assistant_response"], [])

                # Empty audio fallback must also not broadcast to unrelated browsers or devices
                self.audio_svc.transcript = ""
                r_empty = await client.post(
                    "/api/audio/turn",
                    headers={"X-ARIS-API-Key": "step2-key-web-a"},
                    files={"file": ("silent.wav", wav_bytes, "audio/wav")},
                    data={"source": "web", "session_id": "sess-empty", "speak": "true"},
                )
                self.assertEqual(r_empty.status_code, 200)
                self.assertEqual(r_empty.json()["status"], "empty_audio")
                msgs_a5 = await _drain_ws_messages(ws_a, idle_timeout=0.35)
                msgs_d1_empty = await _drain_ws_messages(dev_1, idle_timeout=0.35)
                self.assertEqual([m for m in msgs_a5 if m.get("type") == "assistant_response"], [])
                self.assertEqual([m for m in msgs_d1_empty if m.get("type") == "audio_command"], [])

            # 5. Scrubbed public state_update must not leak private orchestrator status strings
            await self.bridge._on_state_change("THINKING", "thinking", "Searching for: my secret medical query")
            scrubbed_msgs = await _drain_ws_messages(ws_b, idle_timeout=0.35)
            state_msgs = [m for m in scrubbed_msgs if m.get("type") == "state_update"]
            self.assertTrue(len(state_msgs) >= 1)
            self.assertNotIn("secret medical query", json.dumps(state_msgs))
            self.assertEqual(state_msgs[-1]["message"], "Thinking...")

    def test_frontend_session_id_is_random_and_persists_per_browser(self):
        app_js = (REPO_ROOT / "backend" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("aris:shared", app_js)
        self.assertIn("sessionStorage", app_js)
        self.assertIn("crypto", app_js)
        self.assertNotIn("if (!ws || ws.readyState !== WebSocket.OPEN) {\n        if (data.transcript)", app_js)

        node_path = subprocess.run(["where", "node"], capture_output=True, text=True)
        if node_path.returncode == 0:
            # Execute the extracted session/ID logic in Node under two isolated browser contexts
            harness = r"""
const fs = require('fs');
const vm = require('vm');
const crypto = require('crypto');

const src = fs.readFileSync(process.argv[1], 'utf8');
const match = src.match(/\(\(\) => \{([\s\S]*?)const backendBadge =/);
if (!match) throw new Error('Could not locate ID initialization block in app.js');

function runSession(storageMap) {
  const ctx = {
    window: {
      crypto: {
        randomUUID: () => crypto.randomUUID(),
        getRandomValues: (arr) => crypto.randomFillSync(arr),
      },
      sessionStorage: {
        getItem: (k) => (Object.prototype.hasOwnProperty.call(storageMap, k) ? storageMap[k] : null),
        setItem: (k, v) => { storageMap[k] = String(v); },
      },
    },
  };
  const code = `(() => { ${match[1]} return { clientId, sessionId }; })()`;
  return vm.runInNewContext(code, ctx);
}

const storageA = {};
const tabA1 = runSession(storageA);
const tabA1_refresh = runSession(storageA);
const storageB = {};
const tabB1 = runSession(storageB);

console.log(JSON.stringify({ tabA1, tabA1_refresh, tabB1 }));
"""
            res = subprocess.run(
                ["node", "-e", harness, str(REPO_ROOT / "backend" / "static" / "app.js")],
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(res.stdout.strip())
            self.assertEqual(data["tabA1"]["sessionId"], data["tabA1_refresh"]["sessionId"])
            self.assertNotEqual(data["tabA1"]["sessionId"], data["tabB1"]["sessionId"])
            self.assertNotEqual(data["tabA1"]["clientId"], data["tabB1"]["clientId"])
            self.assertTrue(len(data["tabA1"]["sessionId"]) >= 20)


if __name__ == "__main__":
    unittest.main()
