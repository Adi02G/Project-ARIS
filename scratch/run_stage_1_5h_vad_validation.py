"""Stage 1.5H: Isolated VAD Threshold Validation (0.50, 0.70, 0.74, 0.75).

Compares Faster-Whisper tiny.en across all 8 fixtures under thresholds:
- 0.50 (Faster-Whisper default baseline)
- 0.70 (Current Stage 1.5G production candidate)
- 0.74 (Acoustic boundary threshold)
- 0.75 (Total noise suppression boundary)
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

THRESHOLDS = [0.50, 0.70, 0.74, 0.75]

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


def main():
    fixture_dir = Path("scratch/stt_experiment_fixtures")
    print("=" * 80)
    print("STAGE 1.5H: ISOLATED VAD THRESHOLD VALIDATION")
    print(f"Comparing Thresholds: {THRESHOLDS}")
    print("=" * 80)

    t0_load = time.perf_counter()
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    print(f"[INIT] Model loaded in {time.perf_counter() - t0_load:.3f}s\n")

    results = []

    for item in FIXTURES_META:
        fname = item["filename"]
        fpath = fixture_dir / fname
        entry = {
            "filename": fname,
            "category": item["category"],
            "spoken_ref": item["spoken_ref"],
            "is_evaluable": item["is_evaluable"],
            "threshold_results": {},
        }

        print(f"--- {fname} ({item['category']}) ---")
        if item["spoken_ref"]:
            print(f"  Spoken Ref: '{item['spoken_ref']}'")

        for th in THRESHOLDS:
            vad_params = {"threshold": th}
            t0 = time.perf_counter()
            segments, info = model.transcribe(
                str(fpath),
                condition_on_previous_text=False,
                vad_filter=True,
                vad_parameters=vad_params,
                initial_prompt=HINT_PROMPT,
            )
            seg_list = list(segments)
            elapsed = time.perf_counter() - t0
            transcript = " ".join(seg.text for seg in seg_list).strip()

            wer = None
            cer = None
            if item["is_evaluable"] and item["spoken_ref"]:
                wer = compute_wer(item["spoken_ref"], transcript)
                cer = compute_cer(item["spoken_ref"], transcript)

            entry["threshold_results"][str(th)] = {
                "transcript": transcript,
                "duration_s": round(elapsed, 3),
                "num_segments": len(seg_list),
                "segments": [
                    {"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text}
                    for s in seg_list
                ],
                "wer": round(wer, 4) if wer is not None else None,
                "cer": round(cer, 4) if cer is not None else None,
            }

            wer_str = f" | WER={wer*100:.1f}%, CER={cer*100:.1f}%" if wer is not None else ""
            print(f"  Thresh {th:4.2f}: '{transcript}' ({len(seg_list)} segs, {elapsed:.3f}s){wer_str}")
        print()
        results.append(entry)

    out_path = Path("scratch/stage_1_5h_vad_validation_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print("=" * 80)
    print(f"[COMPLETE] Results saved to: {out_path}")
    print("=" * 80)


if __name__ == "__main__":
    main()
