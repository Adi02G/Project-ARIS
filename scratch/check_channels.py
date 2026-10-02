import sounddevice as sd
import numpy as np
import time

print("=" * 80)
print("CHANNEL BEHAVIOR & INTEL SST ARRAY INVESTIGATION")
print("=" * 80)

# Check all host APIs and devices for the Microphone Array
for i, d in enumerate(sd.query_devices()):
    if "intel" in d["name"].lower() or "microphone array" in d["name"].lower():
        api_name = sd.query_hostapis(d["hostapi"])["name"]
        print(f"Device [{i}]: {d['name']}")
        print(f"  HostAPI: {api_name} (index {d['hostapi']})")
        print(f"  Max Input Channels: {d['max_input_channels']}")
        print(f"  Default Sample Rate: {d['default_samplerate']}")
        print(f"  Default Low/High Latency: {d['default_low_input_latency']} / {d['default_high_input_latency']}")

# Record 3 seconds of stereo (2 channels) from the default device [1] to see if channels differ
print("\nTesting 2-channel capture on Device [1] (Microphone Array)...")
try:
    data = sd.rec(int(44100 * 2), samplerate=44100, channels=2, device=1, dtype='float32')
    sd.wait()
    ch0 = data[:, 0]
    ch1 = data[:, 1]
    ch0_rms = np.sqrt(np.mean(ch0**2))
    ch1_rms = np.sqrt(np.mean(ch1**2))
    ch0_peak = np.max(np.abs(ch0))
    ch1_peak = np.max(np.abs(ch1))
    corr = np.corrcoef(ch0, ch1)[0, 1] if (ch0_peak > 0 and ch1_peak > 0) else 0.0
    print(f"Channel 0: RMS = {ch0_rms:.6f}, Peak = {ch0_peak:.6f}")
    print(f"Channel 1: RMS = {ch1_rms:.6f}, Peak = {ch1_peak:.6f}")
    print(f"Correlation between ch0 and ch1: {corr:.4f}")
except Exception as e:
    print(f"Stereo recording test error: {e}")

# Check WASAPI device [14] as well
print("\nTesting WASAPI Device [14] (Microphone Array)...")
try:
    dev14 = sd.query_devices(14)
    print("Device 14 info:", dev14)
    data14 = sd.rec(int(48000 * 2), samplerate=48000, channels=2, device=14, dtype='float32')
    sd.wait()
    ch0_14 = data14[:, 0]
    ch1_14 = data14[:, 1]
    print(f"WASAPI Ch0: RMS = {np.sqrt(np.mean(ch0_14**2)):.6f}, Peak = {np.max(np.abs(ch0_14)):.6f}")
    print(f"WASAPI Ch1: RMS = {np.sqrt(np.mean(ch1_14**2)):.6f}, Peak = {np.max(np.abs(ch1_14)):.6f}")
except Exception as e:
    print(f"WASAPI recording test error: {e}")
