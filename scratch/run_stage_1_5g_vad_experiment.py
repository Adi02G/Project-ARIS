"""Stage 1.5G: Isolated VAD Hardening Experiment Script.

Compares Faster-Whisper tiny.en transcription across all 8 fixtures under:
Condition A: Silero VAD threshold = 0.50 (default)
Condition B: Silero VAD threshold = 0.70 (candidate)
Keeping model, initial_prompt, condition_on_previous_text=False, and int8 CPU identical.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

from faster_whisper import WhisperModel

HINT_PROMPT = (
    "ARIS assistant in Karnataka, Bengaluru, India. "
    "Topics: Chief Minister, North Dakota, biology, API."
)

FIXTURES_META = [
    {
        "filename": "cat1_karnataka_cm_1.wav",
        "intended_ref": "Who is the chief minister of Karnataka?",
        "spoken_ref": None,
        "category": "QUIET_DIAGNOSTIC",
        "is_evaluable": False,
    },
    {
        "filename": "cat1_karnataka_cm_2.wav",
        "intended_ref": "Tell me about the Chief Minister of Karnataka and the state government.",
        "spoken_ref": None,
        "category": "QUIET_DIAGNOSTIC",
        "is_evaluable": False,
    },
    {
        "filename": "cat2_api_design.wav",
        "intended_ref": "How should the frontend communicate with the API?",
        "spoken_ref": "How should the frontend communicate with the API?",
        "category": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat2_bengaluru_weather.wav",
        "intended_ref": "What is the current weather forecast for Bengaluru?",
        "spoken_ref": "Who is the chief minister of Karnataka?",
        "category": "VALID_SPOKEN (LABEL_MISMATCH)",
        "is_evaluable": True,
    },
    {
        "filename": "cat2_biology_dev.wav",
        "intended_ref": "What is the latest development in biology?",
        "spoken_ref": "What is the latest development in biology?",
        "category": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat2_north_dakota_gov.wav",
        "intended_ref": "Who is the governor of North Dakota?",
        "spoken_ref": "Who is the governor of North Dakota?",
        "category": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat3_unrelated_timer.wav",
        "intended_ref": "Set a timer for fifteen minutes and remind me to call John.",
        "spoken_ref": "Set a timer for fifteen minutes and remind me to call John.",
        "category": "VALID_SPOKEN",
        "is_evaluable": True,
    },
    {
        "filename": "cat4_ambient_silence.wav",
        "intended_ref": "",
        "spoken_ref": "",
        "category": "AMBIENT_SILENCE",
        "is_evaluable": False,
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
                dp[i - 1][j - 1] + cost,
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


def transcribe_condition(model, fpath, vad_threshold: float):
    vad_params = {"threshold": vad_threshold} if vad_threshold is not None else None
    t0 = time.perf_counter()
    segments, info = model.transcribe(
        str(fpath),
        condition_on_previous_text=False,
        vad_filter=True,
        vad_parameters=vad_params,
        initial_prompt=HINT_PROMPT,
    )
    seg_list = list(segments)
    t_elapsed = time.perf_counter() - t0
    transcript = " ".join(seg.text for seg in seg_list).strip()
    return transcript, t_elapsed, len(seg_list), seg_list, info


def main():
    fixture_dir = Path("scratch/stt_experiment_fixtures")
    print("=" * 80)
    print("STAGE 1.5G: ISOLATED VAD HARDENING EXPERIMENT")
    print("Condition A: VAD threshold = 0.50 (Default)")
    print("Condition B: VAD threshold = 0.70 (Candidate)")
    print("=" * 80)

    t0_load = time.perf_counter()
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    print(f"[INIT] Model loaded in {time.perf_counter() - t0_load:.3f}s\n")

    results = []

    for item in FIXTURES_META:
        fname = item["filename"]
        fpath = fixture_dir / fname

        # Run Condition A (0.50)
        t_a, el_a, segs_a, seg_list_a, info_a = transcribe_condition(model, fpath, vad_threshold=0.50)

        # Run Condition B (0.70)
        t_b, el_b, segs_b, seg_list_b, info_b = transcribe_condition(model, fpath, vad_threshold=0.70)

        spoken_ref = item["spoken_ref"]
        wer_a = compute_wer(spoken_ref, t_a) if item["is_evaluable"] and spoken_ref else None
        cer_a = compute_cer(spoken_ref, t_a) if item["is_evaluable"] and spoken_ref else None
        wer_b = compute_wer(spoken_ref, t_b) if item["is_evaluable"] and spoken_ref else None
        cer_b = compute_cer(spoken_ref, t_b) if item["is_evaluable"] and spoken_ref else None

        entry = {
            "filename": fname,
            "category": item["category"],
            "spoken_ref": spoken_ref,
            "condition_a_thresh_0_50": {
                "transcript": t_a,
                "duration_s": round(el_a, 3),
                "num_segments": segs_a,
                "wer": round(wer_a, 4) if wer_a is not None else None,
                "cer": round(cer_a, 4) if cer_a is not None else None,
            },
            "condition_b_thresh_0_70": {
                "transcript": t_b,
                "duration_s": round(el_b, 3),
                "num_segments": segs_b,
                "wer": round(wer_b, 4) if wer_b is not None else None,
                "cer": round(cer_b, 4) if cer_b is not None else None,
            },
        }
        results.append(entry)

        print(f"--- {fname} ({item['category']}) ---")
        print(f"  Spoken Ref: '{spoken_ref}'")
        print(f"  A (0.50):   '{t_a}' ({segs_a} segs, {el_a:.3f}s)")
        print(f"  B (0.70):   '{t_b}' ({segs_b} segs, {el_b:.3f}s)")
        if item["is_evaluable"]:
            print(f"  WER: A={wer_a*100:.1f}% -> B={wer_b*100:.1f}% | CER: A={cer_a*100:.1f}% -> B={cer_b*100:.1f}%")
        print()

    out_path = Path("scratch/stage_1_5g_vad_experiment_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print("=" * 80)
    print(f"[COMPLETE] Results saved to: {out_path}")
    print("=" * 80)


if __name__ == "__main__":
    main()
