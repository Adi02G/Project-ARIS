"""ARIS Intent Router — Determine request routing and execution paths.

Classifies incoming user queries into local, online, vision, media,
system, memory, or complex multi-step task intents.
Adheres to the core ARIS principle: 'Local by Default, Internet When Necessary'.
"""

from dataclasses import dataclass, field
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


class MemoryAction(str, Enum):
    SAVE = "memory_save"
    RECALL = "memory_recall"
    FORGET = "memory_forget"
    CLEAR = "memory_clear"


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
        "description": "Explicit web queries, Brave/Google searches, internet lookups.",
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
    sub_intents: list[Intent] = field(default_factory=list)
    actions_needed: list[dict] = field(default_factory=list)
    is_compound: bool = False

    def to_dict(self) -> dict:
        return {
            "intent": self.intent.value,
            "confidence": round(self.confidence, 2),
            "entity": self.entity,
            "target_handler": self.target_handler,
            "requires_internet": self.requires_internet,
            "classification_method": self.classification_method,
            "sub_intents": [i.value for i in self.sub_intents],
            "actions_needed": self.actions_needed,
            "is_compound": self.is_compound,
        }


class IntentRouter:
    """Classifies user queries to route them to the appropriate ARIS agent or tool."""

    # Deterministic regex patterns for fast, 0-latency matching
    VISION_PATTERNS = [
        r"\b(what('s| is) this|what am i holding|describe (what (you|u) (can )?see|this image|the image)|what (do|can) (you|u) see)\b",
        r"\b(look at (this|that|me)|take a picture|can (you|u) see (this|that|anything))\b",
        r"\b(what is in front of (you|u|me)|look and tell|read (the |this )?text|what is this object)\b",
    ]

    SYSTEM_PATTERNS = [
        r"\b(what time is it|current time|what is the time|tell me the time|check time|with time)\b",
        r"\b(battery level|battery status|system status|shutdown system|power off)\b",
    ]

    MEDIA_PATTERNS = [
        r"\b(play (a )?(song|track|music|lofi|youtube|podcast))\b",
        r"\b(play .+? (on|from) youtube)\b",
        r"^(please\s+)?(pause|resume|unpause|continue|stop)(\s+(the\s+)?(music|playback|audio|song|track))?[.!]?$",
        # Note: The sport/game blocklist below is deliberately incomplete; it provides
        # deterministic safeguards for common physical games/activities while allowing media
        # queries (e.g. highlights) and passing unlisted sports through to standard routing.
        r"^(?:please\s+)?(?:(?:can|could)\s+you\s+(?:please\s+)?|i\s+want\s+(?:you\s+)?to\s+)?(play\s+(?!(?:.+?\s+)?with\s+(?:me|us)\s*[.?!]?$)(?!with\b|a\s+game\b|games?\b|chess\b|cards\b|poker\b|(?:football|soccer|basketball|baseball|cricket|tennis|volleyball|badminton|golf)(?!\s+(?:highlights?|match(?:es)?|videos?|clips?|theme|songs?))\b).+)$",
        r"\b(pause music|stop music|resume music|next track)\b",
    ]

    SEARCH_PATTERNS = [
        r"\b(search (the )?web for|search for|search online for|look up on the web|google|brave search)\b",
        r"\b(browse the internet for|search duckduckgo for|search brave for)\b",
    ]

    LIVE_PATTERNS = [
        r"\b(weather|temperature|weather forecast|weather today|weather of today)\b",
        r"\b(latest news(?!\s+updates?\b)|today's news|breaking news|news headlines?|who won the game|latest score)\b",
        r"\b(chief minister|prime minister|president of|governor of|who is (the )?(current )?(chief minister|prime minister|president|governor))\b",
        r"\b(bit\s*coin|crypto|cryptocurrency|dollar price|dollar rate|rupee rate|exchange rate|stock price|gold price|share price)\b",
        r"\b((current |market |today'?s )?price of (bit\s*coin|crypto|dollar|gold|stocks?|shares?))\b",
        r"\b(what is the (dollar|bit\s*coin|crypto|stock) (equal to|worth|price|rate))\b",
        r"\b(what is the (current |present )?(bit\s*coin|dollar|crypto|gold) price)\b",
        r"\b(?:latest|recent|new|current)\s+(?:(?:developments?|news|versions?|releases?|updates?|research(?:\s+papers?)?|papers?|trends?)\s+(?:in|on|about|for|regarding|of)\s+(?!my\b)(?:the\s+)?([a-zA-Z0-9+#_.-]+(?:\s+[a-zA-Z0-9+#_.-]+)*)|(?:(?!my\b|(?:developments?|news|versions?|releases?|updates?|research|papers?|trends?)\b)([a-zA-Z0-9+#_.-]+)\s+(?:developments?|news|versions?|releases?|updates?|research(?:\s+papers?)?|papers?|trends?)))\b",
    ]

    COMPLEX_PATTERNS = [
        r"\b(compare .+? and .+? and (summarize|tell me|find))\b",
        r"\b(first .+? then .+?)\b",
    ]

    # Explicit Memory Directives Parser
    _SAVE_PREFIX_RE = re.compile(
        r"^(?:please\s+)?(?:"
        r"remember\s+that|"
        r"remember|"
        r"don'?t\s+forget\s+that|"
        r"don'?t\s+forget|"
        r"do\s+not\s+forget\s+that|"
        r"do\s+not\s+forget|"
        r"save\s+(?:this\s+)?to\s+memory(?:\s+that|:)?|"
        r"store\s+(?:this\s+)?in\s+memory(?:\s+that|:)?"
        r")\s+",
        re.IGNORECASE,
    )

    def _parse_memory_clear(self, text: str) -> Optional[dict]:
        """Parse explicit commands to wipe/clear stored memories or conversation history."""
        lower = text.lower().strip().rstrip(".!")

        # Explicit long-term memory clearing
        if re.search(
            r"^(?:please\s+)?(?:clear|delete|wipe|reset|forget)\s+all\s+(?:my\s+)?(?:saved\s+)?memories$",
            lower,
        ) or re.search(
            r"^(?:please\s+)?forget\s+everything\s+(?:you\s+remember\s+about\s+me|about\s+me)$",
            lower,
        ) or re.search(
            r"^(?:please\s+)?(?:delete|clear|wipe)\s+all\s+(?:saved\s+)?memories$",
            lower,
        ) or re.search(
            r"^(?:please\s+)?clear\s+my\s+memories$",
            lower,
        ):
            return {"action": MemoryAction.CLEAR.value, "scope": "all_memories"}

        # Explicit short-term conversation reset
        if re.search(
            r"^(?:please\s+)?(?:clear|reset|wipe)\s+(?:our\s+|the\s+)?conversation(?:\s+memory|\s+history)?$",
            lower,
        ) or re.search(
            r"^(?:please\s+)?reset\s+memory$",
            lower,
        ):
            return {"action": MemoryAction.CLEAR.value, "scope": "conversation"}

        return None

    def _parse_memory_recall_phrase(self, text: str) -> Optional[dict]:
        """Parse a single recall query phrase asking what ARIS remembers."""
        lower = text.lower().strip().rstrip(".?!")

        # 1. Category-specific recall
        cat_match = re.search(
            r"^(?:please\s+)?(?:what\s+do\s+you\s+remember|tell\s+me\s+what\s+you\s+remember|what\s+are|what\s+do\s+you\s+know)\s+about\s+my\s+(preferences?|profile|facts?)$",
            lower,
        )
        if not cat_match:
            cat_match = re.search(
                r"^(?:what\s+are|tell\s+me)\s+my\s+(preferences?|profile)$",
                lower,
            )
        if cat_match:
            raw_cat = cat_match.group(1).rstrip("s")
            return {"action": MemoryAction.RECALL.value, "category": raw_cat, "key": None}

        # 2. Key-specific recall
        fav_match = re.search(
            r"^(?:(?:what\s+do\s+you\s+remember\s+about|tell\s+me\s+what\s+you\s+remember\s+about|do\s+you\s+remember|do\s+you\s+know|what\s+is|what's|what\s+are)\s+my\s+favou?rite\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?))$",
            lower,
        )
        if fav_match:
            item = fav_match.group(1).strip().replace(" ", "_")
            if item == "colors":
                item = "color"
            return {"action": MemoryAction.RECALL.value, "category": "preference", "key": f"favorite_{item}"}

        key_match = re.search(
            r"^(?:what\s+do\s+you\s+remember\s+about|tell\s+me\s+what\s+you\s+remember\s+about|do\s+you\s+remember|do\s+you\s+know)\s+my\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)$",
            lower,
        )
        if key_match:
            k = key_match.group(1).strip().replace(" ", "_")
            if k in ("favorite_colors", "favorite_color", "colors"):
                return {"action": MemoryAction.RECALL.value, "category": "preference", "key": "favorite_color"}
            return {"action": MemoryAction.RECALL.value, "category": None, "key": k}

        prof_match = re.search(
            r"^(?:what\s+is|what's)\s+my\s+(name|city|location|birthday|age|occupation|job)$",
            lower,
        )
        if prof_match:
            k = prof_match.group(1).strip()
            return {"action": MemoryAction.RECALL.value, "category": "profile", "key": k}

        if re.search(r"^(?:who\s+am\s+i|what\s+is\s+my\s+name|what's\s+my\s+name)$", lower):
            return {"action": MemoryAction.RECALL.value, "category": "profile", "key": "name"}

        # 3. General recall
        if re.search(
            r"^(?:please\s+)?(?:what\s+do\s+you\s+remember(?:\s+about\s+me)?|tell\s+me\s+what\s+you\s+remember(?:\s+about\s+me)?|what\s+do\s+you\s+know\s+about\s+me|do\s+you\s+remember\s+(?:anything\s+about\s+me|me)|list\s+(?:my\s+|all\s+)?memories|show\s+(?:my\s+|all\s+)?memories|what\s+memories\s+do\s+you\s+have)$",
            lower,
        ):
            return {"action": MemoryAction.RECALL.value, "category": None, "key": None}

        return None

    def _parse_memory_recall(self, text: str) -> Optional[dict]:
        """Parse explicit queries asking what ARIS remembers, resilient to STT repetitions."""
        res = self._parse_memory_recall_phrase(text)
        if res:
            return res

        clean = text.strip()

        # Check for phrase repetitions from STT
        collapsed = re.sub(r"\b(.{4,60}?)(?:[\s,.;!?]+)\1\b", r"\1", clean, flags=re.IGNORECASE).strip()
        if collapsed != clean:
            res = self._parse_memory_recall_phrase(collapsed)
            if res:
                return res

        # Check multi-sentence segments
        segments = [s.strip() for s in re.split(r"[.!?;\n]+", clean) if s.strip()]
        if len(segments) > 1:
            for seg in segments:
                res = self._parse_memory_recall_phrase(seg)
                if res:
                    return res

        return None

    def _parse_memory_forget(self, text: str) -> Optional[dict]:
        """Parse explicit commands to delete or forget a memory."""
        lower = text.lower().strip().rstrip(".!")

        fav_match = re.search(
            r"^(?:please\s+)?(?:forget|delete|remove)\s+(?:that\s+)?my\s+favorite\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)(?:\s+(?:is|was)\s+(.+))?$",
            lower,
        )
        if fav_match:
            k = f"favorite_{fav_match.group(1).strip().replace(' ', '_')}"
            v = fav_match.group(2).strip() if fav_match.group(2) else None
            return {"action": MemoryAction.FORGET.value, "key": k, "value": v}

        item_match = re.search(
            r"^(?:please\s+)?(?:forget|delete|remove)\s+(?:that\s+)?my\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)(?:\s+(?:is|was)\s+(.+))?$",
            lower,
        )
        if item_match:
            k = item_match.group(1).strip().replace(" ", "_")
            v = item_match.group(2).strip() if item_match.group(2) else None
            return {"action": MemoryAction.FORGET.value, "key": k, "value": v}

        city_match = re.search(
            r"^(?:please\s+)?(?:forget|delete|remove)\s+that\s+i\s+live\s+in\s+(.+)$",
            lower,
        )
        if city_match:
            return {"action": MemoryAction.FORGET.value, "key": "city", "value": city_match.group(1).strip()}

        pref_match = re.search(
            r"^(?:please\s+)?(?:forget|delete|remove)\s+that\s+i\s+(?:prefer|like|love)\s+(.+)$",
            lower,
        )
        if pref_match:
            val = pref_match.group(1).strip()
            k = "music_preference" if "music" in val else "preference"
            return {"action": MemoryAction.FORGET.value, "key": k, "value": val}

        target_match = re.search(
            r"^(?:please\s+)?(?:forget\s+(?:about\s+)?|delete\s+(?:the\s+)?memory\s+(?:about\s+|of\s+)?)(.+)$",
            lower,
        )
        if target_match:
            target = target_match.group(1).strip()
            if target:
                return {"action": MemoryAction.FORGET.value, "target": target}

        return None

    def _parse_memory_save(self, text: str) -> Optional[dict]:
        """Parse explicit commands to store a new long-term fact or preference."""
        clean_text = text.strip()
        lower = clean_text.lower()

        # False-positive guards: questions, casual banter, reminders/tasks, media titles
        if re.search(r"^(?:do\s+you|can\s+you|did\s+you|will\s+you)\s+remember\b", lower):
            return None
        if re.search(r"^remember\s+when\b", lower):
            return None
        if re.search(r"^remember\s+to\b", lower):
            return None
        if re.search(r"^remember\s+the\s+(?:song|music|track|video|movie|album)\b", lower):
            return None
        if clean_text.endswith("?") and not any(k in lower for k in ("password", "wifi", "pin")):
            return None

        match = self._SAVE_PREFIX_RE.match(clean_text)
        if not match:
            return None

        payload = clean_text[match.end():].strip().rstrip(".!")
        if not payload:
            return {"action": MemoryAction.SAVE.value, "status": "unparseable", "raw": clean_text}

        # 1. Preferences
        m = re.match(r"^my\s+favorite\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)\s+(?:is|are)\s+(.+)$", payload, re.IGNORECASE)
        if m:
            item = m.group(1).strip().replace(" ", "_").lower()
            val = m.group(2).strip()
            return {"action": MemoryAction.SAVE.value, "category": "preference", "key": f"favorite_{item}", "value": val, "status": "valid"}

        m = re.match(r"^(?:i|I)\s+(?:prefer|like|love)\s+(.+)$", payload)
        if m:
            val = m.group(1).strip()
            v_low = val.lower()
            if "music" in v_low or "genre" in v_low:
                k = "music_preference"
            elif "food" in v_low or "dish" in v_low or "cuisine" in v_low:
                k = "food_preference"
            elif "color" in v_low:
                k = "favorite_color"
            else:
                k = "preference"
            return {"action": MemoryAction.SAVE.value, "category": "preference", "key": k, "value": val, "status": "valid"}

        # 2. Profile
        m = re.match(r"^my\s+name\s+is\s+(.+)$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "name", "value": m.group(1).strip(), "status": "valid"}

        m = re.match(r"^(?:i\s+am|i'm)\s+called\s+(.+)$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "name", "value": m.group(1).strip(), "status": "valid"}

        m = re.match(r"^my\s+nickname\s+is\s+(.+)$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "nickname", "value": m.group(1).strip(), "status": "valid"}

        m = re.match(r"^(?:i\s+live\s+in|my\s+city\s+is|my\s+location\s+is|i\s+am\s+from|i'm\s+from)\s+(.+)$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "city", "value": m.group(1).strip(), "status": "valid"}

        m = re.match(r"^my\s+birthday\s+is\s+(?:on\s+)?(.+)$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "birthday", "value": m.group(1).strip(), "status": "valid"}

        m = re.match(r"^(?:my\s+age\s+is|i\s+am|i'm)\s+(\d+)(?:\s+years\s+old)?$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "age", "value": m.group(1).strip(), "status": "valid"}

        m = re.match(r"^(?:i\s+work\s+as|i'm|i\s+am)\s+(?:a|an)\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)$", payload, re.IGNORECASE)
        if m:
            return {"action": MemoryAction.SAVE.value, "category": "profile", "key": "occupation", "value": m.group(1).strip(), "status": "valid"}

        # 3. Facts
        m = re.match(r"^the\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)\s+(?:is|are)\s+(.+)$", payload, re.IGNORECASE)
        if m:
            k = m.group(1).strip().replace(" ", "_").lower()
            val = m.group(2).strip()
            return {"action": MemoryAction.SAVE.value, "category": "fact", "key": k, "value": val, "status": "valid"}

        m = re.match(r"^my\s+([a-zA-Z_]+(?:\s+[a-zA-Z_]+)?)\s+(?:is|are)\s+(.+)$", payload, re.IGNORECASE)
        if m:
            k = m.group(1).strip().replace(" ", "_").lower()
            val = m.group(2).strip()
            return {"action": MemoryAction.SAVE.value, "category": "fact", "key": k, "value": val, "status": "valid"}

        # 4. Direct key-value
        m = re.match(r"^([a-zA-Z_]+)\s*[:=]\s*(.+)$", payload)
        if m:
            k = m.group(1).strip().replace(" ", "_").lower()
            val = m.group(2).strip()
            return {"action": MemoryAction.SAVE.value, "category": "custom", "key": k, "value": val, "status": "valid"}

        return {"action": MemoryAction.SAVE.value, "status": "unparseable", "raw": clean_text}

    def _match_explicit_memory(self, text: str) -> Optional[IntentResult]:
        """Deterministically match and parse explicit memory commands."""
        clean_text = text.strip()

        # 1. Clear check
        clear_action = self._parse_memory_clear(clean_text)
        if clear_action:
            return IntentResult(
                intent=Intent.MEMORY_REQUEST,
                confidence=0.98,
                entity=clear_action.get("scope", "all_memories"),
                target_handler="memory_manager",
                requires_internet=False,
                classification_method="deterministic_memory_clear",
                actions_needed=[clear_action],
            )

        # 2. Recall check
        recall_action = self._parse_memory_recall(clean_text)
        if recall_action:
            entity = recall_action.get("key") or recall_action.get("category") or "all"
            return IntentResult(
                intent=Intent.MEMORY_REQUEST,
                confidence=0.98,
                entity=entity,
                target_handler="memory_manager",
                requires_internet=False,
                classification_method="deterministic_memory_recall",
                actions_needed=[recall_action],
            )

        # 3. Forget check
        forget_action = self._parse_memory_forget(clean_text)
        if forget_action:
            entity = forget_action.get("key") or forget_action.get("target") or "unknown"
            return IntentResult(
                intent=Intent.MEMORY_REQUEST,
                confidence=0.98,
                entity=entity,
                target_handler="memory_manager",
                requires_internet=False,
                classification_method="deterministic_memory_forget",
                actions_needed=[forget_action],
            )

        # 4. Save check
        save_action = self._parse_memory_save(clean_text)
        if save_action:
            entity = save_action.get("key") or "unparseable"
            return IntentResult(
                intent=Intent.MEMORY_REQUEST,
                confidence=0.98 if save_action.get("status") == "valid" else 0.85,
                entity=entity,
                target_handler="memory_manager",
                requires_internet=False,
                classification_method="deterministic_memory_save",
                actions_needed=[save_action],
            )

        return None

    def __init__(self, llm_manager=None):
        self.llm_manager = llm_manager

    def _detect_compound_query(self, text: str) -> Optional[IntentResult]:
        """Detect multi-intent compound queries containing mixed static/live tasks."""
        lower = text.lower()

        # Check for presence of multiple intent markers / conjunctions
        has_conjunction = bool(re.search(r"\b(and|with tell me|also|with the|with)\b", lower))
        if not has_conjunction:
            return None

        actions = []
        sub_intents = []

        # Check for local math / static question
        has_local_math = bool(re.search(r"\b(\d+\s*[\+\-\*\/]\s*\d+|\d+\s*(plus|minus|times|divided by)\s*\d+)\b", lower))
        if has_local_math:
            sub_intents.append(Intent.GENERAL_LOCAL_QUERY)

        # Check for system time request
        has_time = bool(re.search(r"\b(time|what time is it|current time)\b", lower))
        if has_time:
            sub_intents.append(Intent.SYSTEM_COMMAND)
            actions.append({"action": "get_time"})

        # Check for weather
        weather_match = re.search(r"\bweather\b", lower)
        if weather_match:
            sub_intents.append(Intent.LIVE_INFORMATION)
            city_match = re.search(r"\bweather\s+(?:in|of|for)?\s*([a-zA-Z]+)", lower)
            city = city_match.group(1) if city_match and city_match.group(1) not in ("of", "today", "now") else "Bangalore"
            actions.append({"action": "search_web", "query": f"current weather {city}"})

        # Check for political leader / dignitary
        cm_match = re.search(r"\b(chief minister|prime minister|president|governor)(?:\s+of\s+([a-zA-Z]+))?", lower)
        if cm_match:
            sub_intents.append(Intent.LIVE_INFORMATION)
            role = cm_match.group(1)
            location = cm_match.group(2) if cm_match.group(2) else "Karnataka"
            actions.append({"action": "search_web", "query": f"current {role} of {location}"})

        # Check for financial / crypto / currency
        fin_match = re.search(r"\b(bitcoin|crypto|dollar|rupee|exchange rate|stock)\b", lower)
        if fin_match:
            sub_intents.append(Intent.LIVE_INFORMATION)
            kw = fin_match.group(1)
            actions.append({"action": "search_web", "query": f"current {kw} price today"})

        # If more than one intent / action is detected, return compound result!
        if len(sub_intents) > 1 or len(actions) > 1 or (has_local_math and actions):
            return IntentResult(
                intent=Intent.COMPLEX_MULTI_STEP_TASK,
                confidence=0.92,
                entity=text,
                target_handler="task_planner",
                requires_internet=any(i == Intent.LIVE_INFORMATION for i in sub_intents),
                classification_method="deterministic_compound",
                sub_intents=sub_intents,
                actions_needed=actions,
                is_compound=True,
            )

        return None

    _CONTROL_PHRASE_RE_STR = (
        r"(?:please\s+)?"
        r"(?:pause|resume|unpause|continue|stop)"
        r"(?:\s+(?:the\s+)?(?:music|playback|audio|song|track))?"
    )
    _REPEATED_CONTROL_2_OR_3_RE = re.compile(
        rf"^(?P<p1>{_CONTROL_PHRASE_RE_STR})[\s.,!?;]+(?P<p2>{_CONTROL_PHRASE_RE_STR})(?:[\s.,!?;]+(?P<p3>{_CONTROL_PHRASE_RE_STR}))?[\s.,!?;]*$",
        re.IGNORECASE,
    )
    _REPEATED_CONTROL_4_OR_MORE_RE = re.compile(
        rf"^(?:{_CONTROL_PHRASE_RE_STR}[\s.,!?;]+){{3,}}{_CONTROL_PHRASE_RE_STR}[\s.,!?;]*$",
        re.IGNORECASE,
    )

    @classmethod
    def _normalize_repeated_control(cls, text: str) -> Optional[str]:
        """Normalize 2-3 repetitions of the same supported control phrase into a single phrase.

        Disallows 4+ repetitions, mixed commands (e.g. 'stop pause'), and arbitrary trailing text.
        """
        clean = text.strip()
        if cls._REPEATED_CONTROL_4_OR_MORE_RE.match(clean):
            return None
        m = cls._REPEATED_CONTROL_2_OR_3_RE.match(clean)
        if not m:
            return None
        p1 = re.sub(r"\s+", " ", m.group("p1").strip().lower())
        p2 = re.sub(r"\s+", " ", m.group("p2").strip().lower())
        p3 = re.sub(r"\s+", " ", m.group("p3").strip().lower()) if m.group("p3") else None
        if p1 == p2 and (p3 is None or p3 == p1):
            return m.group("p1").strip()
        return None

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

        # 0. Check for compound / multi-intent query first
        compound_res = self._detect_compound_query(clean_text)
        if compound_res:
            return compound_res

        # 1. Vision patterns (camera triggers)
        for pattern in self.VISION_PATTERNS:
            if re.search(pattern, lower_text):
                return self._create_result(Intent.VISION_REQUEST, 0.95, clean_text)

        # 2. Explicit memory commands (deterministic parsing)
        mem_res = self._match_explicit_memory(clean_text)
        if mem_res:
            return mem_res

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

        # Media control repetition normalization (runs before media-pattern matching,
        # without altering precedence of compound, vision, memory, system, search, or live intents)
        repeated_control = self._normalize_repeated_control(clean_text)
        eval_media_text = repeated_control if repeated_control else clean_text
        eval_media_lower = eval_media_text.lower()

        # 6. Media patterns
        for pattern in self.MEDIA_PATTERNS:
            match = re.search(pattern, eval_media_lower)
            if match:
                media_query = re.sub(
                    r"^(?:please\s+)?(?:(?:can|could)\s+you\s+(?:please\s+)?|i\s+want\s+(?:you\s+)?to\s+)?(play|stream|listen to)\s+",
                    "",
                    eval_media_text,
                    flags=re.IGNORECASE,
                ).strip()
                media_query = media_query.rstrip(".?!").strip()
                if not media_query:
                    media_query = eval_media_text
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
