import sounddevice as sd
import wave
import numpy as np
from pathlib import Path

OUT = Path("scratch/stt_experiment_fixtures")
OUT.mkdir(parents=True, exist_ok=True)

print("Available audio devices:")
print(sd.query_devices())

device = sd.default.device[0]
print(f"\nDefault microphone device: {device}")

input("\nPress Enter when ready to record.")
print('\nSpeak this sentence once:')
print('"Who is the chief minister of Karnataka?"')
input("Press Enter, then immediately speak. Recording lasts 6 seconds...")

audio = sd.rec(
    int(6 * 16000),
    samplerate=16000,
    channels=1,
    dtype="int16",
    device=device
)
sd.wait()

path = OUT / "cat1_karnataka_cm_1.wav"
with wave.open(str(path), "wb") as wav:
    wav.setnchannels(1)
    wav.setsampwidth(2)
    wav.setframerate(16000)
    wav.writeframes(audio.tobytes())

peak = int(np.max(np.abs(audio.astype(np.int32))))
print(f"\nSaved: {path}")
print("Format: mono, 16000 Hz, 16-bit PCM")
print(f"Peak amplitude: {peak}")
if peak == 0:
    print("WARNING: Recording is silent. Check the microphone.")
else:
    print("Recording captured. Play it back to verify the words.")
