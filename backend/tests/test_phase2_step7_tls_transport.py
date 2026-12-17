"""Phase 2 Step 7 tests: TLS & Secure Transport Configuration, HTTPS/WSS, Cookies, and Firmware Checks."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import unittest

import httpx
import uvicorn
import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.aris_bridge import ARISBridge  # noqa: E402
from backend.config import BackendConfig, validate_tls_config  # noqa: E402
from backend.security import build_allowed_origin_set  # noqa: E402
from backend.server import create_app  # noqa: E402
from core.intent_router import IntentRouter  # noqa: E402
from core.orchestrator import Orchestrator  # noqa: E402
from core.state_manager import SilentSoundManager, StateManager  # noqa: E402
from memory.memory_manager import MemoryManager  # noqa: E402
from memory.sqlite_memory import SQLiteMemoryStore  # noqa: E402


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_openssl() -> str | None:
    found = shutil.which("openssl")
    if found:
        return found
    for cand in (
        Path(r"C:\Program Files\Git\usr\bin\openssl.exe"),
        Path(r"C:\Program Files\Git\mingw64\bin\openssl.exe"),
    ):
        if cand.is_file():
            return str(cand)
    return None


def _generate_test_ca_and_leaf(openssl_bin: str, out_dir: Path) -> tuple[Path, Path, Path]:
    """Generate an ephemeral local CA + server leaf certificate (SAN IP 127.0.0.1, DNS localhost)."""
    ca_key = out_dir / "ca.key"
    ca_crt = out_dir / "ca.crt"
    srv_key = out_dir / "server.key"
    srv_csr = out_dir / "server.csr"
    srv_crt = out_dir / "server.crt"
    ext_cfg = out_dir / "srv_ext.cnf"

    ca_cfg = out_dir / "ca_ext.cnf"
    ca_cfg.write_text(
        "[req]\n"
        "distinguished_name=dn\n"
        "x509_extensions=v3_ca\n"
        "[dn]\n"
        "[v3_ca]\n"
        "basicConstraints=critical,CA:TRUE\n"
        "keyUsage=critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier=hash\n",
        encoding="utf-8",
    )

    ext_cfg.write_text(
        "[v3_req]\n"
        "basicConstraints=CA:FALSE\n"
        "keyUsage=digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        "subjectAltName=IP:127.0.0.1,DNS:localhost\n",
        encoding="utf-8",
    )

    subprocess.run(
        [
            openssl_bin,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "7",
            "-keyout",
            str(ca_key),
            "-out",
            str(ca_crt),
            "-subj",
            "/CN=ARIS-Test-CA",
            "-config",
            str(ca_cfg),
            "-extensions",
            "v3_ca",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        [
            openssl_bin,
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(srv_key),
            "-out",
            str(srv_csr),
            "-subj",
            "/CN=localhost",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        [
            openssl_bin,
            "x509",
            "-req",
            "-in",
            str(srv_csr),
            "-CA",
            str(ca_crt),
            "-CAkey",
            str(ca_key),
            "-CAcreateserial",
            "-out",
            str(srv_crt),
            "-days",
            "7",
            "-extfile",
            str(ext_cfg),
            "-extensions",
            "v3_req",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return ca_crt, srv_crt, srv_key


class _EchoLLM:
    text_model = "gemma3:1b"
    vision_model = None

    def chat_stream(self, messages, model=None):
        user_msg = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user_msg = msg.get("content", "")
                break
        yield {"message": {"content": f"TLS OK: {user_msg}"}}


class TestStep7TlsConfigAndCookies(unittest.IsolatedAsyncioTestCase):
    """Tests TLS config validation, strict LAN TLS mode, HTTPS-aware cookies, and origin sets."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step7_cfg_", ignore_cleanup_errors=True)
        self.tmp_path = Path(self.tmp_dir.name)
        self.cert_file = self.tmp_path / "server.crt"
        self.key_file = self.tmp_path / "server.key"
        self.cert_file.write_text("dummy-cert", encoding="utf-8")
        self.key_file.write_text("dummy-key", encoding="utf-8")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_tls_config_validation_rules(self):
        # 1. Local loopback default requires no TLS certs
        self.assertFalse(validate_tls_config(host="127.0.0.1", allow_lan=False))

        # 2. Only cert or only key fails
        with self.assertRaises(ValueError):
            validate_tls_config(host="127.0.0.1", allow_lan=False, ssl_certfile=self.cert_file)
        with self.assertRaises(ValueError):
            validate_tls_config(host="127.0.0.1", allow_lan=False, ssl_keyfile=self.key_file)

        # 3. tls_enabled without files fails
        with self.assertRaises(ValueError):
            validate_tls_config(host="127.0.0.1", allow_lan=False, tls_enabled=True)

        # 4. Missing or empty cert/key file fails
        missing = self.tmp_path / "missing.crt"
        with self.assertRaises(ValueError):
            validate_tls_config(host="127.0.0.1", allow_lan=False, ssl_certfile=missing, ssl_keyfile=self.key_file)
        empty_cert = self.tmp_path / "empty.crt"
        empty_cert.write_text("", encoding="utf-8")
        with self.assertRaises(ValueError):
            validate_tls_config(host="127.0.0.1", allow_lan=False, ssl_certfile=empty_cert, ssl_keyfile=self.key_file)

        # 5. Strict LAN TLS enforcement rejects cleartext LAN startup
        with self.assertRaises(ValueError):
            validate_tls_config(
                host="0.0.0.0",
                allow_lan=True,
                require_tls_on_lan=True,
            )

        # 6. Strict LAN TLS accepts EITHER native cert+key OR behind_tls_proxy=True
        self.assertTrue(
            validate_tls_config(
                host="0.0.0.0",
                allow_lan=True,
                ssl_certfile=self.cert_file,
                ssl_keyfile=self.key_file,
                require_tls_on_lan=True,
            )
        )
        self.assertFalse(
            validate_tls_config(
                host="0.0.0.0",
                allow_lan=True,
                behind_tls_proxy=True,
                require_tls_on_lan=True,
            )
        )

        # 7. create_app rejects strict LAN without TLS
        with self.assertRaises(ValueError):
            create_app(
                config=BackendConfig(
                    host="0.0.0.0",
                    allow_lan=True,
                    api_key="lan-secret",
                    require_tls_on_lan=True,
                ),
                auto_initialize_bridge=False,
            )

        # 8. BackendConfig.from_env parses TLS variables accurately
        env_file = self.tmp_path / ".env"
        env_file.write_text(
            f"ARIS_SSL_CERTFILE={self.cert_file}\n"
            f"ARIS_SSL_KEYFILE={self.key_file}\n"
            "ARIS_BEHIND_TLS_PROXY=false\n"
            "ARIS_REQUIRE_TLS_ON_LAN=true\n",
            encoding="utf-8",
        )
        saved = {k: os.environ.pop(k, None) for k in ("ARIS_SSL_CERTFILE", "ARIS_SSL_KEYFILE", "ARIS_TLS_ENABLED", "ARIS_BEHIND_TLS_PROXY", "ARIS_REQUIRE_TLS_ON_LAN")}
        try:
            cfg = BackendConfig.from_env(env_file=env_file)
            self.assertTrue(cfg.tls_enabled)
            self.assertEqual(cfg.ssl_certfile, self.cert_file)
            self.assertEqual(cfg.ssl_keyfile, self.key_file)
            self.assertFalse(cfg.behind_tls_proxy)
            self.assertTrue(cfg.require_tls_on_lan)
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
                else:
                    os.environ.pop(k, None)

        # 9. Allowed origin defaults include https://localhost:<port> only when tls_enabled=True
        http_origins = build_allowed_origin_set([], port=8000, tls_enabled=False)
        https_origins = build_allowed_origin_set([], port=8000, tls_enabled=True)
        self.assertNotIn("https://127.0.0.1:8000", http_origins)
        self.assertIn("https://127.0.0.1:8000", https_origins)
        self.assertIn("https://localhost:8000", https_origins)

    async def test_cookies_secure_flag_loopback_vs_proxy_vs_native_tls(self):
        # Mode 1: Plain loopback HTTP (cookies must NOT have Secure; spoofed X-Forwarded-Proto ignored)
        app_http = create_app(
            config=BackendConfig(host="127.0.0.1", port=8000, behind_tls_proxy=False),
            auto_initialize_bridge=False,
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_http), base_url="http://127.0.0.1:8000") as c_http:
            h_res = await c_http.get("/api/health")
            self.assertEqual(h_res.status_code, 200)
            self.assertFalse(h_res.json()["tls_enabled"])

            csrf_res = await c_http.get("/api/auth/csrf", headers={"X-Forwarded-Proto": "https"})
            self.assertEqual(csrf_res.status_code, 200)
            csrf_cookie_hdr = "; ".join(csrf_res.headers.get_list("set-cookie")).lower()
            self.assertIn("aris_csrf_token=", csrf_cookie_hdr)
            self.assertNotIn("secure", csrf_cookie_hdr)

            tkt_res = await c_http.post(
                "/api/auth/ws-ticket",
                headers={
                    "Origin": "http://127.0.0.1:8000",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(tkt_res.status_code, 200)
            tkt_cookie_hdr = "; ".join(tkt_res.headers.get_list("set-cookie")).lower()
            self.assertIn("aris_client_token=", tkt_cookie_hdr)
            self.assertIn("httponly", tkt_cookie_hdr)
            self.assertNotIn("secure", tkt_cookie_hdr)

        # Mode 2: Trusted reverse proxy TLS termination (cookies MUST include Secure over X-Forwarded-Proto: https)
        app_proxy = create_app(
            config=BackendConfig(host="127.0.0.1", port=8000, behind_tls_proxy=True),
            auto_initialize_bridge=False,
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_proxy), base_url="https://127.0.0.1:8000") as c_proxy:
            h_proxy = await c_proxy.get("/api/health")
            self.assertEqual(h_proxy.status_code, 200)
            self.assertTrue(h_proxy.json()["tls_enabled"])
            self.assertNotIn("ssl_keyfile", h_proxy.text)

            csrf_p = await c_proxy.get("/api/auth/csrf", headers={"X-Forwarded-Proto": "https"})
            csrf_p_hdr = "; ".join(csrf_p.headers.get_list("set-cookie")).lower()
            self.assertIn("secure", csrf_p_hdr)

            tkt_p = await c_proxy.post(
                "/api/auth/ws-ticket",
                headers={
                    "Origin": "https://127.0.0.1:8000",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(tkt_p.status_code, 200)
            tkt_p_hdr = "; ".join(tkt_p.headers.get_list("set-cookie")).lower()
            self.assertIn("httponly", tkt_p_hdr)
            self.assertIn("secure", tkt_p_hdr)

        # Mode 3: Native TLS active via ssl_certfile + ssl_keyfile
        app_tls = create_app(
            config=BackendConfig(
                host="127.0.0.1",
                port=8000,
                tls_enabled=True,
                ssl_certfile=self.cert_file,
                ssl_keyfile=self.key_file,
            ),
            auto_initialize_bridge=False,
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_tls), base_url="https://127.0.0.1:8000") as c_tls:
            csrf_t = await c_tls.get("/api/auth/csrf")
            self.assertIn("secure", "; ".join(csrf_t.headers.get_list("set-cookie")).lower())
            tkt_t = await c_tls.post("/api/auth/ws-ticket", headers={"Origin": "https://127.0.0.1:8000"})
            self.assertEqual(tkt_t.status_code, 200)
            self.assertIn("secure", "; ".join(tkt_t.headers.get_list("set-cookie")).lower())


class TestStep7LiveHttpsWssAndFirmware(unittest.IsolatedAsyncioTestCase):
    """End-to-end live HTTPS + WSS verification using a local CA and static firmware/WebUI audits."""

    async def test_live_uvicorn_https_and_wss_with_ca_validation(self):
        openssl_bin = _find_openssl()
        if not openssl_bin:
            self.skipTest("OpenSSL CLI not found on host; skipping live TLS socket test.")

        with tempfile.TemporaryDirectory(prefix="aris_step7_live_tls_", ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            ca_crt, srv_crt, srv_key = _generate_test_ca_and_leaf(openssl_bin, tmp_path)

            db_path = tmp_path / "tls_live.db"
            store = SQLiteMemoryStore(db_path=db_path)
            mem_mgr = MemoryManager(store=store)
            state_mgr = StateManager(sound_manager=SilentSoundManager())
            llm = _EchoLLM()
            orch = Orchestrator(
                state_manager=state_mgr,
                llm_manager=llm,
                system_prompt="You are ARIS.",
                intent_router=IntentRouter(llm_manager=llm),
                memory_manager=mem_mgr,
                fact_extractor=None,
            )
            bridge = ARISBridge(orchestrator=orch, state_manager=state_mgr, request_timeout_seconds=10.0)
            port = _pick_free_port()
            cfg = BackendConfig(
                host="127.0.0.1",
                port=port,
                log_level="WARNING",
                client_keys=json.dumps({"tls-web-key": {"client_id": "web-tls", "client_type": "web"}}),
                device_keys=json.dumps({"esp32-s3-1": "tls-dev-token"}),
                allowed_device_ids=("esp32-s3-1",),
                allowed_origins=[f"https://127.0.0.1:{port}"],
                tls_enabled=True,
                ssl_certfile=srv_crt,
                ssl_keyfile=srv_key,
                ssl_ca_certs=ca_crt,
            )
            app = create_app(config=cfg, bridge=bridge, auto_initialize_bridge=False)
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=port,
                    log_level="error",
                    ssl_certfile=str(srv_crt),
                    ssl_keyfile=str(srv_key),
                    ssl_ca_certs=str(ca_crt),
                )
            )
            srv_task = asyncio.create_task(server.serve())
            while not server.started:
                await asyncio.sleep(0.05)

            try:
                # 1. Untrusted client without our local CA MUST fail certificate verification
                async with httpx.AsyncClient(base_url=f"https://127.0.0.1:{port}", verify=True, timeout=3.0) as untrusted:
                    with self.assertRaises(httpx.ConnectError):
                        await untrusted.get("/api/health")

                # 2. Trusted client validating against our local Root CA succeeds over HTTPS + WSS
                ssl_ctx = ssl.create_default_context(cafile=str(ca_crt))
                hdr_web = {"X-ARIS-API-Key": "tls-web-key"}
                async with httpx.AsyncClient(
                    base_url=f"https://127.0.0.1:{port}",
                    verify=ssl_ctx,
                    timeout=5.0,
                ) as trusted:
                    health = await trusted.get("/api/health")
                    self.assertEqual(health.status_code, 200)
                    self.assertTrue(health.json()["tls_enabled"])

                    ticket = (await trusted.post("/api/auth/ws-ticket", headers=hdr_web)).json()["ticket"]

                    async with websockets.connect(
                        f"wss://127.0.0.1:{port}/ws/web?ticket={ticket}",
                        origin=f"https://127.0.0.1:{port}",
                        ssl=ssl_ctx,
                    ) as ws_web, websockets.connect(
                        f"wss://127.0.0.1:{port}/ws/device?device_id=esp32-s3-1",
                        additional_headers={"X-ARIS-Device-Token": "tls-dev-token"},
                        ssl=ssl_ctx,
                    ) as ws_dev:
                        await ws_web.send(json.dumps({"type": "ping"}))
                        pong = json.loads(await asyncio.wait_for(ws_web.recv(), timeout=2.0))
                        # Drain initial state/device greeting if queued first
                        while pong.get("type") != "pong":
                            pong = json.loads(await asyncio.wait_for(ws_web.recv(), timeout=2.0))
                        self.assertEqual(pong["type"], "pong")

                        chat_res = await trusted.post(
                            "/api/chat",
                            headers=hdr_web,
                            json={"message": "hello encrypted world", "source": "web", "speak": False},
                        )
                        self.assertEqual(chat_res.status_code, 200)
                        self.assertEqual(chat_res.json()["response"], "TLS OK: hello encrypted world")
                        await ws_dev.send(json.dumps({"type": "heartbeat", "rssi": -48}))
                        hb_ack = json.loads(await asyncio.wait_for(ws_dev.recv(), timeout=2.0))
                        while hb_ack.get("type") != "heartbeat_ack":
                            hb_ack = json.loads(await asyncio.wait_for(ws_dev.recv(), timeout=2.0))
                        self.assertEqual(hb_ack["type"], "heartbeat_ack")
            finally:
                server.should_exit = True
                await srv_task
                bridge.shutdown()
                store.close()

    def test_firmware_and_webui_tls_implementation_requirements(self):
        app_js = (REPO_ROOT / "backend" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('window.location.protocol === "https:" ? "wss" : "ws"', app_js)

        ino = (REPO_ROOT / "firmware" / "esp32_s3_aris" / "esp32_s3_aris.ino").read_text(encoding="utf-8")
        self.assertIn("#include <WiFiClientSecure.h>", ino)
        self.assertIn("setCACert(ARIS_ROOT_CA_PEM)", ino)
        self.assertIn("beginSslWithCA(", ino)
        self.assertIn("ARIS_USE_TLS", ino)
        self.assertNotIn("setInsecure", ino)

        secrets_ex = (REPO_ROOT / "firmware" / "esp32_s3_aris" / "secrets.example.h").read_text(encoding="utf-8")
        self.assertIn("#define ARIS_USE_TLS", secrets_ex)
        self.assertIn("#define ARIS_ROOT_CA_PEM", secrets_ex)

        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("certs/", gitignore)
        self.assertIn("*.key", gitignore)
        self.assertIn("*.pem", gitignore)


if __name__ == "__main__":
    unittest.main()
