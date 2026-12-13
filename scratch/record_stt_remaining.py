import sounddevice as sd
import wave
import numpy as np
from pathlib import Path

OUT = Path("scratch/stt_experiment_fixtures")
OUT.mkdir(parents=True, exist_ok=True)

# Use the same microphone device that produced the clear sample.
DEVICE = 2
RATE = 16000
CHANNELS = 1

samples = [
    ("cat1_karnataka_cm_2.wav",
     "Tell me about the Chief Minister of Karnataka and the state government."),
    ("cat2_bengaluru_weather.wav",
     "What is the current weather forecast for Bengaluru?"),
    ("cat2_north_dakota_gov.wav",
     "Who is the governor of North Dakota?"),
    ("cat2_biology_dev.wav",
     "What is the latest development in biology?"),
    ("cat2_api_design.wav",
     "How should the frontend communicate with the API?"),
    ("cat3_unrelated_timer.wav",
     "Set a timer for fifteen minutes and remind me to call John."),
]

def save_wav(path, audio):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(CHANNELS)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(audio.tobytes())

print("Selected microphone:")
print(sd.query_devices(DEVICE))

for filename, phrase in samples:
    print("\n----------------------------------------")
    print("File:", filename)
    print("Speak:", phrase)
    input("Press Enter, then speak the sentence once...")
    audio = sd.rec(
        int(7 * RATE), samplerate=RATE, channels=CHANNELS,
        dtype="int16", device=DEVICE
    )
    sd.wait()
    save_wav(OUT / filename, audio)
    peak = int(np.max(np.abs(audio.astype(np.int32))))
    rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
    print(f"Saved. Peak={peak}, RMS={rms:.2f}")

print("\nNow record 4 seconds of silence.")
input("Press Enter and remain quiet...")
silence = sd.rec(
    int(4 * RATE), samplerate=RATE, channels=CHANNELS,
    dtype="int16", device=DEVICE
)
sd.wait()
save_wav(OUT / "cat4_ambient_silence.wav", silence)
peak = int(np.max(np.abs(silence.astype(np.int32))))
rms = float(np.sqrt(np.mean(silence.astype(np.float64) ** 2)))
print(f"Silence saved. Peak={peak}, RMS={rms:.2f}")
print("\nRecording session complete.")
