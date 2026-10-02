import os
import sys
import time
import math
import wave
import json
import argparse
import numpy as np
import sounddevice as sd

sys.stdout.reconfigure(encoding='utf-8')

OUTPUT_DIR = r"scratch\audio_diagnostic"
os.makedirs(OUTPUT_DIR, exist_ok=True)
WAV_PATH = os.path.join(OUTPUT_DIR, "test_controlled.wav")

TARGET_TEXT = "ARIS this is a controlled microphone test. I am speaking continuously while background noise is present. The purpose is to determine whether my voice is actually reaching the raw audio input."

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--duration", type=float, default=10.0)
    args = parser.parse_args()

    # Preload Whisper
    print("=" * 76)
    print("  ARIS CONTROLLED MICROPHONE TEST (UNCONDITIONAL 10s CAPTURE)")
    print("  DIAGNOSTIC ONLY — NO PRODUCTION CODE MODIFIED")
    print("=" * 76)
    
    # Query device
    input_device = 1  # Microphone Array (2- Intel Smart Sound Technology)
    dev_info = sd.query_devices(input_device)
    samplerate = 44100
    
    print(f"Device:      [{input_device}] {dev_info['name']}")
    print(f"Sample Rate: {samplerate} Hz (Channels: 1)")
    print(f"Duration:    {args.duration} seconds (Unconditional — NO VAD cutoff)")
    print("-" * 76)
    print(f"TARGET TEXT TO SPEAK CONTINUOUSLY:")
    print(f'"{TARGET_TEXT}"')
    print("-" * 76)

    from faster_whisper import WhisperModel
    print("[INIT] Loading Faster-Whisper tiny.en...", flush=True)
    whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    print("[INIT] Faster-Whisper ready.\n", flush=True)

    print(f"Starting in {args.countdown} seconds:")
    for c in range(args.countdown, 0, -1):
        print(f"[{c}...] ", end="", flush=True)
        time.sleep(1)
    print("\n>>> RECORDING ACTIVE NOW! SPEAK CONTINUOUSLY WITH BACKGROUND NOISE ON! <<<\n", flush=True)

    # Record 10 seconds unconditionally
    n_samples = int(args.duration * samplerate)
    raw_data = sd.rec(n_samples, samplerate=samplerate, channels=1, device=input_device, dtype='float32')
    
    # Show live progress
    t0 = time.time()
    while sd.get_stream().active:
        elapsed = time.time() - t0
        sd.sleep(100)
    
    sd.wait()
    raw_audio = raw_data.flatten()
    raw_audio = np.nan_to_num(raw_audio, nan=0.0, posinf=0.0, neginf=0.0)

    print(f"[CAPTURE] Finished recording {len(raw_audio)} samples ({len(raw_audio)/samplerate:.2f}s).", flush=True)

    # Compute raw metrics
    abs_audio = np.abs(raw_audio)
    raw_rms = float(np.sqrt(np.mean(raw_audio ** 2)))
    raw_peak = float(np.max(abs_audio))
    min_val = float(np.min(raw_audio))
    max_val = float(np.max(raw_audio))
    raw_rms_dbfs = 20.0 * math.log10(raw_rms + 1e-12)
    raw_peak_dbfs = 20.0 * math.log10(raw_peak + 1e-12)

    # Noise floor from quietest 50ms chunks
    chunk_50ms = int(samplerate * 0.05)
    n_chunks = len(raw_audio) // chunk_50ms
    chunk_energies = [float(np.sqrt(np.mean(raw_audio[i*chunk_50ms:(i+1)*chunk_50ms]**2))) for i in range(n_chunks)]
    noise_floor_est = float(np.percentile(chunk_energies, 10)) if chunk_energies else 0.0001
    noise_floor_dbfs = 20.0 * math.log10(noise_floor_est + 1e-12)
    snr_db = 20.0 * math.log10(max(raw_rms, 1e-12) / max(noise_floor_est, 1e-12)) if raw_peak > noise_floor_est * 1.5 else 0.0

    # Save normalized WAV (same logic as AudioAgent.save_audio_buffer)
    audio_for_norm = raw_audio.copy()
    boost = 1.0
    if raw_peak > 0 and raw_peak < 0.35:
        boost = min(0.70 / raw_peak, 8.0)
        audio_for_norm = audio_for_norm * boost
    audio_for_norm = np.clip(audio_for_norm, -1.0, 1.0)
    pcm_data = (audio_for_norm * 32767).astype(np.int16)

    with wave.open(WAV_PATH, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(samplerate)
        wf.writeframes(pcm_data.tobytes())

    print(f"\n[METRICS] RAW AUDIO METRICS (BEFORE GAIN):")
    print(f"  Raw RMS:             {raw_rms:.6f} ({raw_rms_dbfs:.2f} dBFS)")
    print(f"  Raw Peak:            {raw_peak:.6f} ({raw_peak_dbfs:.2f} dBFS)")
    print(f"  Min / Max:           {min_val:.6f} / {max_val:.6f}")
    print(f"  Noise Floor Est:     {noise_floor_est:.6f} ({noise_floor_dbfs:.2f} dBFS)")
    print(f"  Estimated SNR:       {snr_db:.2f} dB")
    print(f"  Software Gain Boost: {boost:.2f}x (saved to {WAV_PATH})")

    # Percentage above thresholds on RAW audio
    print(f"\n[DISTRIBUTION] Percentage of RAW samples above thresholds:")
    for th in [0.001, 0.005, 0.01, 0.02, 0.05, 0.1]:
        pct = float(np.mean(abs_audio > th) * 100.0)
        print(f"  > {th:.3f}: {pct:6.2f}%")

    # 1-second window breakdown
    print(f"\n[WINDOWS] 1-Second Time Windows Breakdown (RAW audio):")
    print(f"{'Second':<8} | {'RMS':<10} | {'RMS (dBFS)':<12} | {'Peak':<10} | {'Peak (dBFS)':<12} | {'Indication'}")
    print("-" * 76)
    total_sec = int(np.ceil(len(raw_audio) / samplerate))
    for s in range(total_sec):
        w = raw_audio[s * samplerate : (s + 1) * samplerate]
        if len(w) == 0:
            continue
        w_rms = float(np.sqrt(np.mean(w ** 2)))
        w_peak = float(np.max(np.abs(w)))
        w_rms_dbfs = 20.0 * math.log10(w_rms + 1e-12)
        w_peak_dbfs = 20.0 * math.log10(w_peak + 1e-12)
        if w_rms > noise_floor_est * 2.5:
            ind = "SPEECH ACTIVE (RMS elevated)"
        elif w_peak > noise_floor_est * 4.0:
            ind = "SPEECH TRANSIENT / PEAK"
        else:
            ind = "NOISE ONLY / FLAT"
        print(f"{s:>2} - {s+1:<2} s | {w_rms:<10.6f} | {w_rms_dbfs:<12.2f} | {w_peak:<10.6f} | {w_peak_dbfs:<12.2f} | {ind}")

    # Transcribe with Whisper
    print(f"\n[WHISPER] Transcribing {WAV_PATH}...", flush=True)
    seg_vad, _ = whisper_model.transcribe(WAV_PATH, condition_on_previous_text=False, vad_filter=True)
    t_vad = " ".join(s.text for s in seg_vad).strip()

    seg_raw, _ = whisper_model.transcribe(WAV_PATH, condition_on_previous_text=False, vad_filter=False)
    t_raw = " ".join(s.text for s in seg_raw).strip()

    print(f"\n[TRANSCRIPT]:")
    print(f"  vad_filter=True:  \"{t_vad}\"")
    print(f"  vad_filter=False: \"{t_raw}\"")

    # Word retention
    exp_words = [w.strip(".,!?:;\"'()[]").lower() for w in TARGET_TEXT.split() if w.strip()]
    act_words = [w.strip(".,!?:;\"'()[]").lower() for w in t_vad.split() if w.strip()]
    missing = [w for w in exp_words if w not in act_words]
    retention = (len([w for w in exp_words if w in act_words]) / max(len(exp_words), 1)) * 100.0

    print(f"  Expected Word Count: {len(exp_words)}")
    print(f"  Actual Word Count:   {len(act_words)}")
    print(f"  Word Retention:      {retention:.1f}%")
    if missing:
        print(f"  Missing Words Sample: {missing[:10]}")

    # Save summary JSON
    summary = {
        "raw_rms": raw_rms,
        "raw_rms_dbfs": raw_rms_dbfs,
        "raw_peak": raw_peak,
        "raw_peak_dbfs": raw_peak_dbfs,
        "noise_floor_est": noise_floor_est,
        "snr_db": snr_db,
        "gain_boost": boost,
        "t_vad": t_vad,
        "t_raw": t_raw,
        "word_retention_pct": retention,
        "missing_words": missing
    }
    with open(os.path.join(OUTPUT_DIR, "controlled_test_results.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"\n[DONE] Controlled test complete. Results saved to scratch\\audio_diagnostic\\controlled_test_results.json")

if __name__ == "__main__":
    main()
