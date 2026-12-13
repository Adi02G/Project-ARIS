import wave
import numpy as np
from pathlib import Path

folder = Path("scratch/stt_experiment_fixtures")

for path in sorted(folder.glob("*.wav")):
    with wave.open(str(path), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16)
        rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) if len(audio) else 0
        peak = int(np.max(np.abs(audio.astype(np.int32)))) if len(audio) else 0
        duration = wav.getnframes() / wav.getframerate()
        valid = (
            wav.getnchannels() == 1
            and wav.getframerate() == 16000
            and wav.getsampwidth() == 2
        )
        print(
            f"{path.name}: {duration:.2f}s, "
            f"{wav.getframerate()}Hz, {wav.getnchannels()}ch, "
            f"{wav.getsampwidth()*8}-bit, peak={peak}, RMS={rms:.2f}, "
            f"format={'OK' if valid else 'INVALID'}"
        )
