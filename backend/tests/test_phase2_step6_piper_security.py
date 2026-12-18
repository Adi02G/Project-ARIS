"""Phase 2 Step 6 regression tests: Piper Voice Model Path Security."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import wave

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agents.audio_agent import (  # noqa: E402
    APPROVED_PIPER_VOICE_MODELS,
    AudioAgent,
    DEFAULT_PIPER_VOICE_MODEL,
    InvalidVoiceModelError,
    PIPER_MODELS_DIR,
    resolve_piper_voice_config_path,
    resolve_piper_voice_model,
    synthesize_wav,
)
from api.schemas import SynthesizeRequest  # noqa: E402
from backend.audio_service import AudioService  # noqa: E402
from server import create_app  # noqa: E402


class _FakePopenProc:
    def __init__(self, pcm_bytes: bytes = b"\x01\x00" * 160, returncode: int = 0):
        self._pcm = pcm_bytes
        self.returncode = returncode
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(pcm_bytes)

    def communicate(self, input=None, timeout=None):
        return self._pcm, b""

    def poll(self):
        return self.returncode


class TestPhase2Step6PiperSecurity(unittest.TestCase):
    """Verifies allowlist, directory containment, symlink checks, and API rejection for Piper voices."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step6_piper_", ignore_cleanup_errors=True)
        self.tmp_root = Path(self.tmp_dir.name)
        self.tmp_piper = self.tmp_root / "piper"
        self.outside_dir = self.tmp_root / "outside"
        self.tmp_piper.mkdir(parents=True, exist_ok=True)
        self.outside_dir.mkdir(parents=True, exist_ok=True)

        self.test_model_name = "en_GB-semaine-medium.onnx"
        self.tmp_model = self.tmp_piper / self.test_model_name
        self.tmp_model.write_bytes(b"mock-onnx-data")
        self.tmp_cfg = self.tmp_piper / f"{self.test_model_name}.json"
        self.tmp_cfg.write_text(json.dumps({"audio": {"sample_rate": 22050}}), encoding="utf-8")

        self.outside_model = self.outside_dir / self.test_model_name
        self.outside_model.write_bytes(b"evil-onnx-data")
        self.outside_cfg = self.outside_dir / f"{self.test_model_name}.json"
        self.outside_cfg.write_text(json.dumps({"audio": {"sample_rate": 48000}}), encoding="utf-8")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_1_valid_allowlisted_relative_voice_model(self):
        """Allowlisted relative path resolves strictly inside approved Piper directory."""
        resolved = resolve_piper_voice_model(
            "piper/en_GB-semaine-medium.onnx",
            models_dir=self.tmp_piper,
            allowlist={self.test_model_name},
        )
        self.assertEqual(resolved, self.tmp_model.resolve())
        self.assertIn("en_GB-semaine-medium.onnx", APPROVED_PIPER_VOICE_MODELS)
        if PIPER_MODELS_DIR.joinpath("en_GB-semaine-medium.onnx").is_file():
            real_resolved = resolve_piper_voice_model(DEFAULT_PIPER_VOICE_MODEL)
            self.assertEqual(real_resolved.parent, PIPER_MODELS_DIR)

    def test_2_valid_bare_filename_resolution(self):
        """Bare approved filename resolves inside the approved Piper directory."""
        resolved = resolve_piper_voice_model(
            "en_GB-semaine-medium.onnx",
            models_dir=self.tmp_piper,
            allowlist={self.test_model_name},
        )
        self.assertEqual(resolved, self.tmp_model.resolve())

    def test_3_directory_traversal_rejected(self):
        """Directory traversal patterns are rejected."""
        traversal_inputs = [
            "../piper/en_GB-semaine-medium.onnx",
            "..\\piper\\en_GB-semaine-medium.onnx",
            "piper/../en_GB-semaine-medium.onnx",
            "../../etc/passwd",
            "piper/../../outside/en_GB-semaine-medium.onnx",
            "./piper/en_GB-semaine-medium.onnx",
            "sub/en_GB-semaine-medium.onnx",
            "%2e%2e/en_GB-semaine-medium.onnx",
        ]
        for bad in traversal_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidVoiceModelError) as ctx:
                    resolve_piper_voice_model(bad, models_dir=self.tmp_piper, allowlist={self.test_model_name})
                self.assertNotIn(str(self.tmp_root), str(ctx.exception))

    def test_4_absolute_path_rejected(self):
        """Absolute filesystem paths are rejected."""
        abs_inputs = [
            "/piper/en_GB-semaine-medium.onnx",
            "/etc/passwd",
            "\\piper\\en_GB-semaine-medium.onnx",
        ]
        for bad in abs_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidVoiceModelError):
                    resolve_piper_voice_model(bad, models_dir=self.tmp_piper, allowlist={self.test_model_name})

    def test_5_windows_drive_path_rejected(self):
        """Windows drive-letter, drive-relative, and NTFS colon paths are rejected."""
        drive_inputs = [
            f"{self.tmp_model}",
            "C:\\piper\\en_GB-semaine-medium.onnx",
            "D:/Projects 2026/ARIS/be-more-agent/piper/en_GB-semaine-medium.onnx",
            "C:en_GB-semaine-medium.onnx",
            "en_GB-semaine-medium.onnx:hiddenstream",
        ]
        for bad in drive_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidVoiceModelError) as ctx:
                    resolve_piper_voice_model(bad, models_dir=self.tmp_piper, allowlist={self.test_model_name})
                self.assertNotIn(str(self.tmp_root), str(ctx.exception))

    def test_6_unc_path_rejected(self):
        """UNC and device namespace paths on Windows are rejected."""
        unc_inputs = [
            "\\\\attacker\\share\\en_GB-semaine-medium.onnx",
            "//attacker/share/en_GB-semaine-medium.onnx",
            "\\\\?\\D:\\piper\\en_GB-semaine-medium.onnx",
        ]
        for bad in unc_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidVoiceModelError):
                    resolve_piper_voice_model(bad, models_dir=self.tmp_piper, allowlist={self.test_model_name})

    def test_7_symlink_escape_rejected(self):
        """Symlinks pointing outside (or symlink entries inside piper/) are strictly rejected."""
        escape_link = self.tmp_piper / "escaped.onnx"
        symlink_created = False
        try:
            os.symlink(self.outside_model, escape_link)
            symlink_created = True
        except OSError:
            symlink_created = False

        if symlink_created:
            with self.assertRaises(InvalidVoiceModelError):
                resolve_piper_voice_model(
                    "escaped.onnx",
                    models_dir=self.tmp_piper,
                    allowlist={self.test_model_name, "escaped.onnx"},
                )

        # Also test deterministically via Path containment & is_symlink simulation (independent of OS privileges)
        orig_resolve = Path.resolve

        def _resolve_escape(p_self, strict=False):
            if p_self == self.tmp_piper:
                return self.tmp_piper
            if p_self.name == self.test_model_name:
                return self.outside_model
            return orig_resolve(p_self, strict=strict)

        with mock.patch.object(Path, "resolve", autospec=True, side_effect=_resolve_escape):
            with self.assertRaises(InvalidVoiceModelError):
                resolve_piper_voice_model(self.test_model_name, models_dir=self.tmp_piper, allowlist={self.test_model_name})

        with mock.patch.object(Path, "is_symlink", autospec=True, side_effect=lambda p: p.name == self.test_model_name):
            with self.assertRaises(InvalidVoiceModelError):
                resolve_piper_voice_model(self.test_model_name, models_dir=self.tmp_piper, allowlist={self.test_model_name})

    def test_8_unauthorized_json_configuration_access_rejected(self):
        """JSON configs cannot be loaded directly as voice_model or via symlink escape."""
        for bad in (
            "piper/en_GB-semaine-medium.onnx.json",
            "en_GB-semaine-medium.onnx.json",
            "../outside/en_GB-semaine-medium.onnx.json",
            "arbitrary.json",
        ):
            with self.assertRaises(InvalidVoiceModelError):
                resolve_piper_voice_model(bad, models_dir=self.tmp_piper, allowlist={self.test_model_name})

        # Valid companion JSON inside tmp_piper resolves cleanly
        cfg = resolve_piper_voice_config_path(
            self.test_model_name,
            models_dir=self.tmp_piper,
            allowlist={self.test_model_name},
        )
        self.assertEqual(cfg, self.tmp_cfg.resolve())

        # Symlinked companion JSON config must fail validation
        with mock.patch.object(Path, "is_symlink", autospec=True, side_effect=lambda p: p.name.endswith(".onnx.json")):
            with self.assertRaises(InvalidVoiceModelError):
                AudioAgent.get_voice_model_sample_rate(
                    self.test_model_name,
                    models_dir=self.tmp_piper,
                    allowlist={self.test_model_name},
                )

    def test_9_invalid_model_never_invokes_subprocess_popen(self):
        """Rejected models never reach subprocess.Popen in synthesize_wav or AudioAgent."""
        with mock.patch("agents.audio_agent.subprocess.Popen") as popen_mock:
            for bad in (
                "../evil.onnx",
                "C:\\evil.onnx",
                "\\\\server\\share\\evil.onnx",
                "unapproved_model.onnx",
                "wakeword.onnx",
                "piper/piper.exe",
            ):
                with self.assertRaises(InvalidVoiceModelError):
                    synthesize_wav("Hello world", voice_model=bad)
                with self.assertRaises(InvalidVoiceModelError):
                    AudioAgent(voice_model=bad)
            popen_mock.assert_not_called()

    def test_10_default_piper_voice_and_11_normal_tts_output(self):
        """Default voice and approved bare/relative forms synthesize valid WAV via in-process or Popen fallback."""
        with mock.patch("agents.audio_agent.subprocess.Popen", return_value=_FakePopenProc()) as popen_mock:
            # Explicit subprocess fallback path verifies CLI model path resolution & containment
            wav_default = synthesize_wav("Hello ARIS default.", use_subprocess=True)
            wav_rel = synthesize_wav("Hello ARIS relative.", voice_model="piper/en_GB-semaine-medium.onnx", use_subprocess=True)
            wav_bare = synthesize_wav("Hello ARIS bare.", voice_model="en_GB-semaine-medium.onnx", use_subprocess=True)

            self.assertEqual(popen_mock.call_count, 3)
            for call_args in popen_mock.call_args_list:
                cmd = call_args.args[0]
                self.assertEqual(Path(cmd[2]).resolve(), PIPER_MODELS_DIR / "en_GB-semaine-medium.onnx")

            for wav_bytes in (wav_default, wav_rel, wav_bare):
                self.assertTrue(wav_bytes.startswith(b"RIFF"))
                with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                    self.assertEqual(wf.getnchannels(), 1)
                    self.assertEqual(wf.getsampwidth(), 2)
                    self.assertEqual(wf.getframerate(), 22050)
                    self.assertGreater(wf.getnframes(), 0)

            # Default persistent in-process path succeeds without spawning subprocesses
            popen_mock.reset_mock()
            wav_inproc = synthesize_wav("Hello ARIS persistent.")
            self.assertTrue(wav_inproc.startswith(b"RIFF"))
            popen_mock.assert_not_called()

        # Verify AudioService default initialization & synthesis reject unsafe config and allow default
        with self.assertRaises(InvalidVoiceModelError):
            AudioService(voice_model="../evil.onnx")

        svc = AudioService(voice_model=DEFAULT_PIPER_VOICE_MODEL)
        svc.initialize()
        self.assertTrue(svc.ready)


class TestPhase2Step6HttpSynthesisSecurity(unittest.IsolatedAsyncioTestCase):
    """Verifies HTTP /v1/synthesize enforces server-side Piper validation without leaking local paths."""

    async def test_http_synthesize_endpoint_accepts_approved_and_rejects_malicious(self):
        captured_calls = []

        def _fake_synth(text: str, voice_model: str = DEFAULT_PIPER_VOICE_MODEL) -> bytes:
            captured_calls.append((text, voice_model))
            return synthesize_wav(text, voice_model=voice_model)

        app = create_app(synthesize_func=_fake_synth, api_key="step6-secret")

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            hdr = {"X-ARIS-API-Key": "step6-secret"}

            with mock.patch("agents.audio_agent.subprocess.Popen", side_effect=lambda *a, **k: _FakePopenProc()) as popen_mock:
                # 1. Valid default (omitted voice_model), relative path, and bare filename succeed -> 200 audio/wav
                for payload in (
                    {"text": "Hello default"},
                    {"text": "Hello approved", "voice_model": "piper/en_GB-semaine-medium.onnx"},
                    {"text": "Hello bare", "voice_model": "en_GB-semaine-medium.onnx"},
                ):
                    resp = await client.post("/v1/synthesize", headers=hdr, json=payload)
                    self.assertEqual(resp.status_code, 200, msg=f"Payload failed: {payload} -> {resp.text}")
                    self.assertEqual(resp.headers["content-type"], "audio/wav")
                    self.assertTrue(resp.content.startswith(b"RIFF"))

                popen_mock.assert_not_called()

                # 2. Malicious / unapproved inputs rejected cleanly (422 or 400) without calling Popen or leaking paths
                popen_mock.reset_mock()
                bad_payloads = [
                    {"text": "hi", "voice_model": "../piper/en_GB-semaine-medium.onnx"},
                    {"text": "hi", "voice_model": "C:\\piper\\en_GB-semaine-medium.onnx"},
                    {"text": "hi", "voice_model": "\\\\evil\\share\\model.onnx"},
                    {"text": "hi", "voice_model": "/etc/passwd"},
                    {"text": "hi", "voice_model": "piper/en_GB-semaine-medium.onnx.json"},
                    {"text": "hi", "voice_model": "wakeword.onnx"},
                    {"text": "hi", "voice_model": "nonexistent.onnx"},
                    {"text": "hi", "voice_model": ""},
                ]
                for payload in bad_payloads:
                    resp = await client.post("/v1/synthesize", headers=hdr, json=payload)
                    self.assertIn(resp.status_code, (400, 422), msg=f"Payload should fail: {payload}")
                    body_text = resp.text
                    self.assertNotIn("D:\\", body_text)
                    self.assertNotIn("Projects 2026", body_text)

                popen_mock.assert_not_called()

            # 3. Even if Pydantic schema validation were bypassed, route handler still rejects invalid models (400)
            bad_req = SynthesizeRequest.model_construct(text="bypass", voice_model="../evil.onnx")
            from api.routes import synthesize as route_synthesize
            from api.adapters import APIError, ClientIdentity, InferenceLockManager

            mock_identity = ClientIdentity(client_id="tester", client_type="api_client", scopes=frozenset({"*"}))
            with self.assertRaises(APIError) as exc_ctx:
                await route_synthesize(
                    req=bad_req,
                    request=mock.MagicMock(),
                    client=mock_identity,
                    lock_mgr=InferenceLockManager(),
                    synthesize_func=_fake_synth,
                )
            self.assertEqual(exc_ctx.exception.status_code, 400)
            self.assertNotIn("D:\\", exc_ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
