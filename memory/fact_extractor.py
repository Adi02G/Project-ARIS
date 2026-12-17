"""ARIS Phase 9.7 — Long-Term Fact Extraction & Retrieval.

Provides conservative, automatic background extraction of declarative user facts
and preferences from normal conversation without requiring explicit 'Remember that...' commands.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from memory.memory_interface import DEFAULT_CLIENT_ID, MemoryEntry
from memory.memory_manager import MemoryManager

logger = logging.getLogger("ARIS.FactExtractor")

# Controlled categories and vocabulary
SUPPORTED_CATEGORIES: Set[str] = {"profile", "preference", "fact"}

CONTROLLED_PROFILE_KEYS: Set[str] = {
    "name",
    "city",
    "country",
    "occupation",
    "college",
    "degree",
}

CONTROLLED_PREFERENCE_KEYS: Set[str] = {
    "favorite_color",
    "favorite_food",
    "favorite_music",
    "favorite_genre",
    "preferred_language",
}

CONTROLLED_FACT_KEYS: Set[str] = {
    "birthday",
    "pet",
    "car",
}

ALL_SUPPORTED_KEYS: Set[str] = (
    CONTROLLED_PROFILE_KEYS | CONTROLLED_PREFERENCE_KEYS | CONTROLLED_FACT_KEYS
)

DEFAULT_CONFIDENCE_THRESHOLD: float = 0.85
MIN_VALUE_LENGTH: int = 2
MAX_VALUE_LENGTH: int = 80

# Rejection patterns for uncertainty, speculation, third-party attribution, and ephemeral states
SPECULATION_PATTERN = re.compile(
    r"\b(maybe|might|could|perhaps|probably|possibly|wonder\s+if|thinking\s+about|considering|not\s+sure\s+if|wondering)\b",
    re.IGNORECASE,
)

TEMPORAL_EPHEMERAL_PATTERN = re.compile(
    r"\b(tomorrow|tonight|yesterday|going\s+to|about\s+to|watching|eating|studying|hungry|tired|sleepy|thirsty|bored|busy|exam|right\s+now|just\s+now|for\s+now)\b",
    re.IGNORECASE,
)

THIRD_PARTY_PATTERN = re.compile(
    r"\b(my\s+friend|my\s+brother|my\s+sister|my\s+dad|my\s+mom|my\s+mother|my\s+father|my\s+boss|my\s+coworker|my\s+colleague|my\s+wife|my\s+husband|he\s+likes|she\s+likes|they\s+like|he\s+is|she\s+is)\b",
    re.IGNORECASE,
)

SENSITIVE_SECRET_PATTERN = re.compile(
    r"\b(password|secret|token|api[_\s-]?key|credential|pin|cvv|private[_\s-]?key)\b",
    re.IGNORECASE,
)


@dataclass
class FactCandidate:
    """Represents a potential declarative memory extracted from dialogue."""

    category: str
    key: str
    value: str
    confidence: float
    source_text: str
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category,
            "key": self.key,
            "value": self.value,
            "confidence": round(self.confidence, 2),
            "source_text": self.source_text,
            "reason": self.reason,
        }


class FactExtractor:
    """Extracts, validates, and persists declarative user facts asynchronously."""

    def __init__(
        self,
        memory_manager: Optional[MemoryManager] = None,
        llm_manager: Optional[Any] = None,
        confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
        max_workers: int = 1,
        privacy_guard: Optional[Any] = None,
    ):
        self.memory_manager = memory_manager
        self.llm_manager = llm_manager
        self.confidence_threshold = confidence_threshold
        from memory.privacy_guard import MemoryPrivacyGuard
        self.privacy_guard = privacy_guard or MemoryPrivacyGuard()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="aris_fact_extractor",
        )
        self._state_lock = threading.Lock()
        self._processed_turns: Set[str] = set()

    # =========================================================================
    # DETERMINISTIC EXTRACTION
    # =========================================================================

    def _extract_single_sentence(self, sentence: str, source_text: str) -> List[FactCandidate]:
        """Extract fact candidates from a single candidate sentence or clause."""
        if not sentence or not sentence.strip():
            return []

        clean_text = sentence.strip()
        lower = clean_text.lower()

        # 1. Negative Guards: Questions, Speculation, Ephemeral states, Third-party, Secrets
        if clean_text.endswith("?") or re.match(r"^(?:what|where|who|when|why|how|do\s+you|can\s+you|is\s+it|are\s+you)\b", lower):
            return []
        if SPECULATION_PATTERN.search(lower):
            return []
        if TEMPORAL_EPHEMERAL_PATTERN.search(lower):
            return []
        if THIRD_PARTY_PATTERN.search(lower):
            return []
        if SENSITIVE_SECRET_PATTERN.search(lower):
            return []

        # 2. Require first-person perspective (must refer to the user)
        if not re.search(r"\b(i|i'm|i\s+am|my|myself)\b", lower):
            return []

        candidates: List[FactCandidate] = []

        # Strip optional conversational filler prefixes ("By the way,", "Actually,", "You know,", "Also,")
        trimmed = re.sub(r"^(?:by\s+the\s+way|actually|you\s+know|also|well|to\s+be\s+honest)[,\s]+", "", clean_text, flags=re.IGNORECASE).strip()
        # Strip trailing conversational particles ("now", "too", "as well")
        trimmed_no_trailing = re.sub(r"\s+(?:now|too|as\s+well)[.!?]*$", "", trimmed, flags=re.IGNORECASE).strip()

        # --- A. PROFILE EXTRACTION ---

        # Name: "My name is X", "I am called X"
        m = re.match(r"^my\s+name\s+is\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)[.!?]*$", trimmed, re.IGNORECASE)
        if not m:
            m = re.match(r"^(?:i\s+am|i'm)\s+called\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="profile",
                    key="name",
                    value=val,
                    confidence=0.96,
                    source_text=source_text,
                    reason="Explicit user name declaration",
                )
            )

        # City: "I live in X", "My hometown is X", "I am based in X"
        m = re.match(r"^(?:i\s+live\s+in|my\s+hometown\s+is|i\s+am\s+based\s+in|i'm\s+based\s+in)\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            # If country name, route to country; otherwise city
            known_countries = {"india", "germany", "france", "canada", "japan", "australia", "usa", "united states", "uk"}
            key = "country" if val.lower() in known_countries else "city"
            candidates.append(
                FactCandidate(
                    category="profile",
                    key=key,
                    value=val,
                    confidence=0.95,
                    source_text=source_text,
                    reason=f"User location declaration ({key})",
                )
            )

        # Country: "I am from X"
        m = re.match(r"^(?:i\s+am|i'm)\s+from\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            known_countries = {"india", "germany", "france", "canada", "japan", "australia", "usa", "united states", "uk"}
            key = "country" if val.lower() in known_countries else "city"
            candidates.append(
                FactCandidate(
                    category="profile",
                    key=key,
                    value=val,
                    confidence=0.94,
                    source_text=source_text,
                    reason=f"User origin declaration ({key})",
                )
            )

        # Occupation: "I work as a X", "My job is X", "I am a X"
        m = re.match(r"^(?:i\s+work\s+as|my\s+job\s+is)\s+(?:a|an)?\s*([A-Za-z\s]+)[.!?]*$", trimmed, re.IGNORECASE)
        if not m:
            m = re.match(r"^(?:i\s+am|i'm)\s+(?:a|an)\s+(software\s+engineer|data\s+scientist|doctor|teacher|designer|student|developer|researcher|engineer)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="profile",
                    key="occupation",
                    value=val,
                    confidence=0.92,
                    source_text=source_text,
                    reason="User occupation declaration",
                )
            )

        # College: "I study at X", "My college is X"
        m = re.match(r"^(?:i\s+study\s+at|my\s+college\s+is|my\s+university\s+is)\s+([A-Za-z\s]+)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="profile",
                    key="college",
                    value=val,
                    confidence=0.92,
                    source_text=source_text,
                    reason="User college declaration",
                )
            )

        # Degree: "My major is X", "I am pursuing a degree in X"
        m = re.match(r"^(?:my\s+major\s+is|i\s+major\s+in|my\s+degree\s+is\s+in)\s+([A-Za-z\s]+)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="profile",
                    key="degree",
                    value=val,
                    confidence=0.90,
                    source_text=source_text,
                    reason="User degree/major declaration",
                )
            )

        # --- B. PREFERENCE EXTRACTION ---

        # Favorite Color: "My favorite color is X" (supports trailing "now")
        m = re.match(r"^my\s+favou?rite\s+color\s+is\s+([A-Za-z]+)[.!?]*$", trimmed_no_trailing, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="preference",
                    key="favorite_color",
                    value=val,
                    confidence=0.95,
                    source_text=source_text,
                    reason="User favorite color declaration",
                )
            )

        # Favorite Food: "My favorite food is X", "My favorite dish is X"
        m = re.match(r"^my\s+favou?rite\s+(?:food|dish|cuisine)\s+is\s+([A-Za-z\s]+)[.!?]*$", trimmed_no_trailing, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="preference",
                    key="favorite_food",
                    value=val,
                    confidence=0.94,
                    source_text=source_text,
                    reason="User favorite food declaration",
                )
            )

        # Favorite Music / Genre:
        # "My favorite genre is rock", "My favorite music is rock"
        m = re.match(r"^my\s+favou?rite\s+(music\s+genre|genre|music)\s+is\s+([A-Za-z\s]+)[.!?]*$", trimmed_no_trailing, re.IGNORECASE)
        if m:
            item_type = m.group(1).strip().lower()
            val = m.group(2).strip()
            target_key = "favorite_genre" if "genre" in item_type else "favorite_music"
            candidates.append(
                FactCandidate(
                    category="preference",
                    key=target_key,
                    value=val,
                    confidence=0.95,
                    source_text=source_text,
                    reason=f"User favorite {target_key} declaration",
                )
            )

        # "I really like rock music", "I love rock music", "I like rock music"
        m = re.match(r"^(?:i|I)\s+(?:really\s+like|love|like|prefer)\s+([A-Za-z\s]+)\s+music[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="preference",
                    key="favorite_genre",
                    value=val,
                    confidence=0.91,
                    source_text=source_text,
                    reason="User music preference declaration",
                )
            )

        # Preferred language: "My native language is X", "My preferred language is X"
        m = re.match(r"^my\s+(?:preferred|native)\s+language\s+is\s+([A-Za-z]+)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="preference",
                    key="preferred_language",
                    value=val,
                    confidence=0.93,
                    source_text=source_text,
                    reason="User preferred language declaration",
                )
            )

        # --- C. FACT EXTRACTION ---

        # Pet: "My pet is a dog", "My pet is a cat"
        m = re.match(r"^my\s+pet\s+is\s+(?:a|an)?\s*([A-Za-z\s]+)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="fact",
                    key="pet",
                    value=val,
                    confidence=0.90,
                    source_text=source_text,
                    reason="User pet declaration",
                )
            )

        # Car: "My car is a Honda", "I drive a Tesla"
        m = re.match(r"^(?:my\s+car\s+is\s+(?:a|an)?|i\s+drive\s+(?:a|an)?)\s*([A-Za-z0-9\s]+)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="fact",
                    key="car",
                    value=val,
                    confidence=0.88,
                    source_text=source_text,
                    reason="User car declaration",
                )
            )

        # Birthday: "My birthday is on August 15", "My birthday is July 4"
        m = re.match(r"^my\s+birthday\s+is\s+(?:on\s+)?([A-Za-z0-9\s]+)[.!?]*$", trimmed, re.IGNORECASE)
        if m:
            val = m.group(1).strip()
            candidates.append(
                FactCandidate(
                    category="fact",
                    key="birthday",
                    value=val,
                    confidence=0.93,
                    source_text=source_text,
                    reason="User birthday declaration",
                )
            )

        return candidates

    def extract_candidates_deterministic(self, text: str) -> List[FactCandidate]:
        """Extract fact candidates using deterministic linguistic patterns.
        
        Evaluates declarative user statements with first-person attribution,
        resilient to punctuation variations and repeated sentences/clauses.
        """
        if not text or not text.strip():
            return []

        clean_text = text.strip()

        # 1. Fast path: evaluate whole text as a single declarative statement
        direct_candidates = self._extract_single_sentence(clean_text, source_text=clean_text)
        if direct_candidates:
            return direct_candidates

        # 2. Resilience to repeated phrases/words (e.g., STT duplication like
        # "My favorite color is blue my favorite color is blue" or
        # "My favorite color is blue. My favorite color is blue.")
        candidates: List[FactCandidate] = []

        # Try collapsing exact consecutive phrase repetition if present
        # Matches repeated phrases of 4 to 60 characters separated by whitespace/punctuation
        collapsed = re.sub(r"\b(.{4,60}?)(?:[\s,.;!?]+)\1\b", r"\1", clean_text, flags=re.IGNORECASE).strip()
        if collapsed != clean_text:
            collapsed_candidates = self._extract_single_sentence(collapsed, source_text=clean_text)
            if collapsed_candidates:
                candidates.extend(collapsed_candidates)

        # 3. Resilience to multiple sentences / clauses separated by sentence-ending
        # punctuation (. ! ? ; \n) or comma-separated first-person clauses
        if not candidates:
            segments = [
                s.strip()
                for s in re.split(r"[.!?;\n]+|,\s*(?=(?:my|i|i'm)\b)", clean_text, flags=re.IGNORECASE)
                if s.strip()
            ]
            for segment in segments:
                candidates.extend(self._extract_single_sentence(segment, source_text=clean_text))

        if not candidates:
            return []

        # Deduplicate candidates by (category, key, value.lower()), keeping highest confidence
        deduped: Dict[Tuple[str, str, str], FactCandidate] = {}
        for c in candidates:
            dedup_key = (c.category, c.key, c.value.lower())
            if dedup_key not in deduped or c.confidence > deduped[dedup_key].confidence:
                deduped[dedup_key] = c

        return list(deduped.values())

    # =========================================================================
    # OPTIONAL LOCAL LLM EXTRACTION
    # =========================================================================

    def extract_candidates_llm(self, text: str) -> List[FactCandidate]:
        """Extract fact candidates using local LLM with strict JSON parsing."""
        if not self.llm_manager or not hasattr(self.llm_manager, "chat"):
            return []

        prompt = [
            {
                "role": "system",
                "content": (
                    "You are the ARIS Fact Extractor. Extract declarative user profile and preference facts strictly about the USER from their message.\n"
                    "Supported categories: profile, preference, fact.\n"
                    "Supported keys:\n"
                    "- profile: name, city, country, occupation, college, degree\n"
                    "- preference: favorite_color, favorite_food, favorite_music, favorite_genre, preferred_language\n"
                    "- fact: birthday, pet, car\n\n"
                    "Rules:\n"
                    "1. Only extract facts referring directly to the user (first person).\n"
                    "2. Ignore speculation, temporary plans, third parties, questions, and sensitive data.\n"
                    "3. Assign confidence between 0.0 and 1.0.\n"
                    "4. Output ONLY valid JSON: {\"candidates\": [{\"category\": \"...\", \"key\": \"...\", \"value\": \"...\", \"confidence\": 0.95}]}\n"
                    "If no valid facts are declared, output: {\"candidates\": []}"
                ),
            },
            {"role": "user", "content": text},
        ]

        try:
            target_model = getattr(self.llm_manager, "text_model", "gemma3:1b")
            raw_response = self.llm_manager.chat(prompt, model=target_model)
            match = re.search(r"\{.*\}", raw_response, re.DOTALL)
            if not match:
                return []

            data = json.loads(match.group(0))
            raw_candidates = data.get("candidates", [])
            if not isinstance(raw_candidates, list):
                return []

            parsed: List[FactCandidate] = []
            for item in raw_candidates:
                if not isinstance(item, dict):
                    continue
                cat = str(item.get("category", "")).strip().lower()
                k = str(item.get("key", "")).strip().lower()
                v = str(item.get("value", "")).strip()
                conf = float(item.get("confidence", 0.0))
                parsed.append(
                    FactCandidate(
                        category=cat,
                        key=k,
                        value=v,
                        confidence=conf,
                        source_text=text,
                        reason="LLM extracted fact",
                    )
                )
            return parsed
        except Exception as e:
            logger.warning(f"LLM fact extraction failed safely: {e}")
            return []

    # =========================================================================
    # CANDIDATE VALIDATION
    # =========================================================================

    def validate_candidate(self, candidate: FactCandidate) -> bool:
        """Enforce strict validation rules on an extraction candidate."""
        if not isinstance(candidate, FactCandidate):
            return False

        # 1. Category check
        if candidate.category not in SUPPORTED_CATEGORIES:
            return False

        # 2. Controlled vocabulary key check
        if candidate.key not in ALL_SUPPORTED_KEYS:
            return False

        # 3. Value non-empty and length bounds
        val = candidate.value.strip()
        if len(val) < MIN_VALUE_LENGTH or len(val) > MAX_VALUE_LENGTH:
            return False

        # 4. Confidence threshold check
        if candidate.confidence < self.confidence_threshold:
            return False

        # 5. Sensitive data check via centralized MemoryPrivacyGuard (defense-in-depth)
        is_safe, _ = self.privacy_guard.validate(candidate.category, candidate.key, candidate.value)
        if not is_safe:
            return False

        if SENSITIVE_SECRET_PATTERN.search(val) or SENSITIVE_SECRET_PATTERN.search(candidate.key):
            return False

        return True

    # =========================================================================
    # EXTRACTION PIPELINE & EXECUTION
    # =========================================================================

    def extract_and_validate(self, text: str, use_llm: bool = False) -> List[FactCandidate]:
        """Extract and validate candidates from user input."""
        # Step 1: Deterministic rule extraction (0 latency, high precision)
        candidates = self.extract_candidates_deterministic(text)

        # Step 2: Fallback to local LLM extraction if enabled and no deterministic candidate found
        if not candidates and use_llm and self.llm_manager:
            candidates = self.extract_candidates_llm(text)

        # Step 3: Strict validation filtering
        valid_candidates = [c for c in candidates if self.validate_candidate(c)]
        return valid_candidates

    def process_turn(
        self,
        user_message: str,
        assistant_message: str,
        client_id: Optional[str] = None,
    ) -> List[FactCandidate]:
        """Synchronously extract, validate, and persist user facts scoped to client_id."""
        clean_user = user_message.strip() if user_message else ""
        if not clean_user:
            return []

        resolved_client_id: Optional[str] = None
        if client_id is not None:
            resolved_client_id = client_id.strip() if isinstance(client_id, str) else ""
            if not resolved_client_id:
                raise ValueError("client_id cannot be empty.")
            if resolved_client_id == DEFAULT_CLIENT_ID:
                raise ValueError("Cannot use reserved 'legacy' namespace for client-scoped fact extraction.")

        # Scope deduplication by owner so identical utterances from Client A and Client B extract independently
        owner_bucket = resolved_client_id or DEFAULT_CLIENT_ID
        turn_key = f"{owner_bucket}:{clean_user[:64]}_{len(clean_user)}"
        with self._state_lock:
            if turn_key in self._processed_turns:
                return []

        # Only extract from USER message (Source Direction requirement!)
        try:
            candidates = self.extract_and_validate(clean_user)
        except Exception as e:
            logger.error(f"Error during fact extraction from user turn: {e}")
            return []

        saved_candidates: List[FactCandidate] = []
        if self.memory_manager:
            for cand in candidates:
                try:
                    self.memory_manager.upsert_memory(
                        category=cand.category,
                        key=cand.key,
                        value=cand.value,
                        confidence=cand.confidence,
                        metadata={
                            "source": "auto_extracted",
                            "source_text": cand.source_text,
                            "extracted_at": time.time(),
                        },
                        client_id=resolved_client_id,
                    )
                    saved_candidates.append(cand)
                except Exception as e:
                    logger.warning(f"Could not upsert extracted memory {cand.key}: {e}")

        with self._state_lock:
            self._processed_turns.add(turn_key)
        return saved_candidates

    def process_turn_async(
        self,
        user_message: str,
        assistant_message: str,
        client_id: Optional[str] = None,
    ):
        """Asynchronously submit conversation turn for background fact extraction.

        Guarantees that user-facing voice/LLM response loop is never blocked
        and propagates owner client_id so extracted memories stay client-isolated.
        """
        try:
            return self._executor.submit(self.process_turn, user_message, assistant_message, client_id)
        except Exception as e:
            logger.warning(f"Could not submit async fact extraction: {e}")
            return None

    def close(self, wait: bool = True):
        """Cleanly shut down background thread pool executor."""
        try:
            self._executor.shutdown(wait=wait, cancel_futures=True)
        except Exception as e:
            logger.error(f"Error closing FactExtractor: {e}")
