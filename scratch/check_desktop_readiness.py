import sys
import os
import json

sys.path.insert(0, os.path.abspath("."))

def check_all():
    results = {}
    
    # 1. Check Config
    try:
        with open("config.json", "r") as f:
            cfg = json.load(f)
        results["config"] = f"OK (model={cfg.get('text_model')})"
    except Exception as e:
        results["config"] = f"FAILED: {e}"

    # 2. Check Wake Word Model
    try:
        from agents.audio_agent import AudioAgent
        agent = AudioAgent(
            voice_model="piper/en_GB-semaine-medium.onnx",
            wake_word_model="./wakeword.onnx",
            wake_word_threshold=0.5
        )
        agent.load_wake_word()
        results["wake_word"] = f"OK (model loaded, threshold=0.5)"
    except Exception as e:
        results["wake_word"] = f"FAILED: {e}"

    # 3. Check Piper TTS
    try:
        wav_path = agent.synthesize_wav("Hello, ARIS is ready.")
        size = os.path.getsize(wav_path) if wav_path and os.path.exists(wav_path) else 0
        results["piper_tts"] = f"OK (synthesized {size} bytes to {wav_path})"
    except Exception as e:
        results["piper_tts"] = f"FAILED: {e}"

    # 4. Check Ollama LLM
    try:
        import ollama
        resp = ollama.chat(
            model=cfg.get("text_model", "gemma3:1b"),
            messages=[{"role": "user", "content": "Reply with 'ARIS LLM OK' and nothing else."}]
        )
        results["ollama_llm"] = f"OK ({resp['message']['content'].strip()})"
    except Exception as e:
        results["ollama_llm"] = f"FAILED: {e}"

    # 5. Check Audio Devices
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        default_in = sd.default.device[0]
        default_out = sd.default.device[1]
        results["audio_devices"] = f"OK (default in={default_in}: {devices[default_in]['name']}, out={default_out}: {devices[default_out]['name']})"
    except Exception as e:
        results["audio_devices"] = f"FAILED: {e}"

    # 6. Check Camera
    try:
        from tools.camera import SystemCamera
        cam = SystemCamera(rotation=0, default_path="scratch/cam_test.jpg")
        cap_path = cam.capture("scratch/cam_test.jpg")
        results["camera"] = f"OK (captured to {cap_path})"
    except Exception as e:
        results["camera"] = f"FAILED/SKIPPED: {e}"

    print(json.dumps(results, indent=2))

if __name__ == "__main__":
    check_all()

