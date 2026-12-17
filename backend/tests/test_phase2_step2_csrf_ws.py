"""Phase 2 Step 2 regression tests: CSRF Protection, WebSocket Origin Validation, and Ticket Lifecycle."""

import asyncio
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest

import httpx
import uvicorn
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.aris_bridge import ARISBridge
from backend.config import BackendConfig
from backend.security import (
    WebSocketTicketStore,
    build_allowed_origin_set,
    is_allowed_origin,
    normalize_origin,
)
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


def _build_isolated_bridge(tmp_dir: str):
    db_path = Path(tmp_dir) / "step2_csrf_ws.db"
    store = SQLiteMemoryStore(db_path=db_path)
    mem_mgr = MemoryManager(store=store)
    llm = _FakeLLMManager()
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


class TestOriginAndCsrfUnit(unittest.TestCase):
    """Unit tests for Origin normalization and server-issued CSRF verification."""

    def test_origin_normalization_rejects_wildcards_null_and_paths(self):
        self.assertEqual(normalize_origin("HTTP://LocalHost:8000/"), "http://localhost:8000")
        self.assertIsNone(normalize_origin("*"))
        self.assertIsNone(normalize_origin("null"))
        self.assertIsNone(normalize_origin("http://127.0.0.1:8000/extra/path"))
        self.assertIsNone(normalize_origin("javascript:alert(1)"))

        allowed = build_allowed_origin_set(["http://localhost:8000", "https://aris.local"])
        self.assertTrue(is_allowed_origin("http://localhost:8000", allowed))
        self.assertTrue(is_allowed_origin("https://aris.local/", allowed))
        self.assertFalse(is_allowed_origin("https://evil.example", allowed))
        self.assertFalse(is_allowed_origin("http://localhost:9999", allowed))

    def test_csrf_tokens_require_server_issuance_and_exact_match(self):
        store = WebSocketTicketStore()
        tok = store.issue_csrf_token()
        self.assertTrue(store.verify_csrf_token(tok, tok))
        self.assertFalse(store.verify_csrf_token(tok, "wrong-header"))
        # Self-crafted matching strings not issued by server must fail
        self.assertFalse(store.verify_csrf_token("attacker-crafted", "attacker-crafted"))


class TestStep2CsrfAndWebSocketSecurity(unittest.IsolatedAsyncioTestCase):
    """Live server tests for WS Origin checks, ESP32 non-Origin connections, CSRF, and WS reconnect."""

    CLIENT_KEYS = json.dumps(
        {
            "step2-alice-key": {"client_id": "web-alice", "client_type": "web"},
        }
    )
    DEVICE_KEYS = json.dumps(
        {
            "esp32-s3-1": "step2-dev-token",
        }
    )

    async def _start_server(self, *, auth_mode: bool, ticket_ttl: float = 60.0):
        tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step2_srv_", ignore_cleanup_errors=True)
        bridge, store, mem_mgr = _build_isolated_bridge(tmp_dir.name)
        port = _pick_free_port()
        origin = f"http://127.0.0.1:{port}"
        cfg = BackendConfig(
            host="127.0.0.1",
            port=port,
            log_level="WARNING",
            allowed_origins=[origin],
            ws_ticket_ttl_seconds=ticket_ttl,
            client_keys=self.CLIENT_KEYS if auth_mode else None,
            device_keys=self.DEVICE_KEYS if auth_mode else None,
            allowed_device_ids=("esp32-s3-1",) if auth_mode else (),
        )
        app = create_app(config=cfg, bridge=bridge, auto_initialize_bridge=False)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        return tmp_dir, bridge, store, mem_mgr, port, origin, server, task, app

    async def _stop_server(self, tmp_dir, bridge, store, server, task):
        server.should_exit = True
        await task
        bridge.shutdown()
        store.close()
        tmp_dir.cleanup()

    async def test_auth_mode_origins_tickets_device_and_reconnection(self):
        tmp_dir, bridge, store, _mem, port, valid_origin, srv, task, app = await self._start_server(
            auth_mode=True, ticket_ttl=60.0
        )
        base_http = f"http://127.0.0.1:{port}"
        base_ws = f"ws://127.0.0.1:{port}"
        hdr_alice = {"X-ARIS-API-Key": "step2-alice-key"}
        hdr_dev = {"X-ARIS-Device-Token": "step2-dev-token"}

        try:
            async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as client:
                # Issue ticket #1
                t1_resp = await client.post("/api/auth/ws-ticket", headers=hdr_alice)
                self.assertEqual(t1_resp.status_code, 200)
                t1 = t1_resp.json()["ticket"]

                # 1. Malicious browser Origin rejected BEFORE WS accept even with a valid ticket
                for bad_origin in ("https://evil.example", "http://localhost:9999", "null"):
                    with self.assertRaises(Exception):
                        async with websockets.connect(
                            f"{base_ws}/ws/web?ticket={t1}",
                            origin=bad_origin,
                        ):
                            pass

                # Issue a fresh ticket (since t1 was not consumed before Origin rejection, or fetch t_valid)
                t_valid = (await client.post("/api/auth/ws-ticket", headers=hdr_alice)).json()["ticket"]

                # 2. Missing Origin MUST NOT bypass authentication on /ws/web
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/web"):
                        pass
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/web", origin=valid_origin):
                        pass

                # 3. Valid browser Origin + single-use ticket connects cleanly
                async with websockets.connect(f"{base_ws}/ws/web?ticket={t_valid}", origin=valid_origin) as ws1:
                    init_msg = json.loads(await asyncio.wait_for(ws1.recv(), timeout=3.0))
                    self.assertEqual(init_msg["type"], "state_update")

                    # Replay of already consumed ticket fails
                    with self.assertRaises(Exception):
                        async with websockets.connect(f"{base_ws}/ws/web?ticket={t_valid}", origin=valid_origin):
                            pass

                # 4. Reconnection: client fetches fresh ticket and reconnects cleanly
                await asyncio.sleep(0.05)
                t_reconn = (await client.post("/api/auth/ws-ticket", headers=hdr_alice)).json()["ticket"]
                self.assertNotEqual(t_valid, t_reconn)
                async with websockets.connect(f"{base_ws}/ws/web?ticket={t_reconn}", origin=valid_origin) as ws2:
                    init_msg2 = json.loads(await asyncio.wait_for(ws2.recv(), timeout=3.0))
                    self.assertEqual(init_msg2["type"], "state_update")
                    await ws2.send(json.dumps({"type": "ping"}))
                    pong = json.loads(await asyncio.wait_for(ws2.recv(), timeout=3.0))
                    # Drain device_status if ordered before pong
                    if pong.get("type") == "device_status":
                        pong = json.loads(await asyncio.wait_for(ws2.recv(), timeout=3.0))
                    self.assertEqual(pong["type"], "pong")

                # 5. Expired ticket rejected
                rec = app.state.ticket_store._tickets.get(t1)
                if rec is not None:
                    # Force expiry in ticket store cleanly
                    from backend.security import TicketRecord
                    app.state.ticket_store._tickets[t1] = TicketRecord(
                        ticket=rec.ticket,
                        identity=rec.identity,
                        expires_at=time.time() - 5.0,
                    )
                    with self.assertRaises(Exception):
                        async with websockets.connect(f"{base_ws}/ws/web?ticket={t1}", origin=valid_origin):
                            pass

                # 6. /ws/device: browser Origin headers rejected; missing Origin without token rejected;
                #    valid ESP32-S3 connection without Origin succeeds!
                with self.assertRaises(Exception):
                    async with websockets.connect(
                        f"{base_ws}/ws/device?device_id=esp32-s3-1",
                        origin="https://evil.example",
                        additional_headers=hdr_dev,
                    ):
                        pass
                with self.assertRaises(Exception):
                    async with websockets.connect(
                        f"{base_ws}/ws/device?device_id=esp32-s3-1",
                        origin=valid_origin,
                        additional_headers=hdr_dev,
                    ):
                        pass
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/device?device_id=esp32-s3-1"):
                        pass

                async with websockets.connect(
                    f"{base_ws}/ws/device?device_id=esp32-s3-1",
                    additional_headers=hdr_dev,
                ) as dev_ws:
                    oled = json.loads(await asyncio.wait_for(dev_ws.recv(), timeout=3.0))
                    self.assertEqual(oled["type"], "oled_expression")
        finally:
            await self._stop_server(tmp_dir, bridge, store, srv, task)

    async def test_loopback_cookie_csrf_protection_and_browser_flow(self):
        tmp_dir, bridge, store, _mem, port, valid_origin, srv, task, _app = await self._start_server(
            auth_mode=False
        )
        base_http = f"http://127.0.0.1:{port}"
        base_ws = f"ws://127.0.0.1:{port}"

        try:
            # 1. Legitimate browser flow: fetch CSRF token, acquire WS ticket + cookie, chat, DELETE session
            async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as browser:
                csrf_resp = await browser.get("/api/auth/csrf", headers={"Origin": valid_origin})
                self.assertEqual(csrf_resp.status_code, 200)
                csrf_tok = csrf_resp.json()["csrf_token"]

                ticket_resp = await browser.post(
                    "/api/auth/ws-ticket",
                    headers={"Origin": valid_origin, "X-ARIS-CSRF-Token": csrf_tok},
                )
                self.assertEqual(ticket_resp.status_code, 200)
                ticket_data = ticket_resp.json()
                client_tok = ticket_data["client_token"]
                ws_ticket = ticket_data["ticket"]
                cookie_client_val = browser.cookies.get("aris_client_token")
                self.assertIsNotNone(cookie_client_val)

                # Browser WS connects cleanly with allowed Origin + ticket
                async with websockets.connect(f"{base_ws}/ws/web?ticket={ws_ticket}", origin=valid_origin) as ws:
                    _ = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))

                # Valid authenticated browser POST /api/chat and DELETE /api/sessions/{id} succeed
                chat_ok = await browser.post(
                    "/api/chat",
                    headers={
                        "Origin": valid_origin,
                        "X-ARIS-Client-Token": client_tok,
                        "X-ARIS-CSRF-Token": csrf_tok,
                    },
                    json={"message": "Legit browser hello", "session_id": "browser-sess-1", "speak": False},
                )
                self.assertEqual(chat_ok.status_code, 200)

                del_ok = await browser.delete(
                    "/api/sessions/browser-sess-1",
                    headers={
                        "Origin": valid_origin,
                        "X-ARIS-Client-Token": client_tok,
                        "X-ARIS-CSRF-Token": csrf_tok,
                    },
                )
                self.assertEqual(del_ok.status_code, 200)

            # 2. Attacker attempts cookie-only CSRF POST and DELETE requests (cross-origin & headerless)
            async with httpx.AsyncClient(base_url=base_http, timeout=10.0) as attacker:
                victim_cookies = {"aris_client_token": cookie_client_val, "aris_csrf_token": csrf_tok}

                # Cross-origin cookie-only POST /api/chat -> 403
                r_evil_post = await attacker.post(
                    "/api/chat",
                    cookies=victim_cookies,
                    headers={"Origin": "https://evil.example"},
                    json={"message": "forged command", "session_id": "browser-sess-1"},
                )
                self.assertEqual(r_evil_post.status_code, 403)

                # Cross-origin Sec-Fetch-Site: cross-site -> 403
                r_fetch_site = await attacker.post(
                    "/api/media/control",
                    cookies=victim_cookies,
                    headers={"Sec-Fetch-Site": "cross-site", "X-ARIS-CSRF-Token": csrf_tok},
                    json={"action": "stop"},
                )
                self.assertEqual(r_fetch_site.status_code, 403)

                # Cookie-only POST /api/chat with NO anti-CSRF header (even on same-origin or missing Origin) -> 403
                r_no_hdr_post = await attacker.post(
                    "/api/chat",
                    cookies={"aris_client_token": cookie_client_val},
                    headers={"Origin": valid_origin},
                    json={"message": "cookie only post"},
                )
                self.assertEqual(r_no_hdr_post.status_code, 403)

                # Cookie-only DELETE /api/sessions/{id} with missing Origin & no anti-CSRF header -> 403
                r_no_hdr_del = await attacker.delete(
                    "/api/sessions/browser-sess-1",
                    cookies={"aris_client_token": cookie_client_val},
                )
                self.assertEqual(r_no_hdr_del.status_code, 403)

                # Cookie-only cross-origin DELETE -> 403
                r_evil_del = await attacker.delete(
                    "/api/sessions/browser-sess-1",
                    cookies=victim_cookies,
                    headers={"Origin": "https://evil.example"},
                )
                self.assertEqual(r_evil_del.status_code, 403)

                # Cookie-only browser /ws/web attempt without ticket or X-ARIS-Client-Token -> rejected
                with self.assertRaises(Exception):
                    async with websockets.connect(
                        f"{base_ws}/ws/web",
                        origin=valid_origin,
                        additional_headers={"Cookie": f"aris_client_token={cookie_client_val}"},
                    ):
                        pass

                # Malicious Origin /ws/web in loopback mode -> rejected BEFORE accept
                t_evil = (
                    await attacker.post(
                        "/api/auth/ws-ticket",
                        cookies=victim_cookies,
                        headers={"Origin": valid_origin, "X-ARIS-CSRF-Token": csrf_tok},
                    )
                ).json()["ticket"]
                with self.assertRaises(Exception):
                    async with websockets.connect(f"{base_ws}/ws/web?ticket={t_evil}", origin="https://evil.example"):
                        pass

            # 3. Verify app.js contains CSRF bootstrap and ticket refresh on reconnect
            app_js_text = (REPO_ROOT / "backend" / "static" / "app.js").read_text(encoding="utf-8")
            self.assertIn("/api/auth/csrf", app_js_text)
            self.assertIn("X-ARIS-CSRF-Token", app_js_text)
            self.assertIn("/api/auth/ws-ticket", app_js_text)
        finally:
            await self._stop_server(tmp_dir, bridge, store, srv, task)


if __name__ == "__main__":
    unittest.main()
