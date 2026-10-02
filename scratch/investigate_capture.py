import os
import sys
import wave
import math
import json
import numpy as np
import sounddevice as sd

OUTPUT_DIR = r"scratch\audio_diagnostic"
WAV_FILES = {
    "Test B": os.path.join(OUTPUT_DIR, "test_B.wav"),
    "Test C": os.path.join(OUTPUT_DIR, "test_C.wav"),
    "Test D": os.path.join(OUTPUT_DIR, "test_D.wav"),
}

print("=" * 80)
print("1. DIRECT RAW WAV FILE INSPECTION (test_B.wav, test_C.wav, test_D.wav)")
print("=" * 80)

thresholds = [0.001, 0.005, 0.01, 0.02, 0.05, 0.1]
wav_data = {}

for label, path in WAV_FILES.items():
    if not os.path.exists(path):
        print(f"[ERROR] {label} WAV file not found at {path}")
        continue
    
    with wave.open(path, "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)
    
    # 16-bit PCM signed integer
    int_samples = np.frombuffer(raw_bytes, dtype=np.int16)
    float_samples = int_samples.astype(np.float32) / 32767.0
    abs_samples = np.abs(float_samples)
    
    rms = float(np.sqrt(np.mean(float_samples ** 2)))
    peak = float(np.max(abs_samples))
    min_val = float(np.min(float_samples))
    max_val = float(np.max(float_samples))
    duration = n_frames / framerate
    
    wav_data[label] = {
        "float_samples": float_samples,
        "framerate": framerate,
        "n_frames": n_frames,
        "duration": duration,
        "rms": rms,
        "peak": peak,
        "min": min_val,
        "max": max_val,
    }
    
    print(f"\n--- {label} ({os.path.basename(path)}) ---")
    print(f"  Sample Rate:        {framerate} Hz")
    print(f"  Channels:           {n_channels}")
    print(f"  Sample Width:       {sampwidth} bytes (16-bit PCM)")
    print(f"  Number of Samples:  {n_frames}")
    print(f"  Duration:           {duration:.3f} s")
    print(f"  RMS:                {rms:.6f} ({20.0 * math.log10(rms + 1e-12):.2f} dBFS)")
    print(f"  Peak:               {peak:.6f} ({20.0 * math.log10(peak + 1e-12):.2f} dBFS)")
    print(f"  Min / Max:          {min_val:.6f} / {max_val:.6f}")
    print("  Percentage of samples with amplitude > threshold:")
    for th in thresholds:
        pct = float(np.mean(abs_samples > th) * 100.0)
        print(f"    > {th:.3f}:  {pct:6.2f}%")

print("\n" + "=" * 80)
print("2. ANALYZE TEST D IN 1-SECOND TIME WINDOWS")
print("=" * 80)

if "Test D" in wav_data:
    d_samples = wav_data["Test D"]["float_samples"]
    sr = wav_data["Test D"]["framerate"]
    total_sec = int(np.ceil(len(d_samples) / sr))
    
    print(f"{'Second':<8} | {'RMS':<10} | {'RMS (dBFS)':<12} | {'Peak':<10} | {'Peak (dBFS)':<12} | {'Est Noise Floor':<16} | {'Speech-Energy Indication'}")
    print("-" * 95)
    
    # Estimate overall noise floor of Test D from the 10th percentile of 50ms blocks
    chunk_50ms = int(sr * 0.05)
    sub_energies = [np.sqrt(np.mean(d_samples[i:i+chunk_50ms]**2)) for i in range(0, len(d_samples), chunk_50ms) if i+chunk_50ms <= len(d_samples)]
    d_noise_floor = float(np.percentile(sub_energies, 10)) if sub_energies else 0.0001
    
    for s in range(total_sec):
        start_idx = s * sr
        end_idx = min((s + 1) * sr, len(d_samples))
        w = d_samples[start_idx:end_idx]
        if len(w) == 0:
            continue
        w_rms = float(np.sqrt(np.mean(w ** 2)))
        w_peak = float(np.max(np.abs(w)))
        w_rms_dbfs = 20.0 * math.log10(w_rms + 1e-12)
        w_peak_dbfs = 20.0 * math.log10(w_peak + 1e-12)
        
        # Check if RMS > 2x noise floor or peak > 3x noise floor
        if w_rms > d_noise_floor * 2.5:
            speech_ind = "POSSIBLE WEAK SPEECH (RMS elevated)"
        elif w_peak > d_noise_floor * 4.0:
            speech_ind = "TRANSIENT / WEAK PEAK"
        else:
            speech_ind = "NOISE ONLY / FLAT (No speech)"
            
        print(f"{s:>2} - {s+1:<2} s | {w_rms:<10.6f} | {w_rms_dbfs:<12.2f} | {w_peak:<10.6f} | {w_peak_dbfs:<12.2f} | {d_noise_floor:<16.6f} | {speech_ind}")

print("\n" + "=" * 80)
print("3. COMPARE TEST C (Noise Only) vs TEST D (Voice + Noise)")
print("=" * 80)

if "Test C" in wav_data and "Test D" in wav_data:
    c_samples = wav_data["Test C"]["float_samples"]
    d_samples = wav_data["Test D"]["float_samples"]
    
    print(f"Metric                    | Test C (Noise Only)   | Test D (Voice + Noise)| Difference (D - C)")
    print("-" * 80)
    print(f"RMS                       | {wav_data['Test C']['rms']:<21.6f} | {wav_data['Test D']['rms']:<21.6f} | {wav_data['Test D']['rms'] - wav_data['Test C']['rms']:+.6f}")
    print(f"RMS (dBFS)                | {20*math.log10(wav_data['Test C']['rms']+1e-12):<21.2f} | {20*math.log10(wav_data['Test D']['rms']+1e-12):<21.2f} | {20*math.log10(wav_data['Test D']['rms']+1e-12) - 20*math.log10(wav_data['Test C']['rms']+1e-12):+.2f} dB")
    print(f"Peak                      | {wav_data['Test C']['peak']:<21.6f} | {wav_data['Test D']['peak']:<21.6f} | {wav_data['Test D']['peak'] - wav_data['Test C']['peak']:+.6f}")
    print(f"Peak (dBFS)               | {20*math.log10(wav_data['Test C']['peak']+1e-12):<21.2f} | {20*math.log10(wav_data['Test D']['peak']+1e-12):<21.2f} | {20*math.log10(wav_data['Test D']['peak']+1e-12) - 20*math.log10(wav_data['Test C']['peak']+1e-12):+.2f} dB")
    
    # Spectrum / frequency distribution check
    c_fft = np.abs(np.fft.rfft(c_samples[:44100*10]))
    d_fft = np.abs(np.fft.rfft(d_samples[:44100*10]))
    freqs = np.fft.rfftfreq(44100 * 10, d=1/44100)
    
    # Human speech band: 300 Hz - 3400 Hz
    speech_mask = (freqs >= 300) & (freqs <= 3400)
    c_speech_band_energy = float(np.sum(c_fft[speech_mask] ** 2))
    d_speech_band_energy = float(np.sum(d_fft[speech_mask] ** 2))
    print(f"Speech Band Energy (300-3400Hz)| {c_speech_band_energy:<21.2e} | {d_speech_band_energy:<21.2e} | Ratio D/C: {d_speech_band_energy / (c_speech_band_energy + 1e-12):.2f}x")

print("\n" + "=" * 80)
print("4. CHECK RECORDING DEVICE INFORMATION & SETTINGS")
print("=" * 80)

devices = sd.query_devices()
print(f"Total audio devices: {len(devices)}")
default_input = sd.default.device[0]
print(f"Default sounddevice input device index: {default_input}")

for idx, dev in enumerate(devices):
    if dev.get("max_input_channels", 0) > 0:
        is_def = " [DEFAULT INPUT]" if idx == default_input else ""
        print(f"Device [{idx}]: {dev.get('name')}{is_def}")
        print(f"    Host API:              {dev.get('hostapi')} ({sd.query_hostapis(dev.get('hostapi')).get('name')})")
        print(f"    Max Input Channels:    {dev.get('max_input_channels')}")
        print(f"    Default Sample Rate:   {dev.get('default_samplerate')} Hz")
        print(f"    Default Latency (L/H): {dev.get('default_low_input_latency')} / {dev.get('default_high_input_latency')}")

print("\n" + "=" * 80)
print("5. SOFTWARE GAIN & PIPELINE TRACE")
print("=" * 80)
print("""
PIPELINE STAGES IN AudioAgent / audio_hearing_diagnostic.py:
1. RAW Capture:
   sd.InputStream(device=input_device, samplerate=44100, channels=1, dtype='float32')
   -> indata array of shape (blocksize, 1) in float32
2. VAD Evaluation:
   vad_observer.process_chunk(chunk)
   Calculates chunk RMS: vol = np.sqrt(np.mean(chunk**2))
   NOTICE: VAD uses RAW float32 samples directly! GAIN IS NOT APPLIED TO VAD!
3. Audio Normalization & Gain Boost (in AudioAgent.save_audio_buffer / record_test_audio):
   peak = np.max(np.abs(raw_audio))
   if peak > 0 and peak < 0.35:
       boost = min(0.70 / peak, 8.0)
       audio_for_norm = raw_audio * boost
   pcm_data = (audio_for_norm * 32767).astype(np.int16)
   save_wav(pcm_data)
4. Faster-Whisper Input:
   Takes the saved 16-bit PCM WAV (which HAS the boost applied!)
""")
