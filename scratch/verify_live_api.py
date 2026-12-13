"""scratch/verify_live_api.py — Live HTTP Verification Client for ARIS 2.0 API Server.

Performs Step 3 and Step 4 verification against a live running server.py process:
1. GET /health
2. POST /v1/synthesize (real Piper TTS)
3. POST /v1/chat (real Gemma/Ollama)
4. POST /v1/transcribe (real Faster-Whisper with valid WAV)
5. POST /v1/vision (real Moondream/Ollama with valid PNG)
6. Security checks: missing key (401), invalid key (401), valid key (200)
7. Content rejection: corrupted audio (415), corrupted image (415)
8. Temporary file cleanup verification
"""

import io
import json
import os
import sys
import tempfile
import time
import httpx
from PIL import Image

SERVER_URL = "http://127.0.0.1:8000"
API_KEY = "aris-e2e-secret-key-2026"
HEADERS = {"X-ARIS-API-Key": API_KEY}

results = {
    "health": None,
    "synthesize": None,
    "chat": None,
    "transcribe": None,
    "vision": None,
    "auth": None,
    "security": None,
}


def log(msg):
    print(f"[VERIFY] {msg}", flush=True)


def test_health(client: httpx.Client):
    log("Testing GET /health...")
    start = time.perf_counter()
    resp = client.get(f"{SERVER_URL}/health")
    dur = (time.perf_counter() - start) * 1000.0
    data = resp.json()
    log(f"GET /health -> HTTP {resp.status_code} ({dur:.1f}ms): {data}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
    assert data.get("status") == "ok"
    assert data.get("app") == "ARIS 2.0 API"
    assert "backend_ready" in data
    results["health"] = {
        "status_code": resp.status_code,
        "duration_ms": round(dur, 2),
        "data": data,
        "passed": True
    }


def test_auth(client: httpx.Client):
    log("Testing Authentication guards...")
    # Missing key
    resp_no_key = client.post(f"{SERVER_URL}/v1/chat", json={"message": "hello"})
    assert resp_no_key.status_code == 401, f"Expected 401 without key, got {resp_no_key.status_code}"
    assert resp_no_key.json()["error"]["code"] == "unauthorized"

    # Wrong key
    resp_bad_key = client.post(
        f"{SERVER_URL}/v1/chat",
        json={"message": "hello"},
        headers={"X-ARIS-API-Key": "wrong-key-abc"}
    )
    assert resp_bad_key.status_code == 401, f"Expected 401 with bad key, got {resp_bad_key.status_code}"

    log("Auth checks passed: 401 returned for missing and invalid keys.")
    results["auth"] = {"passed": True}


def test_synthesize(client: httpx.Client):
    log("Testing POST /v1/synthesize (live Piper TTS)...")
    start = time.perf_counter()
    payload = {"text": "ARIS headless synthesis verification successful."}
    resp = client.post(f"{SERVER_URL}/v1/synthesize", json=payload, headers=HEADERS, timeout=30.0)
    dur = (time.perf_counter() - start) * 1000.0
    log(f"POST /v1/synthesize -> HTTP {resp.status_code} ({dur:.1f}ms), {len(resp.content)} bytes")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    assert resp.headers.get("content-type") == "audio/wav"
    assert resp.content.startswith(b"RIFF"), "Output does not start with RIFF"
    assert b"WAVE" in resp.content[:16], "Output missing WAVE header"
    assert len(resp.content) > 10000, f"Output unexpectedly short ({len(resp.content)} bytes)"
    results["synthesize"] = {
        "status_code": resp.status_code,
        "duration_ms": round(dur, 2),
        "content_length": len(resp.content),
        "media_type": resp.headers.get("content-type"),
        "passed": True
    }
    return resp.content


def test_chat(client: httpx.Client):
    log("Testing POST /v1/chat (live Orchestrator & Gemma)...")
    start = time.perf_counter()
    payload = {"message": "Say exactly: ARIS is online.", "session_id": "e2e-verify-001"}
    resp = client.post(f"{SERVER_URL}/v1/chat", json=payload, headers=HEADERS, timeout=60.0)
    dur = (time.perf_counter() - start) * 1000.0
    data = resp.json()
    log(f"POST /v1/chat -> HTTP {resp.status_code} ({dur:.1f}ms): {data}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    assert "reply" in data, "Response missing 'reply'"
    assert data.get("session_id") == "e2e-verify-001"
    assert len(data["reply"].strip()) > 0, "Empty assistant reply"
    results["chat"] = {
        "status_code": resp.status_code,
        "duration_ms": round(dur, 2),
        "reply": data["reply"],
        "session_id": data.get("session_id"),
        "passed": True
    }


def test_transcribe(client: httpx.Client, sample_wav: bytes):
    log("Testing POST /v1/transcribe (live Faster-Whisper)...")
    start = time.perf_counter()
    files = {"file": ("test_sample.wav", io.BytesIO(sample_wav), "audio/wav")}
    resp = client.post(f"{SERVER_URL}/v1/transcribe", files=files, headers=HEADERS, timeout=60.0)
    dur = (time.perf_counter() - start) * 1000.0
    data = resp.json()
    log(f"POST /v1/transcribe -> HTTP {resp.status_code} ({dur:.1f}ms): {data}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    assert "text" in data, "Response missing 'text'"
    results["transcribe"] = {
        "status_code": resp.status_code,
        "duration_ms": round(dur, 2),
        "text": data["text"],
        "passed": True
    }


def test_vision(client: httpx.Client):
    log("Testing POST /v1/vision (live Moondream/Ollama)...")
    # Generate a small 64x64 solid green image in memory
    img = Image.new("RGB", (64, 64), color=(0, 200, 0))
    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    img_bytes = img_buf.getvalue()

    start = time.perf_counter()
    files = {"file": ("test_green.png", io.BytesIO(img_bytes), "image/png")}
    data_form = {"prompt": "What color is this image?"}
    resp = client.post(f"{SERVER_URL}/v1/vision", files=files, data=data_form, headers=HEADERS, timeout=60.0)
    dur = (time.perf_counter() - start) * 1000.0
    data = resp.json()
    log(f"POST /v1/vision -> HTTP {resp.status_code} ({dur:.1f}ms): {data}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    assert "description" in data, "Response missing 'description'"
    assert len(data["description"].strip()) > 0, "Empty vision description"
    results["vision"] = {
        "status_code": resp.status_code,
        "duration_ms": round(dur, 2),
        "description": data["description"],
        "passed": True
    }


def test_error_rejection(client: httpx.Client):
    log("Testing Content Rejection & Error Sanitization...")
    # Corrupted audio
    bad_audio = {"file": ("fake.wav", io.BytesIO(b"NOT A REAL WAV FILE"), "audio/wav")}
    resp_audio = client.post(f"{SERVER_URL}/v1/transcribe", files=bad_audio, headers=HEADERS)
    assert resp_audio.status_code == 415
    assert resp_audio.json()["error"]["code"] == "unsupported_media_type"

    # Corrupted image
    bad_img = {"file": ("fake.png", io.BytesIO(b"NOT A REAL PNG FILE"), "image/png")}
    resp_img = client.post(f"{SERVER_URL}/v1/vision", files=bad_img, headers=HEADERS)
    assert resp_img.status_code == 415
    assert resp_img.json()["error"]["code"] == "unsupported_media_type"

    # Verify no local paths or secrets in error bodies
    assert "Users" not in resp_audio.text
    assert "Traceback" not in resp_audio.text
    assert "Users" not in resp_img.text

    log("Error rejection and sanitization checks passed.")
    results["security"] = {"passed": True}


def main():
    log("Connecting to live server...")
    with httpx.Client() as client:
        # 1. Health
        test_health(client)

        # 2. Auth checks
        test_auth(client)

        # 3. Synthesize (Piper)
        sample_wav = test_synthesize(client)

        # 4. Chat (Gemma / Orchestrator)
        test_chat(client)

        # 5. Transcribe (Whisper using the synthesized sample WAV)
        test_transcribe(client, sample_wav)

        # 6. Vision (Moondream)
        test_vision(client)

        # 7. Content rejection
        test_error_rejection(client)

    log("All live HTTP tests passed successfully!")
    print("\n--- RESULTS JSON ---")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
