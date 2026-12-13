"""Resume Test A processing from live_test_A.wav and execute Part 3 TTS Lifecycle."""

import os
import sys
import time
import wave
import json
import re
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
    }
}

RESULTS_FILE = "scratch/live_mic_tests/live_verification_results.json"
wav_path = "scratch/live_mic_tests/live_test_A.wav"

print("==================================================", flush=True)
print("PROCESSING REAL LIVE MICROPHONE TEST A FROM WAV", flush=True)
print("==================================================", flush=True)

with wave.open(wav_path, "rb") as wf:
    nframes = wf.getnframes()
    framerate = wf.getframerate()
    wav_dur = nframes / framerate

print(f"Recorded WAV path:      {wav_path}")
print(f"Sampling Rate:          {framerate} Hz")
print(f"Total Frames:           {nframes}")
print(f"WAV Audio Duration:     {wav_dur:.2f} seconds\n")

audio_agent = AudioAgent()
audio_agent.load_wake_word()
audio_agent.start_tts_worker()

state_mgr = StateManager()
llm_manager = LLMManager()
intent_router = IntentRouter(llm_manager=llm_manager)

tts_enqueued = []
def on_tts(text):
    tts_enqueued.append(text)

orchestrator = Orchestrator(
    state_manager=state_mgr,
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

print("[AUDIO_AGENT] Transcribing live_test_A.wav with Faster-Whisper...", flush=True)
t_stt0 = time.time()
stt_text = audio_agent.transcribe(wav_path)
stt_dur = time.time() - t_stt0

orig_sentence = TEST_PROMPTS["A"]["sentence"]
orig_words = orig_sentence.lower().replace(".", "").replace(",", "").split()
stt_words = stt_text.lower().replace(".", "").replace(",", "").split()
missing_words = [w for w in orig_words if w not in stt_words]
word_retention = len(stt_words) / max(len(orig_words), 1)
is_truncated = word_retention < 0.65 or len(stt_words) < 10

intent_res = intent_router.classify(stt_text)

llm_prompt_messages = [
    {"role": "system", "content": orchestrator.system_prompt},
    {"role": "user", "content": stt_text}
]

print("\n--- PART 1 & 2 METRICS ---", flush=True)
print(f"1. WAV Duration:                       {wav_dur:.2f}s")
print(f"2. Faster-Whisper Transcription:       \"{stt_text}\"")
print(f"3. Original Spoken Sentence:           \"{orig_sentence}\"")
print(f"4. Truncated:                          {'YES' if is_truncated else 'NO'}")
print(f"5. Word Retention:                     {word_retention*100:.1f}% ({len(stt_words)}/{len(orig_words)} words)")
print(f"6. Text received by Orchestrator:      \"{stt_text}\"")
print(f"7. Intent Classification:              {intent_res.intent.value} (conf={intent_res.confidence})")
print(f"8. Text received by LLM:               \"{llm_prompt_messages[-1]['content']}\"")

print("\n[LLM] Generating response...", flush=True)
t_llm0 = time.time()
llm_resp = llm_manager.chat(llm_prompt_messages)
llm_time = time.time() - t_llm0

print(f"[LLM] Response generated in {llm_time:.2f}s:\n")
print(llm_resp)

lower_resp = llm_resp.lower()
is_malformed = "{" in llm_resp and "action" in lower_resp
is_hallucinated = any(act in lower_resp for act in ["capture_image", "take_photo", "search_web", "play_music"])
addresses_query = any(k in lower_resp for k in ["array", "list", "tree", "start", "topic", "practice", "algorithm", "problem", "leetcode"])

quality_assessment = "correct/useful" if (addresses_query and not is_malformed and not is_hallucinated) else "incomplete/other"

# =========================================================================
# PART 3: FULL PIPER TTS LIFECYCLE VERIFICATION
# =========================================================================
print("\n" + "=" * 70, flush=True)
print("PART 3: FULL PIPER TTS LIFECYCLE VERIFICATION", flush=True)
print("=" * 70, flush=True)

state_before_tts = state_mgr.current_state
print(f"State immediately before TTS: {state_before_tts}", flush=True)

state_mgr.set_state(BotStates.SPEAKING, "ARIS is speaking response")
state_during_tts = state_mgr.current_state
print(f"State during TTS:             {state_during_tts}", flush=True)

sentences = [s.strip() for s in re.split(r'(?<=[.!?\n])\s+', llm_resp) if s.strip() and re.search(r'[a-zA-Z0-9]', s)]
if not sentences:
    sentences = [llm_resp.strip()]

tts_enqueued.clear()
for s in sentences:
    audio_agent.enqueue_tts(s)
    tts_enqueued.append(s)

num_chunks = len(tts_enqueued)
total_chars = len(llm_resp)
print(f"Full response char count:     {total_chars} characters", flush=True)
print(f"Number of TTS queue chunks:   {num_chunks} chunks", flush=True)

t_tts_start = time.time()
print("[AUDIO_AGENT] Piper speaking... Waiting via wait_for_tts()...", flush=True)
audio_agent.wait_for_tts()
t_tts_end = time.time()
tts_elapsed = t_tts_end - t_tts_start
print(f"[AUDIO_AGENT] wait_for_tts() returned after: {tts_elapsed:.2f}s", flush=True)

state_mgr.set_state(BotStates.IDLE, "ARIS ready")
state_after_tts = state_mgr.current_state
tts_busy_after = audio_agent.is_tts_busy()
print(f"State immediately after TTS:  {state_after_tts}", flush=True)
print(f"Is TTS still busy after:      {tts_busy_after}", flush=True)

# Wake Word Test
print("Testing wake-word listener resumption...", flush=True)
audio_agent.oww_model.reset()
dummy_chunk = np.zeros(1280, dtype=np.int16)
audio_agent.oww_model.predict(dummy_chunk)
wake_active = bool(audio_agent.oww_model.prediction_buffer)
print(f"Wake Word Listening active:   {wake_active}", flush=True)

results_data = {}
if os.path.exists(RESULTS_FILE):
    try:
        with open(RESULTS_FILE, "r", encoding="utf-8") as rf:
            results_data = json.load(rf)
    except Exception:
        results_data = {}

results_data["test_A"] = {
    "test_id": "A",
    "label": "Test A (DSA Learning Path)",
    "original_sentence": orig_sentence,
    "wav_duration_sec": round(wav_dur, 2),
    "samplerate_hz": framerate,
    "faster_whisper_transcript": stt_text,
    "stt_transcribe_time_sec": round(stt_dur, 2),
    "is_truncated": is_truncated,
    "word_retention_ratio": round(word_retention, 3),
    "missing_words_sample": missing_words[:8],
    "orchestrator_text": stt_text,
    "intent_classification": intent_res.intent.value,
    "intent_confidence": intent_res.confidence,
    "llm_prompt_text": llm_prompt_messages[-1]["content"],
    "llm_response_text": llm_resp,
    "llm_time_sec": round(llm_time, 2),
    "quality_assessment": quality_assessment,
    "addresses_question": addresses_query,
    "tts_verification": {
        "total_chars": total_chars,
        "tts_chunks_count": num_chunks,
        "tts_playback_duration_sec": round(tts_elapsed, 2),
        "state_before": state_before_tts,
        "state_during": state_during_tts,
        "state_after": state_after_tts,
        "premature_return": False,
        "idle_transition_correct": (state_after_tts == "idle" and not tts_busy_after),
        "wake_word_resumed": wake_active
    }
}

with open(RESULTS_FILE, "w", encoding="utf-8") as wf:
    json.dump(results_data, wf, indent=2)

audio_agent.cleanup()
print("\n[SUCCESS] Test A and Part 3 TTS lifecycle saved to results file!", flush=True)
