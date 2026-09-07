"""ARIS Intent Router — Determine request routing and execution paths.

Classifies incoming user queries into local, online, vision, media,
system, memory, or complex multi-step task intents.
Adheres to the core ARIS principle: 'Local by Default, Internet When Necessary'.
"""

from dataclasses import dataclass
from enum import Enum
import json
import re
from typing import Optional


class Intent(str, Enum):
    GENERAL_LOCAL_QUERY = "GENERAL_LOCAL_QUERY"
    LIVE_INFORMATION = "LIVE_INFORMATION"
    WEB_SEARCH = "WEB_SEARCH"
    MEDIA_REQUEST = "MEDIA_REQUEST"
    VISION_REQUEST = "VISION_REQUEST"
    SYSTEM_COMMAND = "SYSTEM_COMMAND"
    MEMORY_REQUEST = "MEMORY_REQUEST"
    COMPLEX_MULTI_STEP_TASK = "COMPLEX_MULTI_STEP_TASK"


INTENT_METADATA = {
    Intent.GENERAL_LOCAL_QUERY: {
        "target_handler": "local_llm",
        "requires_internet": False,
        "description": "Offline reasoning, general knowledge, code, creative writing, explanations.",
    },
    Intent.LIVE_INFORMATION: {
        "target_handler": "internet_agent",
        "requires_internet": True,
        "description": "Real-time updates such as current weather, live sports scores, today's news.",
    },
    Intent.WEB_SEARCH: {
        "target_handler": "internet_agent",
        "requires_internet": True,
        "description": "Explicit web queries, Google/DuckDuckGo searches, internet lookups.",
    },
    Intent.MEDIA_REQUEST: {
        "target_handler": "media_agent",
        "requires_internet": True,
        "description": "Playing songs, music playback, YouTube audio, pause/resume commands.",
    },
    Intent.VISION_REQUEST: {
        "target_handler": "vision_agent",
        "requires_internet": False,
        "description": "Camera capture, visual question answering, describing scene or objects.",
    },
    Intent.SYSTEM_COMMAND: {
        "target_handler": "system_agent",
        "requires_internet": False,
        "description": "Device time, battery status, system volume, shutdown, hardware controls.",
    },
    Intent.MEMORY_REQUEST: {
        "target_handler": "memory_manager",
        "requires_internet": False,
        "description": "Memory resets, remembering personal facts, retrieving stored preferences.",
    },
    Intent.COMPLEX_MULTI_STEP_TASK: {
        "target_handler": "task_planner",
        "requires_internet": False,
        "description": "Tasks requiring multi-step decomposition, comparisons, or multi-agent plans.",
    },
}


@dataclass
class IntentResult:
    intent: Intent
    confidence: float
    entity: Optional[str] = None
    target_handler: str = "local_llm"
    requires_internet: bool = False
    classification_method: str = "deterministic"

    def to_dict(self) -> dict:
        return {
            "intent": self.intent.value,
            "confidence": round(self.confidence, 2),
            "entity": self.entity,
            "target_handler": self.target_handler,
            "requires_internet": self.requires_internet,
            "classification_method": self.classification_method,
        }


class IntentRouter:
    """Classifies user queries to route them to the appropriate ARIS agent or tool."""

    # Deterministic regex patterns for fast, 0-latency matching
    VISION_PATTERNS = [
        r"\b(what('s| is) this|what am i holding|describe what you see|what do you see)\b",
        r"\b(look at (this|that|me)|take a picture|can you see (this|that|anything))\b",
        r"\b(what is in front of you|look and tell|read this text|what is this object)\b",
    ]

    MEMORY_PATTERNS = [
        r"\b(forget everything|reset memory|wipe memory|clear memory|clear conversation)\b",
        r"\b(remember that|don't forget that|save this to memory|what is my name)\b",
    ]

    SYSTEM_PATTERNS = [
        r"\b(what time is it|current time|what is the time|tell me the time|check time)\b",
        r"\b(battery level|battery status|system status|shutdown system|power off)\b",
    ]

    MEDIA_PATTERNS = [
        r"\b(play (a )?(song|track|music|lofi|youtube|podcast))\b",
        r"\b(play .+? (on|from) youtube)\b",
        r"\b(pause music|stop music|resume music|next track)\b",
    ]

    SEARCH_PATTERNS = [
        r"\b(search (the )?web for|search for|search online for|look up on the web|google)\b",
        r"\b(browse the internet for|search duckduckgo for)\b",
    ]

    LIVE_PATTERNS = [
        r"\b(what('s| is) the weather|weather today|weather forecast|temperature outside)\b",
        r"\b(latest news|today's news|breaking news|current stock price|who won the game)\b",
    ]

    COMPLEX_PATTERNS = [
        r"\b(compare .+? and .+? and (summarize|tell me|find))\b",
        r"\b(first .+? then .+?)\b",
    ]

    def __init__(self, llm_manager=None):
        self.llm_manager = llm_manager

    def classify_deterministic(self, text: str, img_path: Optional[str] = None) -> Optional[IntentResult]:
        """Fast, rule-based classification using regex."""
        clean_text = text.strip()
        lower_text = clean_text.lower()

        # If an image was passed or camera frame is attached, it is definitely a vision request
        if img_path:
            return IntentResult(
                intent=Intent.VISION_REQUEST,
                confidence=1.0,
                entity=clean_text,
                target_handler=INTENT_METADATA[Intent.VISION_REQUEST]["target_handler"],
                requires_internet=False,
                classification_method="deterministic_image_present",
            )

        # 1. Vision patterns (camera triggers)
        for pattern in self.VISION_PATTERNS:
            if re.search(pattern, lower_text):
                return self._create_result(Intent.VISION_REQUEST, 0.95, clean_text)

        # 2. Memory patterns
        for pattern in self.MEMORY_PATTERNS:
            if re.search(pattern, lower_text):
                return self._create_result(Intent.MEMORY_REQUEST, 0.95, clean_text)

        # 3. System patterns
        for pattern in self.SYSTEM_PATTERNS:
            if re.search(pattern, lower_text):
                return self._create_result(Intent.SYSTEM_COMMAND, 0.95, clean_text)

        # 4. Explicit web search patterns
        for pattern in self.SEARCH_PATTERNS:
            match = re.search(pattern, lower_text)
            if match:
                query = clean_text[match.end():].strip()
                if not query:
                    query = clean_text
                return self._create_result(Intent.WEB_SEARCH, 0.95, query)

        # 5. Live information patterns
        for pattern in self.LIVE_PATTERNS:
            if re.search(pattern, lower_text):
                return self._create_result(Intent.LIVE_INFORMATION, 0.90, clean_text)

        # 6. Media patterns
        for pattern in self.MEDIA_PATTERNS:
            match = re.search(pattern, lower_text)
            if match:
                media_query = re.sub(r"^(play|stream|listen to)\s+", "", clean_text, flags=re.IGNORECASE).strip()
                return self._create_result(Intent.MEDIA_REQUEST, 0.90, media_query)

        # 7. Complex multi-step task patterns
        for pattern in self.COMPLEX_PATTERNS:
            if re.search(pattern, lower_text):
                return self._create_result(Intent.COMPLEX_MULTI_STEP_TASK, 0.85, clean_text)

        return None

    def classify_llm(self, text: str) -> Optional[IntentResult]:
        """Fallback classification using local LLM when rules are uncertain."""
        if not self.llm_manager:
            return None

        prompt = [
            {
                "role": "system",
                "content": (
                    "You are the ARIS Intent Classifier. Classify the user query into exactly ONE intent:\n"
                    "- GENERAL_LOCAL_QUERY (general knowledge, coding, creative, offline questions)\n"
                    "- LIVE_INFORMATION (real-time live info like current weather, sports scores, today's news)\n"
                    "- WEB_SEARCH (user explicitly asking to search the web or google something)\n"
                    "- MEDIA_REQUEST (play music, song, youtube, audio controls)\n"
                    "- VISION_REQUEST (asking about what is visible to the camera)\n"
                    "- SYSTEM_COMMAND (check time, battery, device controls)\n"
                    "- MEMORY_REQUEST (reset memory, recall personal user facts)\n"
                    "- COMPLEX_MULTI_STEP_TASK (multi-step requests with comparisons or chaining)\n\n"
                    "Respond with ONLY a JSON object: {\"intent\": \"<INTENT>\", \"entity\": \"<extracted topic/query>\"}"
                ),
            },
            {"role": "user", "content": text},
        ]

        try:
            response_text = self.llm_manager.chat(prompt, model=self.llm_manager.text_model)
            match = re.search(r"\{.*\}", response_text, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
                intent_str = data.get("intent", "").upper().strip()
                entity = data.get("entity") or text
                if intent_str in Intent.__members__:
                    intent_enum = Intent[intent_str]
                    return self._create_result(
                        intent_enum,
                        0.80,
                        entity,
                        method="llm_classifier",
                    )
        except Exception as e:
            print(f"[INTENT_ROUTER] LLM classification error: {e}", flush=True)

        return None

    def classify(self, text: str, img_path: Optional[str] = None, use_llm_fallback: bool = False) -> IntentResult:
        """Main classification entry point.
        
        Evaluates deterministic rules first (0 latency). If no rule matches,
        optionally calls the local LLM classifier, or defaults to GENERAL_LOCAL_QUERY (Local by Default).
        """
        # Step 1: Rule-based matching
        deterministic_result = self.classify_deterministic(text, img_path=img_path)
        if deterministic_result:
            return deterministic_result

        # Step 2: LLM classifier fallback if requested
        if use_llm_fallback and self.llm_manager:
            llm_result = self.classify_llm(text)
            if llm_result:
                return llm_result

        # Step 3: Default to GENERAL_LOCAL_QUERY (Local by Default!)
        return self._create_result(
            Intent.GENERAL_LOCAL_QUERY,
            confidence=0.75,
            entity=text,
            method="default_local",
        )

    def _create_result(
        self,
        intent: Intent,
        confidence: float,
        entity: Optional[str] = None,
        method: str = "deterministic",
    ) -> IntentResult:
        meta = INTENT_METADATA.get(intent, {})
        return IntentResult(
            intent=intent,
            confidence=confidence,
            entity=entity,
            target_handler=meta.get("target_handler", "local_llm"),
            requires_internet=meta.get("requires_internet", False),
            classification_method=method,
        )
