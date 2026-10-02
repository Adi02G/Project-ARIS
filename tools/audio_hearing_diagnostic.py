"""ARIS Phase 6.1 — Audio Hearing Quality Diagnostic Harness.

DIAGNOSTIC ONLY — DOES NOT MODIFY PRODUCTION CODE.
Uses the exact physical microphone, sample rate, channels, block size,
VAD logic, and Faster-Whisper configuration as Phase 6 AudioAgent.
"""

import argparse
import json
import math
import os
import sys
import time
import wave
from typing import Dict, Any, List, Optional, Tuple

import numpy as np
import sounddevice as sd

# Ensure UTF-8 output on Windows
sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "scratch", "audio_diagnostic")
RESULTS_JSON_PATH = os.path.join(OUTPUT_DIR, "diagnostic_results.json")

TEST_SPECS = {
    "A": {
        "name": "TEST A — SILENCE",
        "description": "Record ~5 seconds with nobody speaking. Baseline environmental noise floor.",
        "duration": 5.0,
        "requires_speech": False,
        "target_text": "",
        "instructions": "Remain completely silent for 5 seconds. Do not speak. Keep room at normal quiet state."
    },
    "B": {
        "name": "TEST B — VOICE ONLY",
        "description": "Record clean speech in a quiet room (~10 seconds).",
        "duration": 10.0,
        "requires_speech": True,
        "target_text": "ARIS this is a voice quality test. I am speaking clearly at a normal distance from the microphone.",
        "instructions": "Speak clearly at a normal distance from the microphone:\n\"ARIS this is a voice quality test. I am speaking clearly at a normal distance from the microphone.\""
    },
    "C": {
        "name": "TEST C — BACKGROUND NOISE ONLY",
        "description": "Record ~10 seconds of background noise only (fan, PC noise, room noise) without speaking.",
        "duration": 10.0,
        "requires_speech": False,
        "target_text": "",
        "instructions": "Turn on/keep normal background noise (fan, PC, ambient room). Do NOT speak for 10 seconds."
    },
    "D": {
        "name": "TEST D — VOICE + BACKGROUND NOISE",
        "description": "Record speech with realistic background noise active (~12 seconds).",
        "duration": 12.0,
        "requires_speech": True,
        "target_text": "ARIS this is a test with background noise. Tell me what you hear from my speech.",
        "instructions": "Keep background noise active. Speak clearly:\n\"ARIS this is a test with background noise. Tell me what you hear from my speech.\""
    },
    "E": {
        "name": "TEST E — CONTINUOUS BACKGROUND + SPEECH",
        "description": "Record long continuous utterance with background noise (~15 seconds).",
        "duration": 15.0,
        "requires_speech": True,
        "target_text": "The current weather in Bangalore is one of the questions I may ask ARIS. I want ARIS to understand my complete sentence even when there is background noise.",
        "instructions": "Keep background noise active. Speak complete sentence:\n\"The current weather in Bangalore is one of the questions I may ask ARIS. I want ARIS to understand my complete sentence even when there is background noise.\""
    },
    "F": {
        "name": "TEST F — BACKGROUND SPEECH",
        "description": "Record primary speech while another person speaks in the background (~12 seconds).",
        "duration": 12.0,
        "requires_speech": True,
        "target_text": "ARIS, listen to my command and ignore the background conversation.",
        "instructions": "Have someone speak in background while you say:\n\"ARIS, listen to my command and ignore the background conversation.\"\n(Skip if second person not available)."
    }
}


def load_project_config() -> Dict[str, Any]:
    """Load config.json exactly as AudioAgent does."""
    config = {
        "input_device": None,
        "input_sample_rate": 44100
    }
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user_config = json.load(f)
                config.update(user_config)
        except Exception as e:
            print(f"[CONFIG] Warning loading config: {e}")
    return config


def resolve_input_device(requested) -> Optional[int]:
    """Match device using exact logic from AudioAgent.resolve_input_device."""
    if requested in (None, "", "default"):
        return None
    try:
        devices = sd.query_devices()
    except Exception as e:
        print(f"[AUDIO] Device query failed: {e}")
        return None

    if isinstance(requested, int) or (isinstance(requested, str) and requested.isdigit()):
        index = int(requested)
        if 0 <= index < len(devices):
            return index
        return None

    requested_lower = str(requested).lower()
    for idx, dev in enumerate(devices):
        if dev.get("max_input_channels", 0) > 0 and requested_lower in dev.get("name", "").lower():
            return idx
    return None


def get_input_samplerate(input_device, preferred: Optional[int] = 44100) -> int:
    """Find sample rate using exact logic from AudioAgent.get_input_samplerate."""
    candidates = []
    if preferred:
        candidates.append(preferred)
    try:
        device_info = sd.query_devices(input_device)
        if "default_samplerate" in device_info:
            candidates.append(int(device_info["default_samplerate"]))
    except Exception:
        pass

    candidates.extend([48000, 44100, 32000, 16000])
    seen = set()
    for rate in candidates:
        if not rate or rate in seen:
            continue
        seen.add(rate)
        try:
            sd.check_input_settings(device=input_device, samplerate=rate, channels=1, dtype="int16")
            return rate
        except Exception:
            continue
    return int(candidates[0]) if candidates else 44100


def get_device_info(input_device) -> Dict[str, Any]:
    """Query sounddevice for current input device info."""
    try:
        if input_device is not None:
            info = sd.query_devices(input_device, "input")
        else:
            info = sd.query_devices(kind="input")
        return {
            "name": info.get("name", "Unknown"),
            "index": info.get("index", input_device),
            "hostapi": info.get("hostapi", -1),
            "max_input_channels": info.get("max_input_channels", 0),
            "default_samplerate": info.get("default_samplerate", 44100.0)
        }
    except Exception as e:
        return {"name": f"Error querying device: {e}", "index": input_device}


class VADObserver:
    """Simulates and observes the exact AudioAgent.record_voice_adaptive VAD state machine."""

    def __init__(self, samplerate: int, chunk_duration: float = 0.05):
        self.samplerate = samplerate
        self.chunk_duration = chunk_duration
        self.chunk_size = int(samplerate * chunk_duration)
        self.trailing_silence_chunks = int(1.8 / chunk_duration)  # 36 chunks
        self.pre_speech_chunks = int(6.0 / chunk_duration)        # 120 chunks
        self.min_speech_chunks = int(0.4 / chunk_duration)        # 8 chunks

        # Dynamic thresholds
        self.dynamic_speech_thresh = 0.0020
        self.dynamic_silence_thresh = 0.0012
        self.ambient_rms = 0.0
        self.calibration_done = False

        # State tracking
        self.recorded_chunks = 0
        self.ambient_samples: List[float] = []
        self.has_spoken = False
        self.speech_chunks = 0
        self.silent_chunks = 0
        self.recording_done = False
        self.done_at_chunk: Optional[int] = None

        # Detailed history
        self.chunk_energies: List[float] = []
        self.speech_flags: List[bool] = []
        self.first_speech_chunk: Optional[int] = None
        self.last_speech_chunk: Optional[int] = None

    def process_chunk(self, chunk: np.ndarray):
        """Process one 50ms chunk identically to AudioAgent callback."""
        self.recorded_chunks += 1
        vol = float(np.linalg.norm(chunk) / np.sqrt(len(chunk)))
        self.chunk_energies.append(vol)

        # Ambient calibration over first 6 chunks (~300ms)
        if self.recorded_chunks <= 6:
            self.ambient_samples.append(vol)
            if self.recorded_chunks == 6:
                self.ambient_rms = float(np.mean(self.ambient_samples))
                self.dynamic_speech_thresh = max(0.0018, self.ambient_rms * 2.2)
                self.dynamic_silence_thresh = max(0.0010, self.ambient_rms * 1.35)
                self.calibration_done = True
            self.speech_flags.append(False)
            return

        is_speech = False
        if not self.has_spoken:
            # Stage 1: Waiting for speech onset
            if vol > self.dynamic_speech_thresh:
                self.has_spoken = True
                self.speech_chunks += 1
                self.silent_chunks = 0
                is_speech = True
                self.first_speech_chunk = self.recorded_chunks
                self.last_speech_chunk = self.recorded_chunks
            elif self.recorded_chunks >= self.pre_speech_chunks:
                if not self.recording_done:
                    self.recording_done = True
                    self.done_at_chunk = self.recorded_chunks
        else:
            # Stage 2: Speech detected, monitor for trailing silence
            if vol >= self.dynamic_silence_thresh:
                self.speech_chunks += 1
                self.silent_chunks = 0
                is_speech = True
                self.last_speech_chunk = self.recorded_chunks
            else:
                self.silent_chunks += 1
                if self.silent_chunks >= self.trailing_silence_chunks and self.speech_chunks >= self.min_speech_chunks:
                    if not self.recording_done:
                        self.recording_done = True
                        self.done_at_chunk = self.recorded_chunks

        self.speech_flags.append(is_speech)

    def summary(self) -> Dict[str, Any]:
        total_chunks = max(self.recorded_chunks, 1)
        speech_pct = (self.speech_chunks / total_chunks) * 100.0
        first_sec = (self.first_speech_chunk * self.chunk_duration) if self.first_speech_chunk else None
        last_sec = (self.last_speech_chunk * self.chunk_duration) if self.last_speech_chunk else None
        cutoff_sec = (self.done_at_chunk * self.chunk_duration) if self.done_at_chunk else None

        return {
            "total_chunks": self.recorded_chunks,
            "ambient_rms": self.ambient_rms,
            "dynamic_speech_thresh": self.dynamic_speech_thresh,
            "dynamic_silence_thresh": self.dynamic_silence_thresh,
            "has_spoken": self.has_spoken,
            "speech_chunks": self.speech_chunks,
            "speech_pct": round(speech_pct, 2),
            "first_speech_sec": round(first_sec, 3) if first_sec is not None else None,
            "last_speech_sec": round(last_sec, 3) if last_sec is not None else None,
            "vad_cutoff_sec": round(cutoff_sec, 3) if cutoff_sec is not None else None,
            "vad_terminated": self.recording_done
        }


def record_test_audio(
    duration_sec: float,
    input_device: Optional[int],
    samplerate: int,
    test_id: str
) -> Tuple[np.ndarray, np.ndarray, VADObserver]:
    """Capture raw float32 audio and run the VAD observer concurrently."""
    chunk_duration = 0.05
    chunk_size = int(samplerate * chunk_duration)
    total_chunks = int(duration_sec / chunk_duration)

    vad_observer = VADObserver(samplerate=samplerate, chunk_duration=chunk_duration)
    raw_chunks: List[np.ndarray] = []

    def callback(indata, frames, time_info, status):
        chunk = indata.copy()
        raw_chunks.append(chunk)
        vad_observer.process_chunk(chunk)

    try:
        sd.stop()
    except Exception:
        pass
    time.sleep(0.1)

    with sd.InputStream(
        samplerate=samplerate,
        channels=1,
        callback=callback,
        device=input_device,
        blocksize=chunk_size,
    ):
        elapsed = 0.0
        while len(raw_chunks) < total_chunks:
            sd.sleep(int(chunk_duration * 1000))
            elapsed += chunk_duration
            # Live visual volume meter
            if vad_observer.chunk_energies:
                cur_vol = vad_observer.chunk_energies[-1]
                cal_mark = " [CAL]" if not vad_observer.calibration_done else ""
                spk_mark = " [SPEECH]" if vad_observer.speech_flags and vad_observer.speech_flags[-1] else ""
                bars = int(min(cur_vol * 1500, 30))
                meter = "#" * bars + "-" * (30 - bars)
                print(f"\r  [{meter}] {cur_vol:.5f} ({elapsed:.1f}s / {duration_sec:.1f}s){cal_mark}{spk_mark}   ", end="", flush=True)

    print()  # newline after meter
    raw_audio = np.concatenate(raw_chunks, axis=0).flatten()
    raw_audio = np.nan_to_num(raw_audio, nan=0.0, posinf=0.0, neginf=0.0)

    # Save audio according to AudioAgent.save_audio_buffer
    audio_for_norm = raw_audio.copy()
    peak = np.max(np.abs(audio_for_norm))
    boost = 1.0
    if peak > 0 and peak < 0.35:
        boost = min(0.70 / peak, 8.0)
        audio_for_norm = audio_for_norm * boost
    audio_for_norm = np.clip(audio_for_norm, -1.0, 1.0)
    pcm_data = (audio_for_norm * 32767).astype(np.int16)

    return raw_audio, pcm_data, vad_observer


def compute_audio_metrics(raw_audio: np.ndarray, vad_summary: Dict[str, Any]) -> Dict[str, Any]:
    """Calculate comprehensive physical and statistical audio metrics."""
    if len(raw_audio) == 0:
        return {}

    abs_audio = np.abs(raw_audio)
    rms = float(np.sqrt(np.mean(raw_audio ** 2)))
    peak = float(np.max(abs_audio))
    min_amp = float(np.min(raw_audio))
    max_amp = float(np.max(raw_audio))
    std_dev = float(np.std(raw_audio))

    # Decibel full-scale values
    rms_dbfs = 20.0 * math.log10(rms + 1e-12)
    peak_dbfs = 20.0 * math.log10(peak + 1e-12)

    # Estimated noise floor from quietest chunks (10th percentile of chunk energies)
    chunk_size = 2205
    n_chunks = len(raw_audio) // chunk_size
    if n_chunks > 0:
        chunk_vols = [float(np.sqrt(np.mean(raw_audio[i*chunk_size:(i+1)*chunk_size]**2))) for i in range(n_chunks)]
        noise_floor_est = float(np.percentile(chunk_vols, 10))
    else:
        noise_floor_est = vad_summary.get("ambient_rms", rms)
    noise_floor_dbfs = 20.0 * math.log10(noise_floor_est + 1e-12)

    # Estimated SNR
    # If speech chunks present, calculate speech vs noise SNR
    if peak > (noise_floor_est * 1.5) and noise_floor_est > 0:
        snr_est_db = 20.0 * math.log10(max(rms, 1e-12) / max(noise_floor_est, 1e-12))
    else:
        snr_est_db = 0.0

    # Clipping & Saturation check
    clip_threshold = 0.98
    clipping_samples = int(np.sum(abs_audio >= clip_threshold))
    clipping_pct = (clipping_samples / len(raw_audio)) * 100.0

    near_fullscale_samples = int(np.sum(abs_audio >= 0.90))
    near_fullscale_pct = (near_fullscale_samples / len(raw_audio)) * 100.0

    is_extremely_low = peak < 0.02
    is_saturated = clipping_pct > 0.1

    # Gain boost calculation (same as AudioAgent)
    gain_boost = 1.0
    if peak > 0 and peak < 0.35:
        gain_boost = min(0.70 / peak, 8.0)

    return {
        "samples_count": len(raw_audio),
        "duration_sec": round(len(raw_audio) / 44100.0, 3),
        "rms": round(rms, 6),
        "rms_dbfs": round(rms_dbfs, 2),
        "peak": round(peak, 6),
        "peak_dbfs": round(peak_dbfs, 2),
        "min_amplitude": round(min_amp, 6),
        "max_amplitude": round(max_amp, 6),
        "std_dev": round(std_dev, 6),
        "noise_floor_est": round(noise_floor_est, 6),
        "noise_floor_dbfs": round(noise_floor_dbfs, 2),
        "snr_db": round(snr_est_db, 2),
        "clipping_samples": clipping_samples,
        "clipping_pct": round(clipping_pct, 4),
        "near_fullscale_pct": round(near_fullscale_pct, 4),
        "is_saturated": is_saturated,
        "is_extremely_low": is_extremely_low,
        "applied_gain_boost": round(gain_boost, 2)
    }


def save_wav(pcm_data: np.ndarray, samplerate: int, filepath: str):
    """Save 16-bit PCM WAV file."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with wave.open(filepath, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(samplerate)
        wf.writeframes(pcm_data.tobytes())


def transcribe_with_whisper(
    wav_path: str,
    whisper_model=None
) -> Tuple[str, str, float]:
    """Transcribe with Faster-Whisper both with and without Silero vad_filter."""
    if whisper_model is None:
        from faster_whisper import WhisperModel
        print("  [WHISPER] Loading Faster-Whisper tiny.en (int8 cpu)...", flush=True)
        whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")

    t0 = time.time()
    # 1. Production setting: vad_filter=True
    segments_prod, _ = whisper_model.transcribe(
        wav_path,
        condition_on_previous_text=False,
        vad_filter=True,
    )
    transcript_vad = " ".join(seg.text for seg in segments_prod).strip()

    # 2. Diagnostic comparison: vad_filter=False (raw Whisper)
    segments_raw, _ = whisper_model.transcribe(
        wav_path,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    transcript_raw = " ".join(seg.text for seg in segments_raw).strip()
    elapsed = time.time() - t0

    return transcript_vad, transcript_raw, elapsed


def evaluate_transcription(expected: str, actual: str) -> Dict[str, Any]:
    """Compute word-level transcription accuracy and error analysis."""
    if not expected:
        return {
            "has_expected": False,
            "hallucination_detected": bool(actual.strip()),
            "transcript": actual
        }

    clean_exp = [w.strip(".,!?:;\"'()[]").lower() for w in expected.split() if w.strip()]
    clean_act = [w.strip(".,!?:;\"'()[]").lower() for w in actual.split() if w.strip()]

    missing_words = [w for w in clean_exp if w not in clean_act]
    hallucinated_words = [w for w in clean_act if w not in clean_exp]
    word_retention = len([w for w in clean_exp if w in clean_act]) / max(len(clean_exp), 1)

    # Truncation check
    is_truncated = False
    if len(clean_exp) >= 10:
        # Check if the final 3 words of expected are present
        final_exp_words = clean_exp[-3:]
        if not any(fw in clean_act for fw in final_exp_words):
            is_truncated = True

    return {
        "has_expected": True,
        "expected_word_count": len(clean_exp),
        "actual_word_count": len(clean_act),
        "word_retention_pct": round(word_retention * 100.0, 1),
        "missing_words": missing_words,
        "hallucinated_words": hallucinated_words,
        "is_truncated": is_truncated
    }


def run_single_test(
    test_id: str,
    input_device: Optional[int],
    samplerate: int,
    whisper_model=None,
    interactive: bool = True,
    countdown_sec: int = 3
) -> Dict[str, Any]:
    """Execute one diagnostic test condition."""
    spec = TEST_SPECS[test_id]
    print("\n" + "=" * 76)
    print(f"  {spec['name']}")
    print(f"  Description: {spec['description']}")
    print("=" * 76)
    print(f"  Target Duration: {spec['duration']} seconds")
    if spec["target_text"]:
        print(f"\n  TEXT TO SPEAK:")
        print(f"  >> \"{spec['target_text']}\"\n")
    print(f"  Instructions:\n  {spec['instructions']}\n")

    if interactive:
        input("  >>> Press [ENTER] when ready to start this test... ")

    print(f"  Starting recording in {countdown_sec} seconds:")
    for c in range(countdown_sec, 0, -1):
        print(f"  [{c}...] ", end="", flush=True)
        time.sleep(1)
    print("RECORDING NOW! Speak or remain silent according to test:")


    # Record
    raw_audio, pcm_data, vad_obs = record_test_audio(
        duration_sec=spec["duration"],
        input_device=input_device,
        samplerate=samplerate,
        test_id=test_id
    )

    # Save WAVs
    wav_path = os.path.join(OUTPUT_DIR, f"test_{test_id}.wav")
    save_wav(pcm_data, samplerate, wav_path)

    # Metrics
    vad_summary = vad_obs.summary()
    audio_metrics = compute_audio_metrics(raw_audio, vad_summary)

    # Transcribe with Whisper
    print("  [WHISPER] Transcribing test WAV...", flush=True)
    t_vad, t_raw, stt_sec = transcribe_with_whisper(wav_path, whisper_model)

    # Transcription analysis
    trans_analysis = evaluate_transcription(spec["target_text"], t_vad)
    raw_trans_analysis = evaluate_transcription(spec["target_text"], t_raw)

    # VAD Analysis classifications
    false_trigger = False
    cutoff = False
    vad_result = "PASS"
    notes = []

    if not spec["requires_speech"]:
        # Silence or Noise only: VAD should NOT trigger speech!
        if vad_summary["has_spoken"]:
            false_trigger = True
            vad_result = "FALSE_TRIGGER"
            notes.append(f"VAD falsely triggered speech on ambient sound ({vad_summary['speech_pct']}% frames)")
        else:
            vad_result = "CORRECT_SILENCE"
            notes.append("VAD correctly remained quiescent during silence/noise")

        # Whisper hallucination check
        if t_vad.strip():
            notes.append(f"Whisper hallucinated with vad_filter: '{t_vad}'")
        if t_raw.strip():
            notes.append(f"Whisper hallucinated raw: '{t_raw}'")
    else:
        # Speech test
        if not vad_summary["has_spoken"]:
            vad_result = "FAILED_TO_TRIGGER"
            notes.append("VAD completely failed to detect speech onset")
        else:
            # Check cutoff
            if trans_analysis["is_truncated"]:
                cutoff = True
                vad_result = "CUTOFF"
                notes.append("Speech appears truncated before completion")
            elif vad_summary["vad_terminated"] and vad_summary["vad_cutoff_sec"] and vad_summary["vad_cutoff_sec"] < (spec["duration"] * 0.5):
                cutoff = True
                vad_result = "EARLY_CUTOFF"
                notes.append(f"VAD cut off at {vad_summary['vad_cutoff_sec']}s of {spec['duration']}s")
            else:
                vad_result = "SPEECH_DETECTED"
                notes.append(f"Speech detected ({vad_summary['speech_pct']}% active frames)")

    print(f"\n  --- RESULTS FOR {spec['name']} ---")
    print(f"  RMS:           {audio_metrics['rms']} ({audio_metrics['rms_dbfs']} dBFS)")
    print(f"  Peak:          {audio_metrics['peak']} ({audio_metrics['peak_dbfs']} dBFS)")
    print(f"  Noise Floor:   {audio_metrics['noise_floor_est']} ({audio_metrics['noise_floor_dbfs']} dBFS)")
    print(f"  Estimated SNR: {audio_metrics['snr_db']} dB")
    print(f"  Gain Boost:    {audio_metrics['applied_gain_boost']}x")
    print(f"  Clipping:      {audio_metrics['clipping_pct']}% (Saturated: {audio_metrics['is_saturated']})")
    print(f"  VAD Decision:  Triggered={vad_summary['has_spoken']}, Speech%={vad_summary['speech_pct']}%, Terminated={vad_summary['vad_terminated']}")
    if vad_summary['first_speech_sec'] is not None:
        print(f"  Speech Window: Start={vad_summary['first_speech_sec']}s, End={vad_summary['last_speech_sec']}s")
    print(f"  VAD Result:    {vad_result} (False Trigger={false_trigger}, Cutoff={cutoff})")
    print(f"  Transcript (vad_filter=True):  \"{t_vad}\"")
    print(f"  Transcript (vad_filter=False): \"{t_raw}\"")
    if spec["target_text"]:
        print(f"  Word Retention: {trans_analysis['word_retention_pct']}%")
        if trans_analysis["missing_words"]:
            print(f"  Missing Words:  {trans_analysis['missing_words']}")

    return {
        "test_id": test_id,
        "name": spec["name"],
        "target_text": spec["target_text"],
        "audio_metrics": audio_metrics,
        "vad_summary": vad_summary,
        "vad_classification": {
            "result": vad_result,
            "false_trigger": false_trigger,
            "cutoff": cutoff,
            "notes": "; ".join(notes)
        },
        "transcripts": {
            "vad_filter_true": t_vad,
            "vad_filter_false": t_raw,
            "transcribe_sec": round(stt_sec, 2),
            "analysis_prod": trans_analysis,
            "analysis_raw": raw_trans_analysis
        }
    }


def main():
    parser = argparse.ArgumentParser(description="ARIS Phase 6.1 Audio Hearing Quality Diagnostic Harness")
    parser.add_argument("--test", choices=["A", "B", "C", "D", "E", "F", "ALL"], default="ALL", help="Test to run")
    parser.add_argument("--non-interactive", action="store_true", help="Run without pressing Enter prompts")
    parser.add_argument("--countdown", type=int, default=3, help="Countdown seconds before recording begins")
    parser.add_argument("--analyze-only", action="store_true", help="Re-analyze previously recorded WAV files")
    args = parser.parse_args()

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    cfg = load_project_config()
    input_device = resolve_input_device(cfg.get("input_device"))
    samplerate = get_input_samplerate(input_device, cfg.get("input_sample_rate"))
    dev_info = get_device_info(input_device)

    print("=" * 76)
    print("  ARIS PHASE 6.1 — AUDIO HEARING QUALITY DIAGNOSTIC HARNESS")
    print("  DIAGNOSTIC ONLY — NO PRODUCTION CODE MODIFIED")
    print("=" * 76)
    print(f"  Active Device Name:   {dev_info['name']}")
    print(f"  Device Index:         {dev_info['index']} (resolved from config: {cfg.get('input_device')})")
    print(f"  Sample Rate:          {samplerate} Hz")
    print(f"  Channels:             1 (Mono)")
    print(f"  Capture Block Size:   2205 samples (50 ms)")
    print(f"  Results Directory:    {OUTPUT_DIR}")
    print("=" * 76)

    # Initialize Whisper model once
    from faster_whisper import WhisperModel
    print("\n[INIT] Preloading Faster-Whisper tiny.en (int8 cpu)...", flush=True)
    whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    print("[INIT] Faster-Whisper ready.\n", flush=True)

    results: Dict[str, Any] = {
        "pipeline_inspection": {
            "device_name": dev_info['name'],
            "device_index": dev_info['index'],
            "configured_input_device": cfg.get("input_device"),
            "sample_rate": samplerate,
            "channels": 1,
            "dtype": "float32 (capture) -> int16 (PCM WAV)",
            "block_size": 2205,
            "vad_method": "Two-stage adaptive energy VAD (300ms calibration + trailing silence timeout)",
            "vad_speech_threshold": "max(0.0018, ambient_rms * 2.2)",
            "vad_silence_threshold": "max(0.0010, ambient_rms * 1.35)",
            "silence_timeout_sec": 1.8,
            "pre_speech_timeout_sec": 6.0,
            "min_speech_duration_sec": 0.4,
            "max_recording_duration_sec": 45.0,
            "preprocessing": "np.nan_to_num",
            "normalization": "Dynamic gain boost (target peak 0.70, max 8.0x) if peak < 0.35; clipped [-1.0, 1.0]",
            "noise_suppression": "None in software pipeline",
            "resampling": "Recorded at 44100 Hz; Faster-Whisper internally resamples to 16000 Hz",
            "whisper_input": "Saved 16-bit PCM WAV (44100 Hz mono), vad_filter=True, condition_on_previous_text=False"
        },
        "tests": {}
    }

    # Load existing if available
    if os.path.exists(RESULTS_JSON_PATH):
        try:
            with open(RESULTS_JSON_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if "tests" in saved:
                    results["tests"].update(saved["tests"])
        except Exception:
            pass

    if args.analyze_only:
        print("\n[ANALYZE-ONLY] Analyzing existing WAV files in output directory...")
        for tid, spec in TEST_SPECS.items():
            wav_path = os.path.join(OUTPUT_DIR, f"test_{tid}.wav")
            if not os.path.exists(wav_path):
                continue
            print(f"\nRe-analyzing {spec['name']} from {wav_path}...")
            with wave.open(wav_path, "rb") as wf:
                sr = wf.getframerate()
                nframes = wf.getnframes()
                raw_bytes = wf.readframes(nframes)
                int_data = np.frombuffer(raw_bytes, dtype=np.int16)
                raw_audio = int_data.astype(np.float32) / 32767.0

            # Re-run VAD observer on chunks
            chunk_duration = 0.05
            chunk_size = int(sr * chunk_duration)
            vad_obs = VADObserver(samplerate=sr, chunk_duration=chunk_duration)
            for i in range(0, len(raw_audio), chunk_size):
                chunk = raw_audio[i:i+chunk_size]
                if len(chunk) == chunk_size:
                    vad_obs.process_chunk(chunk)

            vad_summary = vad_obs.summary()
            audio_metrics = compute_audio_metrics(raw_audio, vad_summary)
            t_vad, t_raw, stt_sec = transcribe_with_whisper(wav_path, whisper_model)
            trans_analysis = evaluate_transcription(spec["target_text"], t_vad)
            raw_trans_analysis = evaluate_transcription(spec["target_text"], t_raw)

            false_trigger = False
            cutoff = False
            vad_result = "PASS"
            notes = []
            if not spec["requires_speech"]:
                if vad_summary["has_spoken"]:
                    false_trigger = True
                    vad_result = "FALSE_TRIGGER"
                    notes.append(f"VAD falsely triggered speech on ambient sound ({vad_summary['speech_pct']}% frames)")
                else:
                    vad_result = "CORRECT_SILENCE"
            else:
                if not vad_summary["has_spoken"]:
                    vad_result = "FAILED_TO_TRIGGER"
                elif trans_analysis["is_truncated"]:
                    cutoff = True
                    vad_result = "CUTOFF"
                else:
                    vad_result = "SPEECH_DETECTED"

            results["tests"][f"TEST_{tid}"] = {
                "test_id": tid,
                "name": spec["name"],
                "target_text": spec["target_text"],
                "audio_metrics": audio_metrics,
                "vad_summary": vad_summary,
                "vad_classification": {
                    "result": vad_result,
                    "false_trigger": false_trigger,
                    "cutoff": cutoff,
                    "notes": "; ".join(notes)
                },
                "transcripts": {
                    "vad_filter_true": t_vad,
                    "vad_filter_false": t_raw,
                    "transcribe_sec": round(stt_sec, 2),
                    "analysis_prod": trans_analysis,
                    "analysis_raw": raw_trans_analysis
                }
            }
        with open(RESULTS_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"\n[DONE] Analysis complete. Saved to: {RESULTS_JSON_PATH}")
        return

    if args.test == "ALL":
        tests_to_run = ["A", "B", "C", "D", "E"]
        print("\nNote: Test F (background speech with 2nd person) is optional. Run with '--test F' if available.")
    else:
        tests_to_run = [args.test]

    for tid in tests_to_run:
        test_res = run_single_test(
            test_id=tid,
            input_device=input_device,
            samplerate=samplerate,
            whisper_model=whisper_model,
            interactive=(not args.non_interactive),
            countdown_sec=args.countdown
        )
        results["tests"][f"TEST_{tid}"] = test_res

        # Save after each test
        with open(RESULTS_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)

    print("\n" + "=" * 76)
    print("  ALL REQUESTED DIAGNOSTIC TESTS COMPLETE")
    print(f"  Results saved to: {RESULTS_JSON_PATH}")
    print("=" * 76)


if __name__ == "__main__":
    main()
