"""Stage 1.5A: Baseline Transcription Script (Isolated Offline STT Evaluation).

Evaluates Faster-Whisper tiny.en on CPU with int8 quantization without vocabulary hinting.
"""

import os
import sys
import time
import json
import re
from pathlib import Path
from faster_whisper import WhisperModel

# References mapping
# Note: cat1_karnataka_cm_1 and cat1_karnataka_cm_2 are marked as QUIET_DIAGNOSTIC
# because operator reported forgetting to speak during recording.
FIXTURES = [
    {
        "filename": "cat1_karnataka_cm_1.wav",
        "intended_ref": "Who is the chief minister of Karnataka?",
        "ref_status": "QUIET_DIAGNOSTIC (no speech spoken)",
        "is_evaluable": False,
    },
    {
        "filename": "cat1_karnataka_cm_2.wav",
        "intended_ref": "Tell me about the Chief Minister of Karnataka and the state government.",
        "ref_status": "QUIET_DIAGNOSTIC (no speech spoken)",
        "is_evaluable": False,
    },
    {
        "filename": "cat2_api_design.wav",
        "intended_ref": "How should the frontend communicate with the API?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat2_bengaluru_weather.wav",
        "intended_ref": "What is the current weather forecast for Bengaluru?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat2_biology_dev.wav",
        "intended_ref": "What is the latest development in biology?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat2_north_dakota_gov.wav",
        "intended_ref": "Who is the governor of North Dakota?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat3_unrelated_timer.wav",
        "intended_ref": "Set a timer for fifteen minutes and remind me to call John.",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat4_ambient_silence.wav",
        "intended_ref": "",
        "ref_status": "AMBIENT_SILENCE (baseline control)",
        "is_evaluable": False,
    },
]

def normalize_text(text: str) -> str:
    """Normalize text for ASR WER/CER comparison: lowercased, punctuation stripped, extra spaces collapsed."""
    t = text.lower()
    t = re.sub(r"[^\w\s]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t

def levenshtein_distance(seq1, seq2):
    """Compute standard Levenshtein edit distance between two sequences."""
    n1, n2 = len(seq1), len(seq2)
    dp = [[0] * (n2 + 1) for _ in range(n1 + 1)]
    for i in range(n1 + 1):
        dp[i][0] = i
    for j in range(n2 + 1):
        dp[0][j] = j
    for i in range(1, n1 + 1):
        for j in range(1, n2 + 1):
            cost = 0 if seq1[i - 1] == seq2[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,      # deletion
                dp[i][j - 1] + 1,      # insertion
                dp[i - 1][j - 1] + cost # substitution
            )
    return dp[n1][n2]

def compute_wer(ref: str, hyp: str) -> float:
    ref_norm = normalize_text(ref)
    hyp_norm = normalize_text(hyp)
    ref_words = ref_norm.split()
    hyp_words = hyp_norm.split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    dist = levenshtein_distance(ref_words, hyp_words)
    return dist / len(ref_words)

def compute_cer(ref: str, hyp: str) -> float:
    ref_norm = normalize_text(ref)
    hyp_norm = normalize_text(hyp)
    if not ref_norm:
        return 0.0 if not hyp_norm else 1.0
    dist = levenshtein_distance(ref_norm, hyp_norm)
    return dist / len(ref_norm)

def main():
    fixture_dir = Path("scratch/stt_experiment_fixtures")
    print("=" * 70)
    print("STAGE 1.5A: BASELINE TRANSCRIPTION (NO PROMPT)")
    print("=" * 70)
    
    t0_model = time.perf_counter()
    print("[INIT] Loading Faster-Whisper model='tiny.en', device='cpu', compute_type='int8'...")
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    t_model_load = time.perf_counter() - t0_model
    print(f"[INIT] Model loaded in {t_model_load:.3f}s\n")
    
    results = []
    
    for item in FIXTURES:
        fname = item["filename"]
        fpath = fixture_dir / fname
        if not fpath.exists():
            print(f"[ERROR] Missing fixture: {fpath}")
            continue
            
        t0 = time.perf_counter()
        segments, info = model.transcribe(
            str(fpath),
            condition_on_previous_text=False,
            vad_filter=True,
            initial_prompt=None,
        )
        seg_list = list(segments)
        t_elapsed = time.perf_counter() - t0
        
        transcript = " ".join(seg.text for seg in seg_list).strip()
        
        wer = None
        cer = None
        if item["is_evaluable"]:
            wer = compute_wer(item["intended_ref"], transcript)
            cer = compute_cer(item["intended_ref"], transcript)
            
        res_data = {
            "filename": fname,
            "ref_status": item["ref_status"],
            "is_evaluable": item["is_evaluable"],
            "intended_ref": item["intended_ref"],
            "transcript": transcript,
            "duration_s": round(t_elapsed, 3),
            "num_segments": len(seg_list),
            "segments": [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text} for s in seg_list],
            "wer": round(wer, 4) if wer is not None else None,
            "cer": round(cer, 4) if cer is not None else None,
        }
        results.append(res_data)
        
        print(f"--- {fname} ---")
        print(f"  Status:       {item['ref_status']}")
        print(f"  Intended Ref: '{item['intended_ref']}'")
        print(f"  Transcript:   '{transcript}'")
        print(f"  Duration:     {t_elapsed:.3f}s ({len(seg_list)} segments)")
        if wer is not None:
            print(f"  WER:          {wer * 100:.1f}%")
            print(f"  CER:          {cer * 100:.1f}%")
        print()
        
    out_json = Path("scratch/stage_1_5a_baseline_results.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"[DONE] Full results saved to {out_json}")

if __name__ == "__main__":
    main()
