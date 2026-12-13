"""Stage 1.5B: Vocabulary-Hint Transcription Script & Comparison.

Runs Faster-Whisper tiny.en with initial_prompt and compares against Stage 1.5A baseline.
"""

import os
import sys
import time
import json
import re
from pathlib import Path
from faster_whisper import WhisperModel

HINT_PROMPT = "ARIS assistant in Karnataka, Bengaluru, India. Topics: Chief Minister, North Dakota, biology, API."

# Metadata definitions with explicit note on cat2_bengaluru_weather.wav mismatch
FIXTURES_META = [
    {
        "filename": "cat1_karnataka_cm_1.wav",
        "intended_plan_label": "Who is the chief minister of Karnataka?",
        "spoken_ref": None,
        "ref_status": "QUIET_DIAGNOSTIC (no speech spoken)",
        "is_evaluable": False,
        "mismatch_note": None,
    },
    {
        "filename": "cat1_karnataka_cm_2.wav",
        "intended_plan_label": "Tell me about the Chief Minister of Karnataka and the state government.",
        "spoken_ref": None,
        "ref_status": "QUIET_DIAGNOSTIC (no speech spoken)",
        "is_evaluable": False,
        "mismatch_note": None,
    },
    {
        "filename": "cat2_api_design.wav",
        "intended_plan_label": "How should the frontend communicate with the API?",
        "spoken_ref": "How should the frontend communicate with the API?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
        "mismatch_note": None,
    },
    {
        "filename": "cat2_bengaluru_weather.wav",
        "intended_plan_label": "What is the current weather forecast for Bengaluru?",
        "spoken_ref": "Who is the chief minister of Karnataka?",
        "ref_status": "VALID_SPOKEN (LABEL_MISMATCH)",
        "is_evaluable": True,
        "mismatch_note": "Operator confirmed speaking 'Who is the chief minister of Karnataka?' during this recording, not the Bengaluru weather prompt. Scored against actually spoken words.",
    },
    {
        "filename": "cat2_biology_dev.wav",
        "intended_plan_label": "What is the latest development in biology?",
        "spoken_ref": "What is the latest development in biology?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
        "mismatch_note": None,
    },
    {
        "filename": "cat2_north_dakota_gov.wav",
        "intended_plan_label": "Who is the governor of North Dakota?",
        "spoken_ref": "Who is the governor of North Dakota?",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
        "mismatch_note": None,
    },
    {
        "filename": "cat3_unrelated_timer.wav",
        "intended_plan_label": "Set a timer for fifteen minutes and remind me to call John.",
        "spoken_ref": "Set a timer for fifteen minutes and remind me to call John.",
        "ref_status": "VALID_SPOKEN",
        "is_evaluable": True,
        "mismatch_note": None,
    },
    {
        "filename": "cat4_ambient_silence.wav",
        "intended_plan_label": "",
        "spoken_ref": "",
        "ref_status": "AMBIENT_SILENCE (baseline control)",
        "is_evaluable": False,
        "mismatch_note": None,
    },
]

def normalize_text(text: str) -> str:
    t = text.lower()
    t = re.sub(r"[^\w\s]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t

def levenshtein_distance(seq1, seq2):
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
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost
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
    baseline_json_path = Path("scratch/stage_1_5a_baseline_results.json")
    
    if not baseline_json_path.exists():
        print(f"[FATAL] Missing baseline results: {baseline_json_path}")
        sys.exit(1)
        
    with open(baseline_json_path, "r", encoding="utf-8") as f:
        baseline_results = {item["filename"]: item for item in json.load(f)}
        
    print("=" * 80)
    print("STAGE 1.5B: VOCABULARY-HINT TRANSCRIPTION (WITH INITIAL_PROMPT)")
    print(f"Prompt: \"{HINT_PROMPT}\"")
    print("=" * 80)
    
    t0_model = time.perf_counter()
    print("[INIT] Loading Faster-Whisper model='tiny.en', device='cpu', compute_type='int8'...")
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    t_model_load = time.perf_counter() - t0_model
    print(f"[INIT] Model loaded in {t_model_load:.3f}s\n")
    
    hinted_results = []
    comparisons = []
    
    total_hinted_time = 0.0
    
    for item in FIXTURES_META:
        fname = item["filename"]
        fpath = fixture_dir / fname
        base = baseline_results.get(fname, {})
        
        t0 = time.perf_counter()
        segments, info = model.transcribe(
            str(fpath),
            condition_on_previous_text=False,
            vad_filter=True,
            initial_prompt=HINT_PROMPT,
        )
        seg_list = list(segments)
        t_elapsed = time.perf_counter() - t0
        total_hinted_time += t_elapsed
        
        hinted_transcript = " ".join(seg.text for seg in seg_list).strip()
        
        spoken_ref = item["spoken_ref"]
        hinted_wer = None
        hinted_cer = None
        if item["is_evaluable"] and spoken_ref:
            hinted_wer = compute_wer(spoken_ref, hinted_transcript)
            hinted_cer = compute_cer(spoken_ref, hinted_transcript)
            
        base_wer = None
        base_cer = None
        if item["is_evaluable"] and spoken_ref:
            # Recompute baseline WER against spoken_ref (specifically for the cat2_bengaluru mismatch)
            base_transcript = base.get("transcript", "")
            base_wer = compute_wer(spoken_ref, base_transcript)
            base_cer = compute_cer(spoken_ref, base_transcript)
            
        res_entry = {
            "filename": fname,
            "ref_status": item["ref_status"],
            "is_evaluable": item["is_evaluable"],
            "intended_plan_label": item["intended_plan_label"],
            "spoken_ref": spoken_ref,
            "mismatch_note": item["mismatch_note"],
            "transcript": hinted_transcript,
            "duration_s": round(t_elapsed, 3),
            "num_segments": len(seg_list),
            "segments": [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text} for s in seg_list],
            "wer": round(hinted_wer, 4) if hinted_wer is not None else None,
            "cer": round(hinted_cer, 4) if hinted_cer is not None else None,
        }
        hinted_results.append(res_entry)
        
        comp_entry = {
            "filename": fname,
            "ref_status": item["ref_status"],
            "spoken_ref": spoken_ref,
            "baseline_transcript": base.get("transcript", ""),
            "hinted_transcript": hinted_transcript,
            "baseline_duration_s": base.get("duration_s", 0.0),
            "hinted_duration_s": round(t_elapsed, 3),
            "baseline_wer": round(base_wer, 4) if base_wer is not None else None,
            "hinted_wer": round(hinted_wer, 4) if hinted_wer is not None else None,
            "baseline_cer": round(base_cer, 4) if base_cer is not None else None,
            "hinted_cer": round(hinted_cer, 4) if hinted_cer is not None else None,
        }
        comparisons.append(comp_entry)
        
        print(f"--- {fname} ---")
        print(f"  Status:       {item['ref_status']}")
        if item["mismatch_note"]:
            print(f"  Mismatch:     {item['mismatch_note']}")
        print(f"  Spoken Ref:   '{spoken_ref}'")
        print(f"  Baseline:     '{base.get('transcript', '')}' (in {base.get('duration_s', 0)}s)")
        print(f"  Hinted:       '{hinted_transcript}' (in {t_elapsed:.3f}s)")
        if spoken_ref and item["is_evaluable"]:
            print(f"  Baseline WER: {base_wer * 100:.1f}% | CER: {base_cer * 100:.1f}%")
            print(f"  Hinted WER:   {hinted_wer * 100:.1f}% | CER: {hinted_cer * 100:.1f}%")
        print()

    # Save hinted results and comparisons
    hinted_out_path = Path("scratch/stage_1_5b_hinted_results.json")
    with open(hinted_out_path, "w", encoding="utf-8") as f:
        json.dump(hinted_results, f, indent=2)
        
    comp_out_path = Path("scratch/stage_1_5b_comparison.json")
    with open(comp_out_path, "w", encoding="utf-8") as f:
        json.dump(comparisons, f, indent=2)
        
    print("=" * 80)
    print(f"Total Hinted Inference Time: {total_hinted_time:.3f}s")
    print(f"Saved Hinted Results:        {hinted_out_path}")
    print(f"Saved Comparison Matrix:     {comp_out_path}")
    print("=" * 80)

if __name__ == "__main__":
    main()
