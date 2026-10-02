import sys
sys.path.insert(0, ".")
from core.llm_manager import LLMManager
from agent import SYSTEM_PROMPT

llm = LLMManager()
user_text = "What is 2 plus 2 and who is the chief minister of Karnataka with tell me the what is the weather of today with time."
messages = [
    {"role": "system", "content": SYSTEM_PROMPT},
    {"role": "user", "content": user_text}
]
res = llm.chat(messages, model=llm.text_model)
print("--- RAW LLM RESPONSE ---")
print(res)
print("--- END ---")
