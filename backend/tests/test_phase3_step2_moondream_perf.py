"""ARIS Phase 3 — Step 2E: Moondream GPU Optimization Test Suite.

Covers:
- Automatic GPU allocation default and validated ARIS_VISION_NUM_GPU / config overrides
- Top-level keep_alive extraction without mutating options
- Genuine GPU allocation / OOM detection and single serialized CPU fallback
- Non-GPU error rejection (no fallback on invalid image, auth, 404, malformed, connection errors)
- Original GPU configuration preservation across requests and fallback failure reporting
- Bounded TTL availability cache (True-only, concurrent dedup, error invalidation, expiration)
- Safe model unload and ARISBridge.shutdown() ownership / idempotency / active-worker guard
- In-memory OpenCV camera rotation parity with PIL for 0/90/180/270 deg and arbitrary-angle fallback
- Invalid/missing image handling
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import ollama
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.aris_bridge import ARISBridge, _build_vision_agent, _resolve_vision_num_gpu
from core.vision_models import OllamaVisionModel, _is_gpu_allocation_error, _prepare_chat_options
from tools.camera import SystemCamera


def _make_list_response(*names: str):
    models = [types.SimpleNamespace(model=n) for n in names]
    return types.SimpleNamespace(models=models)


def _make_chat_response(text: str = "A blue rectangle."):
    return {"message": {"content": text}}


class TestPhase3Step2VisionConfig(unittest.TestCase):
    """Tests for validated num_gpu resolution and _build_vision_agent defaults."""

    def test_default_is_auto_gpu(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARIS_VISION_NUM_GPU", None)
            self.assertIsNone(_resolve_vision_num_gpu({}))
            self.assertIsNone(_resolve_vision_num_gpu({"vision_num_gpu": "auto"}))
            self.assertIsNone(_resolve_vision_num_gpu({"vision_num_gpu": ""}))

    def test_explicit_cpu_and_layer_overrides(self):
        with patch.dict(os.environ, {"ARIS_VISION_NUM_GPU": "0"}, clear=False):
            self.assertEqual(_resolve_vision_num_gpu({"vision_num_gpu": 99}), 0)
        with patch.dict(os.environ, {"ARIS_VISION_NUM_GPU": "-1"}, clear=False):
            self.assertEqual(_resolve_vision_num_gpu({}), -1)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARIS_VISION_NUM_GPU", None)
            self.assertEqual(_resolve_vision_num_gpu({"vision_num_gpu": 16}), 16)

    def test_invalid_overrides_ignored_safely(self):
        for bad in ("abc", "1.5", "-99", "99999"):
            with patch.dict(os.environ, {"ARIS_VISION_NUM_GPU": bad}, clear=False):
                self.assertIsNone(_resolve_vision_num_gpu({}), f"Expected None for {bad!r}")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARIS_VISION_NUM_GPU", None)
            self.assertIsNone(_resolve_vision_num_gpu({"vision_num_gpu": True}))
            self.assertIsNone(_resolve_vision_num_gpu({"vision_num_gpu": 3.14}))
            self.assertIsNone(_resolve_vision_num_gpu({"vision_num_gpu": -2}))

    def test_build_vision_agent_omits_num_gpu_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARIS_VISION_NUM_GPU", None)
            agent, camera = _build_vision_agent(
                runtime_cfg={},
                vision_model_name="moondream",
                llm_opts={"num_thread": 4, "num_gpu": 0, "keep_alive": -1},
            )
            self.assertIsNotNone(agent)
            self.assertIsNotNone(camera)
            self.assertNotIn("num_gpu", agent.vision_model.options)
            self.assertEqual(agent.vision_model.options.get("keep_alive"), "2m")
            camera.release()

    def test_build_vision_agent_honors_explicit_cpu_mode(self):
        with patch.dict(os.environ, {"ARIS_VISION_NUM_GPU": "0"}, clear=False):
            agent, camera = _build_vision_agent(
                runtime_cfg={},
                vision_model_name="moondream",
                llm_opts={"num_thread": 4},
            )
            self.assertIsNotNone(agent)
            self.assertEqual(agent.vision_model.options.get("num_gpu"), 0)
            camera.release()


class TestPhase3Step2OllamaVisionModel(unittest.TestCase):
    """Tests for keep_alive, GPU fallback, availability caching, and unload safety."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.img_path = os.path.join(self._tmp.name, "sample.jpg")
        arr = np.full((64, 96, 3), 120, dtype=np.uint8)
        cv2.imwrite(self.img_path, arr)

    def tearDown(self):
        self._tmp.cleanup()

    def test_keep_alive_extracted_to_top_level(self):
        clean_opts, ka = _prepare_chat_options({"keep_alive": "2m", "temperature": 0.5})
        self.assertEqual(ka, "2m")
        self.assertNotIn("keep_alive", clean_opts)
        self.assertEqual(clean_opts["temperature"], 0.5)

        clean_opts2, ka2 = _prepare_chat_options({"keep_alive": "-1", "num_thread": 4})
        self.assertEqual(ka2, -1)
        self.assertNotIn("keep_alive", clean_opts2)

        model = OllamaVisionModel(
            model_name="moondream",
            options={"keep_alive": "2m", "temperature": 0.3, "num_thread": 4},
            memory_checker=lambda: 4096.0,
        )
        model._client = MagicMock()
        model._client.chat.return_value = _make_chat_response("Clean scene.")

        result = model.analyze_image(self.img_path, "What is this?")
        self.assertEqual(result, "Clean scene.")

        kwargs = model._client.chat.call_args.kwargs
        self.assertEqual(kwargs["keep_alive"], "2m")
        self.assertNotIn("keep_alive", kwargs["options"])
        self.assertEqual(kwargs["options"]["temperature"], 0.3)
        # self.options must remain intact for subsequent calls.
        self.assertEqual(model.options["keep_alive"], "2m")

    def test_gpu_oom_retries_once_on_cpu_and_restores_gpu_config(self):
        model = OllamaVisionModel(
            model_name="moondream",
            options={"keep_alive": "2m", "temperature": 0.2},
            memory_checker=lambda: 4096.0,
        )
        model._client = MagicMock()
        oom_err = ollama.ResponseError("CUDA out of memory: failed to allocate VRAM", status_code=500)
        model._client.chat.side_effect = [
            oom_err,
            _make_chat_response("Recovered on CPU."),
            _make_chat_response("Back on GPU."),
        ]

        with self.assertLogs("aris.vision", level=logging.WARNING) as captured:
            secret_prompt = "TOP_SECRET_USER_PROMPT_XYZ"
            res1 = model.analyze_image(self.img_path, secret_prompt)

        self.assertEqual(res1, "Recovered on CPU.")
        self.assertEqual(model.cpu_fallback_count, 1)
        self.assertEqual(model._client.chat.call_count, 2)

        first_opts = model._client.chat.call_args_list[0].kwargs["options"]
        second_opts = model._client.chat.call_args_list[1].kwargs["options"]
        self.assertNotIn("num_gpu", first_opts)
        self.assertEqual(second_opts["num_gpu"], 0)
        self.assertNotIn("num_gpu", model.options)

        # Log must explain fallback without leaking prompt or image path.
        joined_logs = " ".join(captured.output)
        self.assertNotIn(secret_prompt, joined_logs)
        self.assertNotIn(self.img_path, joined_logs)
        self.assertIn("num_gpu=0", joined_logs)

        # Subsequent call must use original GPU config again.
        res2 = model.analyze_image(self.img_path, "Again?")
        self.assertEqual(res2, "Back on GPU.")
        third_opts = model._client.chat.call_args_list[2].kwargs["options"]
        self.assertNotIn("num_gpu", third_opts)

    def test_gpu_oom_fallback_failure_preserves_original_error(self):
        model = OllamaVisionModel(
            model_name="moondream",
            options={"keep_alive": "2m"},
            memory_checker=lambda: 4096.0,
        )
        model._client = MagicMock()
        primary = ollama.ResponseError("ggml_backend_cuda failed to allocate GPU memory", status_code=500)
        secondary = RuntimeError("CPU fallback exploded")
        model._client.chat.side_effect = [primary, secondary]

        res = model.analyze_image(self.img_path, "Describe.")
        self.assertEqual(model._client.chat.call_count, 2)
        self.assertIn("ggml_backend_cuda failed to allocate GPU memory", res)
        self.assertNotIn("CPU fallback exploded", res)

    def test_cpu_only_config_does_not_retry_on_oom(self):
        model = OllamaVisionModel(
            model_name="moondream",
            options={"num_gpu": 0, "keep_alive": "2m"},
            memory_checker=lambda: 4096.0,
        )
        model._client = MagicMock()
        model._client.chat.side_effect = ollama.ResponseError("out of memory", status_code=500)

        res = model.analyze_image(self.img_path, "Describe.")
        self.assertEqual(model._client.chat.call_count, 1)
        self.assertEqual(model.cpu_fallback_count, 0)
        self.assertIn("out of memory", res)

    def test_non_gpu_errors_do_not_trigger_fallback(self):
        non_gpu_errors = [
            ollama.ResponseError("model 'moondream' not found", status_code=404),
            ollama.ResponseError("unauthorized", status_code=401),
            ollama.ResponseError("forbidden", status_code=403),
            ollama.ResponseError("failed to decode image", status_code=400),
            ollama.ResponseError("malformed request", status_code=422),
            ollama.ResponseError("internal server error", status_code=500),
            ConnectionError("connection refused"),
            TimeoutError("request timed out"),
        ]
        for err in non_gpu_errors:
            self.assertFalse(_is_gpu_allocation_error(err), f"Unexpected GPU match for {err!r}")
            model = OllamaVisionModel(
                model_name="moondream",
                options={"keep_alive": "2m"},
                memory_checker=lambda: 4096.0,
            )
            model._client = MagicMock()
            model._client.chat.side_effect = err
            res = model.analyze_image(self.img_path, "Describe.")
            self.assertTrue(res.startswith("Vision Error:"))
            self.assertEqual(model._client.chat.call_count, 1, f"Must not retry for {err!r}")
            self.assertEqual(model.cpu_fallback_count, 0)

    def test_concurrent_cpu_fallbacks_are_serialized(self):
        model = OllamaVisionModel(
            model_name="moondream",
            options={"keep_alive": "2m"},
            memory_checker=lambda: 4096.0,
        )
        lock = threading.Lock()
        active_cpu_retries = 0
        max_concurrent_cpu_retries = 0
        first_cpu_entered = threading.Event()
        release_cpu = threading.Event()

        def fake_chat(*args, **kwargs):
            nonlocal active_cpu_retries, max_concurrent_cpu_retries
            opts = kwargs.get("options", {})
            if opts.get("num_gpu") == 0:
                with lock:
                    active_cpu_retries += 1
                    max_concurrent_cpu_retries = max(max_concurrent_cpu_retries, active_cpu_retries)
                first_cpu_entered.set()
                release_cpu.wait(timeout=2.0)
                with lock:
                    active_cpu_retries -= 1
                return _make_chat_response("ok cpu")
            raise ollama.ResponseError("CUDA out of memory", status_code=500)

        model._client = MagicMock()
        model._client.chat.side_effect = fake_chat

        results = []
        t1 = threading.Thread(target=lambda: results.append(model.analyze_image(self.img_path, "1")))
        t2 = threading.Thread(target=lambda: results.append(model.analyze_image(self.img_path, "2")))
        t1.start()
        self.assertTrue(first_cpu_entered.wait(timeout=2.0))
        t2.start()
        time.sleep(0.1)
        release_cpu.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)

        self.assertEqual(results, ["ok cpu", "ok cpu"])
        self.assertEqual(max_concurrent_cpu_retries, 1)

    def test_invalid_and_missing_images_never_call_chat(self):
        model = OllamaVisionModel(model_name="moondream", memory_checker=lambda: 4096.0)
        model._client = MagicMock()
        empty_path = os.path.join(self._tmp.name, "empty.jpg")
        Path(empty_path).write_bytes(b"")

        self.assertTrue(model.analyze_image("", "x").startswith("Vision Error:"))
        self.assertTrue(model.analyze_image(os.path.join(self._tmp.name, "missing.jpg"), "x").startswith("Vision Error:"))
        self.assertTrue(model.analyze_image(empty_path, "x").startswith("Vision Error:"))
        model._client.chat.assert_not_called()

    def test_availability_cache_ttl_and_false_not_cached(self):
        model = OllamaVisionModel(model_name="moondream", availability_ttl_seconds=0.15)
        model._client = MagicMock()
        model._client.list.return_value = _make_list_response("moondream:latest", "gemma3:1b")

        self.assertTrue(model.is_available())
        self.assertTrue(model.is_available())
        self.assertEqual(model._client.list.call_count, 1)

        # force_refresh bypasses cache.
        self.assertTrue(model.is_available(force_refresh=True))
        self.assertEqual(model._client.list.call_count, 2)

        # TTL expiration triggers refresh.
        time.sleep(0.2)
        self.assertTrue(model.is_available())
        self.assertEqual(model._client.list.call_count, 3)

        # Failures must never be cached.
        model.invalidate_availability_cache()
        model._client.list.side_effect = ConnectionError("down")
        self.assertFalse(model.is_available())
        self.assertFalse(model.is_available())
        self.assertEqual(model._client.list.call_count, 5)

        # Recovery detected immediately.
        model._client.list.side_effect = None
        model._client.list.return_value = _make_list_response("moondream:latest")
        self.assertTrue(model.is_available())

    def test_availability_cache_concurrent_dedup(self):
        model = OllamaVisionModel(model_name="moondream", availability_ttl_seconds=30.0)
        call_count = 0
        count_lock = threading.Lock()
        barrier = threading.Barrier(4)

        def slow_list():
            nonlocal call_count
            with count_lock:
                call_count += 1
            time.sleep(0.08)
            return _make_list_response("moondream:latest")

        model._client = MagicMock()
        model._client.list.side_effect = slow_list

        results = []
        def worker():
            barrier.wait()
            results.append(model.is_available())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=2.0)

        self.assertEqual(results, [True, True, True, True])
        self.assertEqual(call_count, 1)

    def test_availability_cache_invalidated_only_on_relevant_errors(self):
        model = OllamaVisionModel(
            model_name="moondream",
            availability_ttl_seconds=30.0,
            memory_checker=lambda: 4096.0,
        )
        model._client = MagicMock()
        model._client.list.return_value = _make_list_response("moondream:latest")
        self.assertTrue(model.is_available())
        self.assertEqual(model._client.list.call_count, 1)

        # Invalid image (400) should NOT bust cache.
        model._client.chat.side_effect = ollama.ResponseError("failed to decode image", status_code=400)
        model.analyze_image(self.img_path, "x")
        self.assertTrue(model.is_available())
        self.assertEqual(model._client.list.call_count, 1)

        # Model not found (404) SHOULD bust cache.
        model._client.chat.side_effect = ollama.ResponseError("model not found", status_code=404)
        model.analyze_image(self.img_path, "x")
        self.assertTrue(model.is_available())
        self.assertEqual(model._client.list.call_count, 2)

        # ConnectionError SHOULD bust cache.
        model._client.chat.side_effect = ConnectionError("connection refused")
        model.analyze_image(self.img_path, "x")
        self.assertTrue(model.is_available())
        self.assertEqual(model._client.list.call_count, 3)

    def test_unload_waits_for_active_inference_and_is_idempotent(self):
        model = OllamaVisionModel(model_name="moondream", memory_checker=lambda: 4096.0)
        entered = threading.Event()
        release = threading.Event()

        def blocking_chat(*args, **kwargs):
            entered.set()
            release.wait(timeout=2.0)
            return _make_chat_response("done")

        model._client = MagicMock()
        model._client.chat.side_effect = blocking_chat

        t = threading.Thread(target=model.analyze_image, args=(self.img_path, "slow"))
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))

        # Active inference must prevent unload on short timeout.
        self.assertFalse(model.unload(timeout=0.05))
        model._client.generate.assert_not_called()

        release.set()
        t.join(timeout=2.0)

        # Now unload succeeds once and only targets moondream.
        self.assertTrue(model.unload(timeout=1.0, closing=True))
        model._client.generate.assert_called_once_with(model="moondream", prompt="", keep_alive=0)

        # Idempotent second call does not hit Ollama again.
        self.assertTrue(model.unload(timeout=1.0, closing=True))
        self.assertEqual(model._client.generate.call_count, 1)

        # After closing=True, new inference is refused safely.
        self.assertIn("shutting down", model.analyze_image(self.img_path, "after close"))


class TestPhase3Step2BridgeShutdown(unittest.TestCase):
    """Tests for ARISBridge ownership-aware shutdown and camera release."""

    def test_shutdown_unloads_owned_vision_model_only_once(self):
        vision_model = MagicMock()
        vision_agent = types.SimpleNamespace(vision_model=vision_model)
        camera = MagicMock()
        bridge = ARISBridge()
        bridge._vision_agent = vision_agent
        bridge._camera = camera
        bridge._owns_vision_model = True
        bridge._initialized = True

        bridge.shutdown()
        vision_model.unload.assert_called_once_with(timeout=2.0, closing=True)
        camera.release.assert_called_once()

        # Idempotent second shutdown does not double-unload.
        bridge.shutdown()
        self.assertEqual(vision_model.unload.call_count, 1)

    def test_shutdown_does_not_unload_externally_injected_vision_model(self):
        vision_model = MagicMock()
        vision_agent = types.SimpleNamespace(vision_model=vision_model)
        orch = types.SimpleNamespace(vision_agent=vision_agent, media_agent=None, close=MagicMock())
        bridge = ARISBridge(orchestrator=orch)
        self.assertFalse(bridge._owns_vision_model)

        bridge.shutdown()
        vision_model.unload.assert_not_called()
        orch.close.assert_called_once()


class TestPhase3Step2CameraRotation(unittest.TestCase):
    """Tests for in-memory OpenCV right-angle rotation parity with PIL."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # Asymmetric gradient frame so any wrong orientation immediately fails pixel comparison.
        frame = np.zeros((48, 64, 3), dtype=np.uint8)
        frame[0:12, 0:20] = (0, 0, 255)      # top-left red (BGR)
        frame[0:12, 44:64] = (0, 255, 0)     # top-right green
        frame[36:48, 0:20] = (255, 0, 0)     # bottom-left blue
        frame[36:48, 44:64] = (0, 255, 255)  # bottom-right yellow
        self.source_frame = frame

    def tearDown(self):
        self._tmp.cleanup()

    def _capture_with_rotation(self, angle: int):
        out_path = os.path.join(self._tmp.name, f"rot_{angle}.png")
        fake_cap = MagicMock()
        fake_cap.isOpened.return_value = True
        fake_cap.read.return_value = (True, self.source_frame.copy())

        cam = SystemCamera(device_index=0, rotation=angle, default_path=out_path)
        cam._capture = fake_cap
        with patch("shutil.which", return_value=None), patch("cv2.VideoCapture", return_value=fake_cap):
            result = cam.capture_frame(output_path=out_path)
        self.assertEqual(result, out_path)
        return out_path

    def test_right_angle_rotations_match_pil_without_invoking_pil(self):
        rgb = cv2.cvtColor(self.source_frame, cv2.COLOR_BGR2RGB)
        pil_src = Image.fromarray(rgb)

        for angle in (0, 90, 180, 270):
            with patch("PIL.Image.open", side_effect=AssertionError("PIL must not be used for right-angle rotations")):
                out_path = self._capture_with_rotation(angle)
            got = cv2.imread(out_path)
            expected_rgb = np.array(pil_src.rotate(angle, expand=True))
            expected_bgr = cv2.cvtColor(expected_rgb, cv2.COLOR_RGB2BGR)
            self.assertEqual(got.shape, expected_bgr.shape, f"Shape mismatch for angle={angle}")
            self.assertTrue(np.array_equal(got, expected_bgr), f"Pixel mismatch for angle={angle}")

    def test_arbitrary_angle_uses_pil_fallback(self):
        out_path = self._capture_with_rotation(45)
        img = cv2.imread(out_path)
        self.assertIsNotNone(img)
        # Expanding a 64x48 image rotated by 45 degrees produces larger bounding box.
        self.assertGreater(img.shape[0], 48)
        self.assertGreater(img.shape[1], 64)


if __name__ == "__main__":
    unittest.main()
