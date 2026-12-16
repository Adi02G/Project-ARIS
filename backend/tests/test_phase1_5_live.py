"""Phase 1.5 live end-to-end backend + ESP32-S3 WebSocket simulator verification."""

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import httpx
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.tests.esp32_s3_simulator import ESP32S3Simulator


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class TestPhase15LiveBackendAndSimulator(unittest.IsolatedAsyncioTestCase):
    """Starts the real backend.server subprocess and runs live simulator + REST/WS checks."""

    async def asyncSetUp(self):
        self.port = _pick_free_port()
        self.base_http = f"http://127.0.0.1:{self.port}"
        self.base_ws = f"ws://127.0.0.1:{self.port}"
        self._db_tmp = tempfile.TemporaryDirectory(prefix="aris_phase15_db_", ignore_cleanup_errors=True)
        env = os.environ.copy()
        env["ARIS_BACKEND_HOST"] = "127.0.0.1"
        env["ARIS_BACKEND_PORT"] = str(self.port)
        env["ARIS_LOG_LEVEL"] = "INFO"
        env["ARIS_API_KEY"] = ""
        env["ARIS_CLIENT_KEYS"] = json.dumps({"p15-web-key": {"client_id": "web-sim-ui", "client_type": "web"}})
        env["ARIS_DEVICE_KEYS"] = json.dumps({"esp32-s3-sim-1": "p15-dev-token"})
        env["ARIS_DB_PATH"] = str(Path(self._db_tmp.name) / "p15_live.db")

        self._log_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "backend.server"],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )

        # Wait for real FastAPI server + ARISBridge initialization
        ready = False
        async with httpx.AsyncClient(base_url=self.base_http, timeout=2.0) as client:
            for _ in range(80):
                if self.proc.poll() is not None:
                    self._log_file.seek(0)
                    out = self._log_file.read()
                    raise RuntimeError(f"backend.server exited prematurely ({self.proc.returncode}):\n{out}")
                try:
                    resp = await client.get("/api/health")
                    if resp.status_code == 200 and resp.json().get("agent_initialized") is True:
                        ready = True
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.25)

        if not ready:
            self.proc.terminate()
            self.proc.wait(timeout=5)
            self._log_file.seek(0)
            out = self._log_file.read()
            raise RuntimeError(f"backend.server did not become ready in time:\n{out}")

    async def asyncTearDown(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)
        if hasattr(self, "_log_file") and self._log_file:
            self._log_file.close()
        if hasattr(self, "_db_tmp") and self._db_tmp:
            self._db_tmp.cleanup()

    async def test_phase15_end_to_end_live_backend_and_esp32_simulator(self):
        web_hdr = {"X-ARIS-API-Key": "p15-web-key"}
        sim = ESP32S3Simulator(
            f"{self.base_ws}/ws/device",
            device_id="esp32-s3-sim-1",
            device_token="p15-dev-token",
        )

        async with httpx.AsyncClient(base_url=self.base_http, timeout=10.0) as tclient:
            r_tick = await tclient.post("/api/auth/ws-ticket", headers=web_hdr)
            self.assertEqual(r_tick.status_code, 200)
            ws_ticket = r_tick.json()["ticket"]

        async with websockets.connect(f"{self.base_ws}/ws/web?ticket={ws_ticket}") as web_ws:
            # Drain initial Web UI snapshot
            init_state = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
            init_dev = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
            self.assertEqual(init_state["type"], "state_update")
            self.assertEqual(init_dev["type"], "device_status")
            self.assertFalse(init_dev["connected"])

            # 1. Connect ESP32-S3 simulator
            await sim.connect()
            dev_conn_event = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
            self.assertEqual(dev_conn_event["type"], "device_status")
            self.assertTrue(dev_conn_event["connected"])
            self.assertEqual(dev_conn_event["device_id"], "esp32-s3-sim-1")

            got_oled = await sim.wait_for(lambda s: len(s.oled_expressions) >= 1, timeout=5.0)
            self.assertTrue(got_oled, "Simulator did not receive initial oled_expression")

            # 2. Send heartbeat & audio event stub
            await sim.send_heartbeat(rssi=-54, battery_pct=95, firmware_version="sim-1.5.0")
            got_hb = await sim.wait_for(lambda s: len(s.heartbeat_acks) >= 1, timeout=5.0)
            self.assertTrue(got_hb, "Simulator did not receive heartbeat_ack")

            await sim.send_audio_event("wake_word_test")
            got_audio_ack = await sim.wait_for(lambda s: len(s.audio_event_acks) >= 1, timeout=5.0)
            self.assertTrue(got_audio_ack, "Simulator did not receive audio_event_ack")

            # Verify /api/status reflects live web & ESP32 telemetry
            async with httpx.AsyncClient(base_url=self.base_http, timeout=45.0, headers=web_hdr) as client:
                st = (await client.get("/api/status")).json()
                self.assertEqual(st["backend_status"], "running")
                self.assertTrue(st["aris_agent"]["initialized"])
                self.assertTrue(st["aris_agent"]["ollama_reachable"])
                self.assertEqual(st["web_clients"]["connected_count"], 1)
                self.assertEqual(st["esp32_devices"]["connected_count"], 1)
                dev_info = st["esp32_devices"]["devices"][0]
                self.assertEqual(dev_info["rssi"], -54)
                self.assertEqual(dev_info["battery_pct"], 95)
                self.assertEqual(dev_info["firmware_version"], "sim-1.5.0")

                # 3. Live REST /api/chat through real ARIS Orchestrator + Gemma 3 1B
                oled_before = len(sim.state.oled_expressions)
                state_before = len(sim.state.state_updates)

                chat_resp = await client.post(
                    "/api/chat",
                    json={
                        "message": "Hello ARIS, respond in one short sentence.",
                        "source": "web",
                        "session_id": "phase15_live_sim",
                    },
                )
                self.assertEqual(chat_resp.status_code, 200)
                body = chat_resp.json()
                self.assertEqual(body["status"], "success")
                self.assertTrue(len(body["response"]) > 0)
                self.assertEqual(body["state"], "IDLE")

            # Verify state_update & oled_expression reached simulator, and web_ws sees ONLY public state_update (no HTTP chat leak)
            got_state_updates = await sim.wait_for(
                lambda s: len(s.state_updates) > state_before, timeout=5.0
            )
            self.assertTrue(got_state_updates, "Simulator did not receive state_update messages")
            state_vals = [m["state"] for m in sim.state.state_updates[state_before:]]
            self.assertIn("THINKING", state_vals)
            self.assertIn("SPEAKING", state_vals)

            got_new_oled = await sim.wait_for(
                lambda s: len(s.oled_expressions) > oled_before, timeout=5.0
            )
            self.assertTrue(got_new_oled, "Simulator did not receive oled_expression after chat")
            self.assertEqual(sim.state.oled_expressions[-1]["expression"], body["expression"])

            # Drain web_ws events from REST /api/chat: public state_update must arrive, private assistant_response must NOT
            web_events = []
            for _ in range(12):
                try:
                    msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=0.6))
                except asyncio.TimeoutError:
                    break
                web_events.append(msg)
            self.assertTrue(any(e["type"] == "state_update" for e in web_events))
            self.assertFalse(any(e.get("type") == "assistant_response" for e in web_events))

            # Verify /ws/web client's OWN WS chat returns assistant_response exclusively to web_ws
            await web_ws.send(
                json.dumps(
                    {
                        "type": "chat",
                        "message": "Reply with one short word to confirm WS chat.",
                        "source": "web",
                        "session_id": "phase15_live_ws",
                        "speak": False,
                    }
                )
            )
            own_ws_events = []
            for _ in range(12):
                msg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=15.0))
                own_ws_events.append(msg)
                if msg.get("type") == "assistant_response":
                    break
            self.assertTrue(any(e.get("type") == "assistant_response" and e.get("session_id") == "phase15_live_ws" for e in own_ws_events))
            self.assertFalse(any(m.get("type") == "assistant_response" for m in sim.state.received_messages))
            self.assertEqual(len(sim.state.audio_commands), 0)

            # 4. Device disconnection & reconnection
            await sim.disconnect()
            disc_evt = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
            self.assertEqual(disc_evt["type"], "device_status")
            self.assertFalse(disc_evt["connected"])

            sim2 = ESP32S3Simulator(
                f"{self.base_ws}/ws/device",
                device_id="esp32-s3-sim-1",
                device_token="p15-dev-token",
            )
            await sim2.connect()
            try:
                reconn_evt = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
                self.assertEqual(reconn_evt["type"], "device_status")
                self.assertTrue(reconn_evt["connected"])
                self.assertEqual(reconn_evt["reconnect_count"], 1)

                got_oled2 = await sim2.wait_for(lambda s: len(s.oled_expressions) >= 1, timeout=5.0)
                self.assertTrue(got_oled2)

                # 5. Device-initiated chat via /ws/device through real ARIS Orchestrator + Gemma
                oled_before_dev_chat = len(sim2.state.oled_expressions)
                state_before_dev_chat = len(sim2.state.state_updates)
                await sim2.send_chat(
                    "Say one short friendly sentence to test ESP32 chat.",
                    session_id="phase15_esp32_sim",
                )
                got_dev_states = await sim2.wait_for(
                    lambda s: len(s.state_updates) > state_before_dev_chat, timeout=30.0
                )
                self.assertTrue(got_dev_states, "Simulator did not receive state_update for device chat")
                got_dev_oled = await sim2.wait_for(
                    lambda s: len(s.oled_expressions) > oled_before_dev_chat, timeout=30.0
                )
                self.assertTrue(
                    got_dev_oled,
                    f"Simulator did not receive oled_expression for device chat (errors={sim2.state.errors}, states={sim2.state.state_updates})",
                )

                # Verify /ws/web sees ONLY public state_update, NOT ESP32's private assistant_response
                dev_chat_web_events = []
                for _ in range(12):
                    try:
                        wmsg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=0.6))
                    except asyncio.TimeoutError:
                        break
                    dev_chat_web_events.append(wmsg)
                self.assertTrue(any(e.get("type") == "state_update" for e in dev_chat_web_events))
                self.assertFalse(
                    any(e.get("type") == "assistant_response" for e in dev_chat_web_events),
                    f"WebSocket leaked ESP32 private assistant_response: {dev_chat_web_events}",
                )
            finally:
                await sim2.disconnect()


if __name__ == "__main__":
    unittest.main()
