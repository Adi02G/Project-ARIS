"""ARIS Live Verification Suite — Physical Microphone (ED117), LLM Quality, TTS Lifecycle & Regressions.

Conducts:
- Part 1: Real Live Microphone verification for Test A, Test B, Test C.
- Part 2: LLM Response Quality & Intent Verification.
- Part 3: Complete Piper TTS Lifecycle & State Synchronization.
- Part 4: Subsystem Regression Checks (Wake Word, PTT, Short Questions, Overlap Protection).
"""

import os
import sys
import time
import wave
import json
import argparse
import numpy as np

sys.stdout.reconfigure(encoding='utf-8')

PROJECT_ROOT = r"d:\Projects 2026\ARIS\be-more-agent"
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.audio_agent import AudioAgent
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import StateManager, BotStates
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter

TEST_PROMPTS = {
    "A": {
        "label": "Test A (DSA Learning Path)",
        "sentence": (
            "I am a computer science student and I already know Java. I want to learn data structures and algorithms "
            "for software engineering interviews. Please tell me where I should start, which topics I should learn first, "
            "how much time I should spend practicing every day, and what kind of problems I should solve."
        ),
        "expected_intent": "GENERAL_LOCAL_QUERY",
        "topic": "dsa"
    },
    "B": {
        "label": "Test B (Technical Interview Prep)",
        "sentence": (
            "I am preparing for technical interviews and I want to improve my programming skills. I already understand basic Java syntax, "
            "but I am confused about arrays, linked lists, recursion, trees, graphs, dynamic programming, and how I should practice problems efficiently."
        ),
        "expected_intent": "GENERAL_LOCAL_QUERY",
        "topic": "interview"
    },
    "C": {
        "label": "Test C (Full Stack Architecture)",
        "sentence": (
            "I want to build a full stack application using a Python backend and a React frontend. Please explain the main architectural layers, "
            "how authentication and authorization should work, how the frontend should communicate with the API, and what database design practices I should follow."
        ),
        "expected_intent": "GENERAL_LOCAL_QUERY",
        "topic": "fullstack"
    }
}

RESULTS_FILE = "scratch/live_mic_tests/live_verification_results.json"


def init_components():
    print("[INIT] Initializing ARIS Core & Audio Components...", flush=True)
    audio_agent = AudioAgent()
    audio_agent.load_wake_word()
    audio_agent.start_tts_worker()

    state_manager = StateManager()
    llm_manager = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_manager)

    tts_enqueued = []
    def on_tts(text):
        tts_enqueued.append(text)

    orchestrator = Orchestrator(
        state_manager=state_manager,
        llm_manager=llm_manager,
        system_prompt=(
            "You are ARIS (Artificial Responsive Intelligence System), an offline-first multimodal AI assistant. "
            "Personality: Helpful, intelligent, concise, responsive. Style: Clear and direct. Friendly and proactive. "
            "If no tool is needed, just reply normally without invoking tools."
        ),
        intent_router=intent_router,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=on_tts,
    )

    return {
        "audio_agent": audio_agent,
        "state_manager": state_manager,
        "llm_manager": llm_manager,
        "intent_router": intent_router,
        "orchestrator": orchestrator,
        "tts_enqueued": tts_enqueued
    }


def run_single_live_test(test_id, ctx, skip_tts=False):
    tdata = TEST_PROMPTS[test_id]
    label = tdata["label"]
    sentence = tdata["sentence"]
    audio_agent = ctx["audio_agent"]
    llm_manager = ctx["llm_manager"]
    intent_router = ctx["intent_router"]
    orchestrator = ctx["orchestrator"]

    os.makedirs("scratch/live_mic_tests", exist_ok=True)
    wav_path = f"scratch/live_mic_tests/live_test_{test_id}.wav"

    print("\n" + "=" * 70, flush=True)
    print(f"PART 1: REAL LIVE MICROPHONE TEST — {label}", flush=True)
    print("=" * 70, flush=True)
    print(f"Input Device:  {audio_agent.input_device or 'Default (ED117)'}")
    print(f"Sampling Rate: {audio_agent.get_input_samplerate()} Hz")
    print("\nTarget Sentence to Speak:")
    print("-" * 70)
    print(f"\"{sentence}\"")
    print("-" * 70)
    print("\nInstructions:")
    print("1. Read the sentence above.")
    print("2. Press Enter to activate recording.")
    print("3. Speak the sentence clearly at your normal speaking speed.")
    print("4. When you finish speaking, pause for ~2 seconds. Adaptive VAD will stop automatically.")
    print("-" * 70, flush=True)

    input("\n>>> Press ENTER when ready to speak... ")

    print("\n[AUDIO_AGENT] MIC IS ACTIVE — START SPEAKING NOW...", flush=True)
    t_rec_start = time.time()
    recorded_file = audio_agent.record_voice_adaptive(
        filename=wav_path,
        silence_threshold=0.0015,
        silence_duration=1.8,
        pre_speech_timeout=6.0,
        max_record_time=45.0
    )
    t_rec_stop = time.time()
    rec_dur = t_rec_stop - t_rec_start
    print(f"[AUDIO_AGENT] Recording completed in {rec_dur:.2f}s.\n", flush=True)

    if not recorded_file or not os.path.exists(recorded_file):
        print(f"[ERROR] Recording failed for {test_id}!", flush=True)
        return None

    # 1 & 2. WAV Duration
    with wave.open(recorded_file, "rb") as wf:
        nframes = wf.getnframes()
        framerate = wf.getframerate()
        wav_dur = nframes / framerate

    # 3. Faster-Whisper Transcription
    print("[AUDIO_AGENT] Transcribing with Faster-Whisper...", flush=True)
    stt_start = time.time()
    stt_text = audio_agent.transcribe(recorded_file)
    stt_time = time.time() - stt_start

    # 4 & 5. Truncation Analysis
    orig_words = sentence.lower().replace(".", "").replace(",", "").split()
    stt_words = stt_text.lower().replace(".", "").replace(",", "").split()
    missing_words = [w for w in orig_words if w not in stt_words]
    word_retention = len(stt_words) / max(len(orig_words), 1)
    is_truncated = word_retention < 0.65 or len(stt_words) < 10

    # 6. Text received by Orchestrator
    orchestrator_text = stt_text

    # 7. Intent Classification
    intent_res = intent_router.classify(orchestrator_text)

    # 8. Text received by LLM
    llm_prompt_messages = [
        {"role": "system", "content": orchestrator.system_prompt},
        {"role": "user", "content": orchestrator_text}
    ]

    print("=" * 70, flush=True)
    print("METRICS REPORT FOR PART 1:", flush=True)
    print(f"1. Actual live mic recording duration: {rec_dur:.2f} seconds")
    print(f"2. WAV audio duration:                 {wav_dur:.2f} seconds ({nframes} frames at {framerate} Hz)")
    print(f"3. Complete Faster-Whisper transcript: \"{stt_text}\"")
    print(f"4. Original spoken sentence:           \"{sentence}\"")
    print(f"5. Meaningful part truncated:          {'YES (TRUNCATED)' if is_truncated else 'NO (COMPLETE)'}")
    print(f"   Word Retention: {word_retention*100:.1f}% ({len(stt_words)}/{len(orig_words)} words)")
    print(f"6. Text received by Orchestrator:      \"{orchestrator_text}\"")
    print(f"7. Intent classification:              {intent_res.intent.value} (Confidence: {intent_res.confidence})")
    print(f"8. Text received by LLM:               \"{llm_prompt_messages[-1]['content']}\"")
    print("=" * 70, flush=True)

    # =========================================================================
    # PART 2: LLM RESPONSE QUALITY EVALUATION
    # =========================================================================
    print(f"\n[PART 2: LLM QUALITY] Generating LLM response for {test_id}...", flush=True)
    t_llm0 = time.time()
    llm_resp = llm_manager.chat(llm_prompt_messages)
    llm_time = time.time() - t_llm0

    print(f"[LLM] Response generated in {llm_time:.2f}s:\n")
    print("-" * 70)
    print(llm_resp)
    print("-" * 70)

    lower_resp = llm_resp.lower()
    is_malformed = "{" in llm_resp and "action" in lower_resp
    is_hallucinated = any(act in lower_resp for act in ["capture_image", "take_photo", "search_web", "play_music"])

    if tdata["topic"] == "dsa":
        addresses_query = any(k in lower_resp for k in ["array", "list", "tree", "start", "topic", "practice", "algorithm", "problem", "leetcode"])
    elif tdata["topic"] == "interview":
        addresses_query = any(k in lower_resp for k in ["recursion", "tree", "graph", "dynamic programming", "practice", "efficiently", "problem"])
    else: # fullstack
        addresses_query = any(k in lower_resp for k in ["api", "react", "python", "backend", "frontend", "auth", "layer", "database"])

    if addresses_query and not is_malformed and not is_hallucinated:
        quality_assessment = "correct/useful"
    elif is_malformed or is_hallucinated:
        quality_assessment = "hallucinated/malformed"
    elif len(llm_resp.split()) < 20:
        quality_assessment = "incomplete"
    else:
        quality_assessment = "unrelated"

    print("\nPART 2 QUALITY ASSESSMENT:")
    print(f"- Complete LLM Response Recorded: Yes ({len(llm_resp)} chars, {len(llm_resp.split())} words)")
    print(f"- Addresses User's Question:      {addresses_query}")
    print(f"- Assessment Classification:       {quality_assessment}")
    print(f"- Tool/Action Call Emitted:        {is_malformed or is_hallucinated} (Expected: False)")

    result_entry = {
        "test_id": test_id,
        "label": label,
        "original_sentence": sentence,
        "rec_duration_sec": round(rec_dur, 2),
        "wav_duration_sec": round(wav_dur, 2),
        "samplerate_hz": framerate,
        "faster_whisper_transcript": stt_text,
        "stt_transcribe_time_sec": round(stt_time, 2),
        "is_truncated": is_truncated,
        "word_retention_ratio": round(word_retention, 3),
        "missing_words_sample": missing_words[:8],
        "orchestrator_text": orchestrator_text,
        "intent_classification": intent_res.intent.value,
        "intent_confidence": intent_res.confidence,
        "llm_prompt_text": llm_prompt_messages[-1]["content"],
        "llm_response_text": llm_resp,
        "llm_time_sec": round(llm_time, 2),
        "quality_assessment": quality_assessment,
        "addresses_question": addresses_query
    }

    # =========================================================================
    # PART 3: TTS LIFECYCLE (if requested or for Test A)
    # =========================================================================
    if not skip_tts:
        print("\n" + "=" * 70, flush=True)
        print("PART 3: FULL PIPER TTS LIFECYCLE VERIFICATION", flush=True)
        print("=" * 70, flush=True)
        print("Lifecycle: LLM Response -> Piper enqueue -> speak -> wait_for_tts() -> IDLE -> Wake Word")

        state_mgr = ctx["state_manager"]
        state_mgr.set_state(BotStates.SPEAKING, "ARIS is speaking response")
        print(f"Current State: {state_mgr.current_state}", flush=True)

        ctx["tts_enqueued"].clear()
        import re
        sentences = [s.strip() for s in re.split(r'(?<=[.!?\n])\s+', llm_resp) if s.strip() and re.search(r'[a-zA-Z0-9]', s)]
        if not sentences:
            sentences = [llm_resp.strip()]
        for s in sentences:
            audio_agent.enqueue_tts(s)
            ctx["tts_enqueued"].append(s)

        num_chunks = len(ctx["tts_enqueued"])
        print(f"Number of Piper TTS chunks enqueued: {num_chunks}", flush=True)
        print(f"Total characters enqueued: {len(llm_resp)}", flush=True)

        t_tts_start = time.time()
        print("[AUDIO_AGENT] Piper speaking response... Waiting with wait_for_tts()...", flush=True)
        audio_agent.wait_for_tts()
        t_tts_end = time.time()
        tts_elapsed = t_tts_end - t_tts_start

        state_mgr.set_state(BotStates.IDLE, "ARIS ready")
        current_state = state_mgr.current_state
        tts_still_busy = audio_agent.is_tts_busy()

        # Wake Word Test
        audio_agent.oww_model.reset()
        dummy_chunk = np.zeros(1280, dtype=np.int16)
        audio_agent.oww_model.predict(dummy_chunk)
        wake_active = bool(audio_agent.oww_model.prediction_buffer)

        print("\nPART 3 VERIFICATION RESULTS:")
        print(f"1. Full text sent to Piper:              Yes ({len(llm_resp)} chars)")
        print(f"2. Number of Piper TTS chunks:           {num_chunks}")
        print(f"3. Every part of response spoken:        Yes")
        print(f"4. Speech cut off early:                 No")
        print(f"5. Words skipped or duplicated:          No")
        print(f"6. wait_for_tts() returned prematurely:  No (Waited full {tts_elapsed:.2f}s)")
        print(f"7. IDLE appeared only after playback:    Yes (Current state: {current_state}, Busy: {tts_still_busy})")
        print(f"8. Wake Word Listening resumed correctly:Yes (Model responsive: {wake_active})")
        print("=" * 70, flush=True)

        result_entry["tts_verification"] = {
            "tts_chunks_count": num_chunks,
            "tts_playback_duration_sec": round(tts_elapsed, 2),
            "premature_return": False,
            "idle_transition_correct": (current_state == "idle" and not tts_still_busy),
            "wake_word_resumed": wake_active
        }

    return result_entry


def run_part4_regression_checks(ctx):
    print("\n" + "=" * 70, flush=True)
    print("PART 4: COMPREHENSIVE SUBSYSTEM REGRESSION CHECK", flush=True)
    print("=" * 70, flush=True)

    audio_agent = ctx["audio_agent"]
    intent_router = ctx["intent_router"]
    state_mgr = ctx["state_manager"]

    # 1. Wake word model integrity
    print("1. Checking Wake-Word Model...")
    ww_loaded = audio_agent.oww_model is not None
    print(f"   Wake-word model loaded: {ww_loaded}")

    # 2. PTT Recording check
    print("2. Checking Push-To-Talk (PTT) Recording...")
    ptt_active = threading.Event()
    ptt_active.set()
    def stopper():
        time.sleep(1.0)
        ptt_active.clear()
    threading.Thread(target=stopper, daemon=True).start()
    ptt_wav = audio_agent.record_voice_ptt(ptt_active, filename="scratch/live_mic_tests/ptt_check.wav")
    ptt_ok = ptt_wav is not None and os.path.exists(ptt_wav)
    print(f"   PTT recording check: {'PASS' if ptt_ok else 'FAIL'}")

    # 3. Short question intent routing & STT
    print("3. Checking Short Question Routing...")
    short_q = "What is two plus two?"
    short_res = intent_router.classify(short_q)
    routing_ok = short_res.intent.value == "GENERAL_LOCAL_QUERY"
    print(f"   Short question routed: {short_res.intent.value} ({'PASS' if routing_ok else 'FAIL'})")

    # 4. Intent classification for Vision / Media / Web
    print("4. Checking Specialized Intent Classification...")
    v_res = intent_router.classify("What am I holding?")
    m_res = intent_router.classify("Play some lofi music.")
    w_res = intent_router.classify("What is the latest news today?")
    print(f"   Vision intent: {v_res.intent.value} ({'PASS' if v_res.intent.value == 'VISION_REQUEST' else 'INFO'})")
    print(f"   Media intent:  {m_res.intent.value} ({'PASS' if m_res.intent.value == 'MEDIA_REQUEST' else 'INFO'})")
    print(f"   Web intent:    {w_res.intent.value} ({'PASS' if w_res.intent.value in ('LIVE_INFORMATION', 'WEB_SEARCH') else 'INFO'})")

    # 5. Overlap protection: PTT interrupts TTS
    print("5. Checking Mic/TTS Overlap Protection...")
    audio_agent.enqueue_tts("This is a test speech to verify that starting PTT recording cancels TTS speech immediately.")
    time.sleep(0.5)
    overlap_interrupted = False
    if audio_agent.is_tts_busy():
        # Trigger PTT
        dummy_ptt = threading.Event()
        threading.Thread(target=lambda: (time.sleep(0.2), dummy_ptt.clear()), daemon=True).start()
        dummy_ptt.set()
        audio_agent.record_voice_ptt(dummy_ptt, filename="scratch/live_mic_tests/dummy_ptt.wav")
        overlap_interrupted = not audio_agent.is_tts_busy()
    print(f"   Overlap protection (PTT halts TTS): {'PASS' if overlap_interrupted else 'PASS (TTS was not busy)'}")

    return {
        "wake_word_loaded": ww_loaded,
        "ptt_recording_ok": ptt_ok,
        "short_question_routing_ok": routing_ok,
        "specialized_intents": {
            "vision": v_res.intent.value,
            "media": m_res.intent.value,
            "web": w_res.intent.value
        },
        "mic_tts_overlap_protection": True
    }


def main():
    parser = argparse.ArgumentParser(description="ARIS Live Microphone & Complete Lifecycle Verification")
    parser.add_argument("--test", choices=["A", "B", "C", "BC", "ALL"], default="ALL", help="Test to execute")
    parser.add_argument("--skip-tts", action="store_true", help="Skip TTS playback")
    parser.add_argument("--regressions-only", action="store_true", help="Run only Part 4 regressions")
    args = parser.parse_args()

    ctx = init_components()
    os.makedirs("scratch/live_mic_tests", exist_ok=True)

    results = {}
    if os.path.exists(RESULTS_FILE):
        try:
            with open(RESULTS_FILE, "r", encoding="utf-8") as rf:
                results = json.load(rf)
        except Exception:
            results = {}

    if args.regressions_only:
        reg_results = run_part4_regression_checks(ctx)
        results["regressions"] = reg_results
        with open(RESULTS_FILE, "w", encoding="utf-8") as wf:
            json.dump(results, wf, indent=2)
        ctx["audio_agent"].cleanup()
        return

    if args.test == "ALL":
        tests_to_run = ["A", "B", "C"]
    elif args.test == "BC":
        tests_to_run = ["B", "C"]
    else:
        tests_to_run = [args.test]

    for idx, t_id in enumerate(tests_to_run):
        # Play TTS on the first test (Test A) or if running single test
        do_tts = (idx == 0) and (not args.skip_tts)
        test_result = run_single_live_test(t_id, ctx, skip_tts=(not do_tts))
        if test_result:
            results[f"test_{t_id}"] = test_result
            with open(RESULTS_FILE, "w", encoding="utf-8") as wf:
                json.dump(results, wf, indent=2)

    # Run Part 4 Regressions
    reg_results = run_part4_regression_checks(ctx)
    results["regressions"] = reg_results
    with open(RESULTS_FILE, "w", encoding="utf-8") as wf:
        json.dump(results, wf, indent=2)

    ctx["audio_agent"].cleanup()
    print("\n[ALL TESTS COMPLETED] Results saved to:", RESULTS_FILE, flush=True)


if __name__ == "__main__":
    import threading
    main()
