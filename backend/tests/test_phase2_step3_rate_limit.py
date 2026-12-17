"""Phase 2 Step 3 regression tests: Rate Limiting, Payload Bounds, Input Validation, and Safe 500 Errors."""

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

from backend.aris_bridge import ARISBridge
from backend.config import BackendConfig
from backend.rate_limiter import SlidingWindowRateLimiter
from backend.server import create_app
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from core.state_manager import SilentSoundManager, StateManager
from memory.memory_manager import MemoryManager
from memory.sqlite_memory import SQLiteMemoryStore


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _FakeLLMManager:
    def __init__(self, fail_with=None):
        self.text_model = "gemma3:1b"
        self.vision_model = "moondream"
        self.fail_with = fail_with

    def chat_stream(self, messages, model=None):
        if self.fail_with is not None:
            raise self.fail_with
        user_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user_text = msg.get("content", "")
                break
        yield {"message": {"content": f"Echo: {user_text}"}}

    def chat(self, messages, model=None, options=None):
        if self.fail_with is not None:
            raise self.fail_with
        return "Summary reply"


def _build_bridge(tmp_dir: str, fail_with=None):
    db_path = Path(tmp_dir) / "step3_rl.db"
    store = SQLiteMemoryStore(db_path=db_path)
    mem_mgr = MemoryManager(store=store)
    llm = _FakeLLMManager(fail_with=fail_with)
    state_mgr = StateManager(sound_manager=SilentSoundManager())
    orch = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm,
        system_prompt="You are ARIS.",
        intent_router=IntentRouter(llm_manager=llm),
        memory_manager=mem_mgr,
        fact_extractor=None,
    )
    bridge = ARISBridge(orchestrator=orch, state_manager=state_mgr, request_timeout_seconds=10.0)
    return bridge, store, mem_mgr


class TestRateLimiterUnitAndConfig(unittest.TestCase):
    """Unit tests for SlidingWindowRateLimiter and configurable Step 3 BackendConfig bounds."""

    def test_sliding_window_limiter_isolation_and_config_env(self):
        rl = SlidingWindowRateLimiter()
        self.assertTrue(rl.check_and_record("client:a", limit=2, window_seconds=10.0)[0])
        self.assertTrue(rl.check_and_record("client:a", limit=2, window_seconds=10.0)[0])
        ok, retry = rl.check_and_record("client:a", limit=2, window_seconds=10.0)
        self.assertFalse(ok)
        self.assertGreater(retry, 0.0)
        # Isolated client bucket remains unaffected
        self.assertTrue(rl.check_and_record("client:b", limit=2, window_seconds=10.0)[0])

        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "ARIS_HTTP_RATE_LIMIT_REQUESTS=45\n"
                "ARIS_AUTH_RATE_LIMIT_ATTEMPTS=7\n"
                "ARIS_WS_RATE_LIMIT_MESSAGES=30\n"
                "ARIS_MAX_JSON_BODY_BYTES=32768\n"
                "ARIS_MAX_WS_MESSAGE_BYTES=4096\n",
                encoding="utf-8",
            )
            import os
            keys = (
                "ARIS_HTTP_RATE_LIMIT_REQUESTS",
                "ARIS_AUTH_RATE_LIMIT_ATTEMPTS",
                "ARIS_WS_RATE_LIMIT_MESSAGES",
                "ARIS_MAX_JSON_BODY_BYTES",
                "ARIS_MAX_WS_MESSAGE_BYTES",
            )
            saved = {k: os.environ.pop(k, None) for k in keys}
            try:
                cfg = BackendConfig.from_env(env_file=env_file)
                self.assertEqual(cfg.http_rate_limit_requests, 45)
                self.assertEqual(cfg.auth_rate_limit_attempts, 7)
                self.assertEqual(cfg.ws_rate_limit_messages, 30)
                self.assertEqual(cfg.max_json_body_bytes, 32768)
                self.assertEqual(cfg.max_ws_message_bytes, 4096)
            finally:
                for k, v in saved.items():
                    if v is not None:
                        os.environ[k] = v
                    else:
                        os.environ.pop(k, None)


class TestStep3RateLimitingAndInputValidation(unittest.IsolatedAsyncioTestCase):
    """End-to-end tests for rate limits, brute force, payload limits, malformed input, and safe 500s."""

    CLIENT_KEYS = json.dumps(
        {
            "rl-key-a": {"client_id": "web-alice", "client_type": "web"},
            "rl-key-b": {"client_id": "web-bob", "client_type": "web"},
        }
    )
    DEVICE_KEYS = json.dumps({"esp32-s3-1": "rl-dev-secret"})

    async def _start_server(self, *, fail_with=None, **cfg_overrides):
        tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step3_rl_", ignore_cleanup_errors=True)
        bridge, store, _mgr = _build_bridge(tmp_dir.name, fail_with=fail_with)
        port = _pick_free_port()
        cfg = BackendConfig(
            host="127.0.0.1",
            port=port,
            log_level="WARNING",
            client_keys=self.CLIENT_KEYS,
            device_keys=self.DEVICE_KEYS,
            allowed_device_ids=("esp32-s3-1",),
            **cfg_overrides,
        )
        app = create_app(config=cfg, bridge=bridge, auto_initialize_bridge=False)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        return tmp_dir, bridge, store, port, server, task, app

    async def _stop_server(self, tmp_dir, bridge, store, server, task):
        server.should_exit = True
        await task
        bridge.shutdown()
        store.close()
        tmp_dir.cleanup()

    async def test_http_per_client_rate_limit_session_bypass_isolation_and_bruteforce(self):
        tmp_dir, bridge, store, port, srv, task, _app = await self._start_server(
            http_rate_limit_requests=3,
            http_rate_limit_window_seconds=30.0,
            auth_rate_limit_attempts=2,
            auth_rate_limit_window_seconds=30.0,
        )
        hdr_a = {"X-ARIS-API-Key": "rl-key-a"}
        hdr_b = {"X-ARIS-API-Key": "rl-key-b"}

        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as client:
                # 1. Per-client rate limit enforced even when rotating session_id & spoofed client_id
                for idx in range(3):
                    r = await client.post(
                        "/api/chat",
                        headers=hdr_a,
                        json={
                            "message": f"hello {idx}",
                            "session_id": f"bypass-attempt-{idx}",
                            "client_id": f"fake-id-{idx}",
                            "speak": False,
                        },
                    )
                    self.assertEqual(r.status_code, 200)

                r_429 = await client.post(
                    "/api/chat",
                    headers=hdr_a,
                    json={"message": "hello 4", "session_id": "new-sess-99", "speak": False},
                )
                self.assertEqual(r_429.status_code, 429)
                self.assertIn("Retry-After", r_429.headers)

                # 2. Client B's quota is strictly isolated from Client A
                r_b = await client.post(
                    "/api/chat",
                    headers=hdr_b,
                    json={"message": "bob works fine", "session_id": "bob-s1", "speak": False},
                )
                self.assertEqual(r_b.status_code, 200)

                # 3. Stricter auth-endpoint limit (auth_rate_limit_attempts=2)
                self.assertEqual((await client.post("/api/auth/ws-ticket", headers=hdr_b)).status_code, 200)
                self.assertEqual((await client.post("/api/auth/ws-ticket", headers=hdr_b)).status_code, 200)
                self.assertEqual((await client.post("/api/auth/ws-ticket", headers=hdr_b)).status_code, 429)

                # 4. Authentication brute-force throttling triggers 429 after invalid attempts
                self.assertEqual((await client.get("/api/status", headers={"X-ARIS-API-Key": "wrong-1"})).status_code, 401)
                r_bf = await client.get("/api/status", headers={"X-ARIS-API-Key": "wrong-2"})
                self.assertEqual(r_bf.status_code, 429)
                self.assertIn("Retry-After", r_bf.headers)
        finally:
            await self._stop_server(tmp_dir, bridge, store, srv, task)

    async def test_oversized_json_chunked_malformed_and_safe_500_responses(self):
        tmp_dir, bridge, store, port, srv, task, app = await self._start_server(
            max_json_body_bytes=512,
        )
        hdr_a = {"X-ARIS-API-Key": "rl-key-a"}

        # Add a test route that throws an exception containing sensitive internal text
        @app.get("/api/test-crash")
        async def _crash_route():
            raise RuntimeError("INTERNAL_SECRET_DB_PATH_C:\\Users\\adity\\secret.db")

        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as client:
                # 1. Oversized HTTP JSON request (with Content-Length) -> 413
                big_payload = json.dumps({"message": "x" * 1000, "source": "web"})
                r_big = await client.post(
                    "/api/chat",
                    headers={**hdr_a, "Content-Type": "application/json"},
                    content=big_payload.encode("utf-8"),
                )
                self.assertEqual(r_big.status_code, 413)

                # 2. Oversized chunked HTTP request (without Content-Length) -> 413
                async def _chunked_big():
                    yield b'{"message": "'
                    yield b"y" * 700
                    yield b'"}'

                r_chunked = await client.post(
                    "/api/chat",
                    headers={**hdr_a, "Content-Type": "application/json"},
                    content=_chunked_big(),
                )
                self.assertEqual(r_chunked.status_code, 413)

                # 3. Malformed JSON -> 422 cleanly without 500
                r_bad_json = await client.post(
                    "/api/chat",
                    headers={**hdr_a, "Content-Type": "application/json"},
                    content=b"{not-valid-json",
                )
                self.assertEqual(r_bad_json.status_code, 422)

                # 4. Unhandled route 500 returns sanitized generic JSON with zero internal trace leaks
                r_crash = await client.get("/api/test-crash", headers=hdr_a)
                self.assertEqual(r_crash.status_code, 500)
                self.assertEqual(r_crash.json(), {"detail": "Internal server error."})
                self.assertNotIn("INTERNAL_SECRET_DB_PATH", r_crash.text)
                self.assertNotIn("RuntimeError", r_crash.text)

                # 5. BridgeError 500 is sanitized cleanly too
                async def _boom(**_kwargs):
                    from backend.aris_bridge import BridgeError
                    raise BridgeError("SENSITIVE_SQLITE_INTERNAL_DETAIL_XYZ")

                bridge.process_message = _boom
                r_bridge_500 = await client.post(
                    "/api/chat",
                    headers=hdr_a,
                    json={"message": "trigger bridge crash", "speak": False},
                )
                self.assertEqual(r_bridge_500.status_code, 500)
                self.assertEqual(r_bridge_500.json(), {"detail": "Internal ARIS processing error."})
                self.assertNotIn("SENSITIVE_SQLITE_INTERNAL_DETAIL_XYZ", r_bridge_500.text)

                # 6. Existing multipart upload validation (bad audio -> 415) still functions normally
                r_mp = await client.post(
                    "/api/audio/transcribe",
                    headers=hdr_a,
                    files={"file": ("bad.wav", b"not-a-wav-payload", "audio/wav")},
                )
                self.assertEqual(r_mp.status_code, 415)
        finally:
            await self._stop_server(tmp_dir, bridge, store, srv, task)

    async def test_ws_size_rate_limits_malformed_json_and_normal_burst_tolerance(self):
        tmp_dir, bridge, store, port, srv, task, _app = await self._start_server(
            max_ws_message_bytes=512,
            ws_rate_limit_messages=4,
            ws_rate_limit_window_seconds=10.0,
        )
        base_http = f"http://127.0.0.1:{port}"
        base_ws = f"ws://127.0.0.1:{port}"
        hdr_a = {"X-ARIS-API-Key": "rl-key-a"}
        hdr_b = {"X-ARIS-API-Key": "rl-key-b"}
        hdr_dev = {"X-ARIS-Device-Token": "rl-dev-secret"}

        try:
            async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
                t_a = (await client.post("/api/auth/ws-ticket", headers=hdr_a)).json()["ticket"]
                t_b = (await client.post("/api/auth/ws-ticket", headers=hdr_b)).json()["ticket"]

            # 1. Oversized WebSocket message closes safely with 1009 after sending error
            async with websockets.connect(f"{base_ws}/ws/web?ticket={t_a}") as ws_a:
                _ = await asyncio.wait_for(ws_a.recv(), timeout=3.0)
                _ = await asyncio.wait_for(ws_a.recv(), timeout=3.0)
                await ws_a.send(json.dumps({"type": "chat", "message": "Z" * 1000}))
                err = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=3.0))
                self.assertEqual(err["code"], "message_too_large")
                with self.assertRaises(websockets.ConnectionClosed) as ctx:
                    await asyncio.wait_for(ws_a.recv(), timeout=3.0)
                self.assertEqual(ctx.exception.code, 1009)

            # 2. Malformed JSON handled safely, then excessive WS message rate emits error and closes 1008
            async with websockets.connect(f"{base_ws}/ws/web?ticket={t_b}") as ws_b:
                _ = await asyncio.wait_for(ws_b.recv(), timeout=3.0)
                _ = await asyncio.wait_for(ws_b.recv(), timeout=3.0)

                await ws_b.send("{malformed")
                bad_j = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=3.0))
                self.assertEqual(bad_j["code"], "invalid_json")

                for _ in range(3):
                    await ws_b.send(json.dumps({"type": "ping"}))
                    pong = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=3.0))
                    self.assertEqual(pong["type"], "pong")

                # 5th frame exceeds limit=4 -> error frame
                await ws_b.send(json.dumps({"type": "ping"}))
                rl_err = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=3.0))
                self.assertEqual(rl_err["code"], "rate_limit_exceeded")

                # 6th abusive frame -> error + safe close 1008
                await ws_b.send(json.dumps({"type": "ping"}))
                rl_err2 = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=3.0))
                self.assertEqual(rl_err2["code"], "rate_limit_exceeded")
                with self.assertRaises(websockets.ConnectionClosed) as ctx_rl:
                    await asyncio.wait_for(ws_b.recv(), timeout=3.0)
                self.assertEqual(ctx_rl.exception.code, 1008)

            # 3. Normal ESP32 burst traffic fits cleanly within limit=4 per 10s (isolated device bucket)
            async with websockets.connect(
                f"{base_ws}/ws/device?device_id=esp32-s3-1",
                additional_headers=hdr_dev,
            ) as dev_ws:
                _ = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                await dev_ws.send(json.dumps({"type": "heartbeat", "rssi": -55, "battery_pct": 90}))
                hb = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                self.assertEqual(hb["type"], "heartbeat_ack")

                for ev in ("listening_start", "playback_start", "playback_end"):
                    await dev_ws.send(json.dumps({"type": "audio_event", "event": ev}))
                    # Drain state_update/audio_event_ack until audio_event_ack arrives
                    ack = None
                    for _ in range(5):
                        pkt = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                        if pkt.get("type") == "audio_event_ack":
                            ack = pkt
                            break
                    self.assertIsNotNone(ack)
                    self.assertEqual(ack["event"], ev)
        finally:
            await self._stop_server(tmp_dir, bridge, store, srv, task)

    async def test_default_limits_handle_realistic_browser_and_esp32_bursts(self):
        tmp_dir, bridge, store, port, srv, task, _app = await self._start_server()
        base_http = f"http://127.0.0.1:{port}"
        base_ws = f"ws://127.0.0.1:{port}"
        hdr_a = {"X-ARIS-API-Key": "rl-key-a"}
        hdr_dev = {"X-ARIS-Device-Token": "rl-dev-secret"}

        try:
            async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
                t_a = (await client.post("/api/auth/ws-ticket", headers=hdr_a)).json()["ticket"]
                for i in range(12):
                    r = await client.get("/api/status", headers=hdr_a)
                    self.assertEqual(r.status_code, 200)
                for i in range(5):
                    r = await client.post(
                        "/api/chat",
                        headers=hdr_a,
                        json={"message": f"turn {i}", "speak": False},
                    )
                    self.assertEqual(r.status_code, 200)

            async with websockets.connect(f"{base_ws}/ws/web?ticket={t_a}") as ws_a, \
                       websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1", additional_headers=hdr_dev) as dev_ws:
                for _ in range(15):
                    await ws_a.send(json.dumps({"type": "ping"}))
                    await dev_ws.send(json.dumps({"type": "ping"}))
                # Verify all 15 pings received pongs cleanly
                web_pongs = 0
                for _ in range(25):
                    m = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=2.0))
                    if m.get("type") == "pong":
                        web_pongs += 1
                    if web_pongs >= 15:
                        break
                dev_pongs = 0
                for _ in range(25):
                    m = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=2.0))
                    if m.get("type") == "pong":
                        dev_pongs += 1
                    if dev_pongs >= 15:
                        break
                self.assertEqual(web_pongs, 15)
                self.assertEqual(dev_pongs, 15)
        finally:
            await self._stop_server(tmp_dir, bridge, store, srv, task)


if __name__ == "__main__":
    unittest.main()
