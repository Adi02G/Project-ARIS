"""Phase 2–6 full end-to-end integration tests: Web UI, Whisper STT, ARIS LLM, Piper TTS, and ESP32-S3 simulator."""

import asyncio
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
import wave

import httpx
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.audio_service import AudioCache
from backend.tests.esp32_s3_simulator import ESP32S3Simulator


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_silent_wav_bytes(duration_s: float = 0.5, rate: int = 16000) -> bytes:
    frames = b"\x00\x00" * int(duration_s * rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(frames)
    return buf.getvalue()


class TestAudioCacheUnit(unittest.TestCase):
    """Unit tests for bounded WAV AudioCache."""

    def test_eviction_and_wav_suffix_lookup(self):
        cache = AudioCache(max_items=2, ttl_seconds=60.0)
        a = cache.put(b"RIFF1", sample_rate=22050)
        b = cache.put(b"RIFF2", sample_rate=22050)
        c = cache.put(b"RIFF3", sample_rate=22050)
        self.assertIsNone(cache.get(a.audio_id))
        self.assertIsNotNone(cache.get(f"{b.audio_id}.wav"))
        self.assertIsNotNone(cache.get(c.audio_id))


class TestPhase2To6EndToEnd(unittest.IsolatedAsyncioTestCase):
    """End-to-end live verification across Web UI, audio pipeline, ARIS agent, and ESP32 simulator."""

    async def asyncSetUp(self):
        self.port = _pick_free_port()
        self.base_http = f"http://127.0.0.1:{self.port}"
        self.base_ws = f"ws://127.0.0.1:{self.port}"

        self._db_tmp = tempfile.TemporaryDirectory(prefix="aris_e2e_db_", ignore_cleanup_errors=True)
        env = os.environ.copy()
        env["ARIS_BACKEND_HOST"] = "127.0.0.1"
        env["ARIS_BACKEND_PORT"] = str(self.port)
        env["ARIS_LOG_LEVEL"] = "INFO"
        env["ARIS_API_KEY"] = ""
        env["ARIS_CLIENT_KEYS"] = json.dumps({"e2e-web-key": {"client_id": "web-e2e", "client_type": "web"}})
        env["ARIS_DEVICE_KEYS"] = json.dumps({"esp32-s3-e2e": "e2e-dev-token"})
        env["ARIS_DB_PATH"] = str(Path(self._db_tmp.name) / "e2e_live.db")

        self._log_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "backend.server"],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )

        ready = False
        async with httpx.AsyncClient(base_url=self.base_http, timeout=2.0) as client:
            for _ in range(80):
                if self.proc.poll() is not None:
                    self._log_file.seek(0)
                    raise RuntimeError(f"backend.server exited ({self.proc.returncode}):\n{self._log_file.read()}")
                try:
                    r = await client.get("/api/health")
                    if r.status_code == 200 and r.json().get("agent_initialized") is True:
                        ready = True
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.25)

        if not ready:
            self.proc.terminate()
            self.proc.wait(timeout=5)
            self._log_file.seek(0)
            raise RuntimeError(f"backend.server did not start in time:\n{self._log_file.read()}")

    async def asyncTearDown(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)
        if hasattr(self, "_log_file") and self._log_file:
            self._log_file.seek(0)
            log_text = self._log_file.read()
            self._log_file.close()
            if "ERROR" in log_text or "Exception" in log_text:
                print("\n--- SERVER LOG ---\n" + log_text + "\n--- END SERVER LOG ---\n")
        if hasattr(self, "_db_tmp") and self._db_tmp:
            self._db_tmp.cleanup()

    async def test_full_multimodal_web_and_esp32_audio_sync(self):
        # Load real speech WAV fixture ("What is the latest development in biology?")
        fixture_path = REPO_ROOT / "scratch" / "stt_experiment_fixtures" / "cat2_biology_dev.wav"
        speech_wav = fixture_path.read_bytes()
        self.assertTrue(speech_wav.startswith(b"RIFF"))

        sim = ESP32S3Simulator(
            f"{self.base_ws}/ws/device",
            device_id="esp32-s3-e2e",
            device_token="e2e-dev-token",
        )
        web_hdr = {"X-ARIS-API-Key": "e2e-web-key"}
        dev_hdr = {"X-ARIS-Device-Token": "e2e-dev-token"}

        async with httpx.AsyncClient(base_url=self.base_http, timeout=60.0) as client:
            r_ticket = await client.post("/api/auth/ws-ticket", headers=web_hdr)
            self.assertEqual(r_ticket.status_code, 200)
            ws_ticket = r_ticket.json()["ticket"]

        async with websockets.connect(f"{self.base_ws}/ws/web?ticket={ws_ticket}") as web_ws:
            # Drain initial snapshot
            _ = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
            _ = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))

            await sim.connect()
            dev_conn = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
            self.assertTrue(dev_conn["connected"])
            self.assertTrue(await sim.wait_for(lambda s: len(s.oled_expressions) >= 1, timeout=5.0))

            async with httpx.AsyncClient(base_url=self.base_http, timeout=60.0, headers=web_hdr) as client:
                # 1. Verify Phase 2 Web UI static assets & media player controls
                r_index = await client.get("/")
                self.assertEqual(r_index.status_code, 200)
                self.assertIn("ARIS", r_index.text)
                self.assertIn("mic-btn", r_index.text)
                self.assertIn("vision-btn", r_index.text)
                self.assertIn("media-play-form", r_index.text)
                self.assertIn("media-pause-btn", r_index.text)
                self.assertEqual((await client.get("/static/styles.css")).status_code, 200)
                self.assertEqual((await client.get("/static/app.js")).status_code, 200)
                r_media = await client.get("/api/media/status")
                self.assertEqual(r_media.status_code, 200)
                self.assertTrue(r_media.json()["enabled"])
                r_st = await client.get("/api/status")
                self.assertEqual(r_st.status_code, 200)
                self.assertTrue(r_st.json()["aris_agent"]["vision_enabled"])

                # 2. Verify /api/audio/transcribe validation & real Whisper STT
                self.assertEqual(
                    (
                        await client.post(
                            "/api/audio/transcribe",
                            files={"file": ("bad.wav", b"not-a-wav-file-content", "audio/wav")},
                        )
                    ).status_code,
                    415,
                )
                self.assertEqual(
                    (
                        await client.post(
                            "/api/audio/transcribe",
                            files={"file": ("empty.wav", b"", "audio/wav")},
                        )
                    ).status_code,
                    400,
                )

                r_stt = await client.post(
                    "/api/audio/transcribe",
                    files={"file": ("speech.wav", speech_wav, "audio/wav")},
                )
                self.assertEqual(r_stt.status_code, 200)
                self.assertIn("biology", r_stt.json()["text"].lower())

                # 3. Browser mic turn (/api/audio/turn source=web)
                oled_before = len(sim.state.oled_expressions)
                cmd_before = len(sim.state.audio_commands)
                r_web_turn = await client.post(
                    "/api/audio/turn",
                    files={"file": ("browser_mic.wav", speech_wav, "audio/wav")},
                    data={"source": "web", "session_id": "web-e2e-session", "speak": "true"},
                )
                self.assertEqual(r_web_turn.status_code, 200)
                web_body = r_web_turn.json()
                self.assertEqual(web_body["status"], "success")
                self.assertIn("biology", web_body["transcript"].lower())
                self.assertTrue(len(web_body["response"]) > 0)
                self.assertIsNotNone(web_body["audio_url"])

                # Verify streaming audio GET + HTTP Range request
                r_wav = await client.get(web_body["audio_url"])
                self.assertEqual(r_wav.status_code, 200)
                self.assertTrue(r_wav.content.startswith(b"RIFF"))
                self.assertEqual(r_wav.content[8:12], b"WAVE")

                r_range = await client.get(web_body["audio_url"], headers={"Range": "bytes=0-43"})
                self.assertEqual(r_range.status_code, 206)
                self.assertEqual(len(r_range.content), 44)
                self.assertTrue(r_range.content.startswith(b"RIFF"))

                self.assertEqual((await client.get("/api/audio/nonexistent.wav")).status_code, 404)

                # Verify ESP32 simulator received public OLED expression (NOT web user's private audio_command)
                self.assertTrue(await sim.wait_for(lambda s: len(s.oled_expressions) > oled_before, timeout=5.0))
                await asyncio.sleep(0.25)
                self.assertEqual(len(sim.state.audio_commands), cmd_before)

                # Drain Web UI events: public state_update arrives, private assistant_response must NOT broadcast
                web_events = []
                for _ in range(15):
                    try:
                        wmsg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=0.5))
                    except asyncio.TimeoutError:
                        break
                    web_events.append(wmsg)
                self.assertTrue(any(e.get("type") == "state_update" for e in web_events))
                self.assertFalse(any(e.get("type") == "assistant_response" for e in web_events))

                # 4. ESP32 mic turn (/api/audio/turn source=esp32) + playback state sync
                cmd_before_2 = len(sim.state.audio_commands)
                async with httpx.AsyncClient(base_url=self.base_http, timeout=60.0, headers=dev_hdr) as dev_http:
                    r_esp_turn = await dev_http.post(
                        "/api/audio/turn",
                        files={"file": ("esp32_mic.wav", speech_wav, "audio/wav")},
                        data={"source": "esp32", "session_id": "esp32-e2e-session", "speak": "true"},
                    )
                    self.assertEqual(r_esp_turn.status_code, 200)
                    esp_body = r_esp_turn.json()
                    self.assertEqual(esp_body["source"], "esp32")
                    self.assertIsNotNone(esp_body["audio_url"])

                    # Authenticated ESP32 retrieves its own audio; Web client CANNOT (403)
                    r_esp_wav = await dev_http.get(esp_body["audio_url"])
                    self.assertEqual(r_esp_wav.status_code, 200)
                    self.assertEqual((await client.get(esp_body["audio_url"])).status_code, 403)

                # Web UI receives ONLY public state_update, NEVER ESP32's private transcript/response/audio_url
                esp_web_events = []
                for _ in range(15):
                    try:
                        wmsg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=0.5))
                    except asyncio.TimeoutError:
                        break
                    esp_web_events.append(wmsg)
                self.assertTrue(any(e.get("type") == "state_update" for e in esp_web_events))
                self.assertFalse(any(e.get("type") == "assistant_response" for e in esp_web_events))
                self.assertNotIn(esp_body["audio_url"], json.dumps(esp_web_events))

                # Simulator receives audio_command for its own turn and simulates playback_start -> playback_end sync
                self.assertTrue(await sim.wait_for(lambda s: len(s.audio_commands) > cmd_before_2, timeout=5.0))
                self.assertEqual(sim.state.audio_commands[-1]["audio_url"], esp_body["audio_url"])
                await sim.send_audio_event("playback_start")
                got_speaking = False
                for _ in range(8):
                    wmsg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
                    if wmsg.get("type") == "state_update" and wmsg.get("state") == "SPEAKING":
                        got_speaking = True
                        break
                self.assertTrue(got_speaking)

                await sim.send_audio_event("playback_end")
                got_idle = False
                for _ in range(8):
                    wmsg = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=5.0))
                    if wmsg.get("type") == "state_update" and wmsg.get("state") == "IDLE":
                        got_idle = True
                        break
                self.assertTrue(got_idle)

                # 5. Silent audio graceful fallback
                r_silent = await client.post(
                    "/api/audio/turn",
                    files={"file": ("silent.wav", _make_silent_wav_bytes(), "audio/wav")},
                    data={"source": "web", "speak": "false"},
                )
                self.assertEqual(r_silent.status_code, 200)
                self.assertEqual(r_silent.json()["status"], "empty_audio")

            await sim.disconnect()


if __name__ == "__main__":
    unittest.main()
