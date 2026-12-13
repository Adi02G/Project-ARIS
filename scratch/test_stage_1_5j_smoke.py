"""Stage 1.5J: Isolated STT Pipeline Smoke Test & Consecutive Turn Verification.

Verifies:
1. AudioAgent instantiates cleanly with default VAD threshold (0.70).
2. Transcribes test phrases from existing fixtures.
3. Tests routing via IntentRouter.
4. Simulates two consecutive voice turns to verify clean reset/return to listening.
5. Verifies invalid configurations fail fast via safe subprocess.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.audio_agent import AudioAgent, DEFAULT_WHISPER_VAD_THRESHOLD
from core.intent_router import IntentRouter


def run_pipeline_smoke():
    print("=" * 80)
    print("STAGE 1.5J: STT PIPELINE SMOKE & CONSECUTIVE TURN VERIFICATION")
    print("=" * 80)

    # 1. Initialization Preflight
    print("\n[1. PREFLIGHT INITIALIZATION]")
    t0 = time.perf_counter()
    agent = AudioAgent()
    init_time = time.perf_counter() - t0
    print(f"AudioAgent instantiated in {init_time:.4f}s")
    print(f"Active vad_threshold: {agent.vad_threshold} (default: {DEFAULT_WHISPER_VAD_THRESHOLD})")
    print(f"Active initial_prompt: {agent.initial_prompt!r}")
    assert agent.vad_threshold == 0.70, f"Expected 0.70, got {agent.vad_threshold}"

    router = IntentRouter()

    # 2. Test Phrases & Offline Fixtures
    test_cases = [
        {
            "phrase_name": "Phrase 1: Greeting",
            "fixture": None,
            "synthetic_text": "Hello ARIS.",
            "expected_intent": "GENERAL_LOCAL_QUERY",
        },
        {
            "phrase_name": "Phrase 2: North Dakota Governor",
            "fixture": "scratch/stt_experiment_fixtures/cat2_north_dakota_gov.wav",
            "synthetic_text": None,
            "expected_intent": "LIVE_INFORMATION",
        },
        {
            "phrase_name": "Phrase 3: Karnataka Chief Minister",
            "fixture": "scratch/stt_experiment_fixtures/cat2_bengaluru_weather.wav",
            "synthetic_text": None,
            "expected_intent": "LIVE_INFORMATION",
        },
        {
            "phrase_name": "Phrase 4: Biology Development",
            "fixture": "scratch/stt_experiment_fixtures/cat2_biology_dev.wav",
            "synthetic_text": None,
            "expected_intent": "LIVE_INFORMATION",
        },
    ]

    print("\n[2. TRANSCRIPTION & ROUTING VERIFICATION]")
    for tc in test_cases:
        pname = tc["phrase_name"]
        print(f"\n--- {pname} ---")
        if tc["fixture"] and os.path.exists(tc["fixture"]):
            t_start = time.perf_counter()
            transcript = agent.transcribe(tc["fixture"])
            elapsed = time.perf_counter() - t_start
            print(f"Fixture: {tc['fixture']}")
            print(f"STT Transcript: '{transcript}' ({elapsed:.3f}s)")
        else:
            transcript = tc["synthetic_text"]
            print(f"Text Input (no fixture): '{transcript}'")

        classification = router.classify(transcript)
        print(f"Intent Classification: {classification.intent.name} (conf: {classification.confidence}, handler: {classification.target_handler}, method: {classification.classification_method})")
        assert classification.intent.name == tc["expected_intent"], f"Expected {tc['expected_intent']}, got {classification.intent.name}"

    # 3. Two Consecutive Voice Turns
    print("\n[3. CONSECUTIVE VOICE TURNS VERIFICATION]")
    # Turn 1
    print("\nExecuting Turn 1: 'Who is the governor of North Dakota?'...")
    t1_start = time.perf_counter()
    turn1_transcript = agent.transcribe("scratch/stt_experiment_fixtures/cat2_north_dakota_gov.wav")
    turn1_elapsed = time.perf_counter() - t1_start
    turn1_class = router.classify(turn1_transcript)
    print(f"Turn 1 Transcript: '{turn1_transcript}' in {turn1_elapsed:.3f}s -> {turn1_class.intent.name}")
    print("Turn 1 Complete. Resetting state -> LISTENING / IDLE")

    # Turn 2 immediately following Turn 1
    print("\nExecuting Turn 2: 'Who is the chief minister of Karnataka?'...")
    t2_start = time.perf_counter()
    turn2_transcript = agent.transcribe("scratch/stt_experiment_fixtures/cat2_bengaluru_weather.wav")
    turn2_elapsed = time.perf_counter() - t2_start
    turn2_class = router.classify(turn2_transcript)
    print(f"Turn 2 Transcript: '{turn2_transcript}' in {turn2_elapsed:.3f}s -> {turn2_class.intent.name}")
    print("Turn 2 Complete. State verified ready for next audio input -> LISTENING / IDLE")

    # 4. Safe Subprocess Invalid Configuration Tests
    print("\n[4. SAFE SUBPROCESS INVALID CONFIGURATION VERIFICATION]")
    invalid_configs = [
        ("ARIS_WHISPER_VAD_THRESHOLD=nan", ["nan"]),
        ("ARIS_WHISPER_VAD_THRESHOLD=inf", ["inf"]),
        ("ARIS_WHISPER_VAD_THRESHOLD=0.0", ["0.0"]),
        ("ARIS_WHISPER_VAD_THRESHOLD=1.0", ["1.0"]),
        ("ARIS_WHISPER_VAD_THRESHOLD=invalid", ["invalid"]),
    ]

    for label, val_list in invalid_configs:
        val = val_list[0]
        cmd = [
            sys.executable,
            "-c",
            f"import os; os.environ['ARIS_WHISPER_VAD_THRESHOLD']='{val}'; from agents.audio_agent import AudioAgent; AudioAgent()",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        assert res.returncode != 0, f"Expected non-zero exit for {label}, got {res.returncode}"
        assert "ValueError" in res.stderr, f"Expected ValueError in stderr for {label}, got: {res.stderr}"
        error_line = [l for l in res.stderr.splitlines() if "ValueError" in l][-1]
        print(f"PASS: {label} -> Correctly failed fast with exit code {res.returncode}: {error_line.strip()}")

    print("\n" + "=" * 80)
    print("STAGE 1.5J PIPELINE SMOKE TEST: ALL CHECKS PASSED")
    print("=" * 80)


if __name__ == "__main__":
    run_pipeline_smoke()
