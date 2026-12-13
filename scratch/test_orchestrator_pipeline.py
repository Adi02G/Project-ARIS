import sys
import os
sys.path.insert(0, ".")

from core.state_manager import StateManager, SoundManager
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from agent import SYSTEM_PROMPT

sound_mgr = SoundManager()
state_mgr = StateManager(sound_mgr)
llm_mgr = LLMManager()
intent_router = IntentRouter(llm_manager=llm_mgr)

tts_spoken = []

def fake_tts(text):
    tts_spoken.append(text)
    print(f"  [PIPER TTS RECEIVED]: {text}")

orchestrator = Orchestrator(
    state_manager=state_mgr,
    llm_manager=llm_mgr,
    system_prompt=SYSTEM_PROMPT,
    intent_router=intent_router,
    memory_manager=MemoryManager(MockMemoryStore()),
    tts_enqueue_callback=fake_tts,
    stream_text_callback=lambda t, newline=True: None,
)

test_queries = [
    ("TEST 1 (Local Math)", "What is 25 times 5?"),
    ("TEST 2 (General Knowledge)", "What is a binary tree?"),
    ("TEST 3 (Live Weather)", "What is the current weather in Bangalore?"),
    ("TEST 4 (Live CM)", "Who is the chief minister of Karnataka?"),
    ("TEST 5 (Live Bitcoin)", "What is the current bit coin price?"),
    ("TEST 6 (Live Dollar/Rupee)", "What is the dollar price at present? What is the dollar equal to Indian rupees nowadays?"),
    ("TEST 7 (Compound Query: Math + CM + Weather + Time)", "What is 2 plus 2 and who is the chief minister of Karnataka with tell me the what is the weather of today with time."),
]

for label, query in test_queries:
    print(f"\n{'='*60}")
    print(f"RUNNING: {label}")
    print(f"USER QUERY: '{query}'")
    tts_spoken.clear()
    orchestrator.handle_request(query)
    print(f"TOTAL TTS CHUNKS: {len(tts_spoken)}")
    for i, chunk in enumerate(tts_spoken):
        # Check if internal JSON or raw markdown leaked
        has_json = "{" in chunk or "action" in chunk.lower() and ":" in chunk
        has_url = "http://" in chunk or "https://" in chunk
        if has_json or has_url:
            print(f"  [ERROR] Leaked JSON or URL in chunk {i}: {chunk}")
        else:
            print(f"  [CLEAN SPEECH {i}]: {chunk}")

print("\n--- ALL TESTS COMPLETED ---")
