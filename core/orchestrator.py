"""ARIS Orchestrator — Central Coordination Layer.

Coordinates request routing, local LLM execution, tool dispatching,
and speech/display response pipelines.
"""

import datetime
import inspect
import json
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional
from core.state_manager import BotStates, StateManager
from core.llm_manager import LLMManager
from core.intent_router import Intent, IntentRouter, IntentResult, MemoryAction
from core.tool_security import (
    ORCHESTRATOR_TOOLS,
    TOOL_ALIASES,
    UNTRUSTED_SYSTEM_GUARD,
    PromptInjectionError,
    ToolAuthorizationError,
    ToolSecurityError,
    ToolValidationError,
    canonicalize_tool_name,
    detect_prompt_injection,
    extract_json_action,
    has_scope,
    resolve_effective_scopes,
    sanitize_untrusted_text,
    validate_tool_arguments,
    validate_tool_authorization,
    wrap_untrusted_evidence,
)
from agents.internet_agent import InternetAgent
from agents.vision_agent import VisionAgent
from agents.media_agent import MediaAgent
from tools.media_player import MediaState
from memory.memory_interface import DEFAULT_CLIENT_ID, DEFAULT_SESSION_ID, SessionOwnershipError
from memory.memory_manager import MemoryManager
from memory.privacy_guard import PrivacyViolationError


VALID_TOOLS = set(ORCHESTRATOR_TOOLS)

ALIASES = dict(TOOL_ALIASES)


ALLOWED_MEDIA_CONTROL_WORDS = {"pause", "resume", "unpause", "continue", "stop"}
ALLOWED_MEDIA_CONTROL_SUFFIXES = {
    "",
    "music",
    "the music",
    "playback",
    "the playback",
    "audio",
    "the audio",
    "song",
    "the song",
    "track",
    "the track",
}


def _resolve_stop_control_pattern(patterns: Optional[List[str]] = None) -> Optional[re.Pattern]:
    if patterns is None:
        patterns = getattr(IntentRouter, "MEDIA_PATTERNS", [])
    candidates = [
        p for p in patterns
        if isinstance(p, str)
        and p.startswith("^")
        and "pause" in p
        and "resume" in p
        and "unpause" in p
        and "continue" in p
        and "stop" in p
    ]
    if len(candidates) == 1:
        return re.compile(candidates[0])
    return None


_DISABLED_MEDIA_STOP_PATTERN: Optional[re.Pattern] = _resolve_stop_control_pattern()


def _clean_for_speech(text: str) -> str:
    """Sanitize text before sending to Piper TTS to ensure natural speech.

    Strips:
    - Raw JSON and curly braces
    - Markdown code fences (```json, ```)
    - URLs (https://..., http://...)
    - Markdown bolding, bullets, asterisks (*, **, #)
    - Brackets and technical syntax
    """
    if not text:
        return ""
    # If text contains raw JSON tool action, suppress it completely
    if re.search(r"\{\s*[\"']action[\"']\s*:", text):
        return ""
    if text.strip().startswith("{") and text.strip().endswith("}"):
        return ""
    # Strip markdown code blocks
    cleaned = re.sub(r"```[\s\S]*?```", "", text)
    cleaned = re.sub(r"```[a-zA-Z]*", "", cleaned)
    cleaned = re.sub(r"```", "", cleaned)
    # Remove URLs so Piper doesn't pronounce 'https colon slash slash...'
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    # Remove markdown asterisks, hashes, backticks, brackets
    cleaned = re.sub(r"[*#`_~\[\]]", " ", cleaned)
    # Remove bullet markers like - or • at beginning of lines
    cleaned = re.sub(r"(?:^|\n)\s*[-•]\s*", " ", cleaned)
    # Clean up multiple spaces
    cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
    return cleaned


_EVIDENCE_RELEVANCE_STOP_WORDS = {
    "who", "what", "where", "when", "why", "how", "which", "is", "are", "was",
    "were", "be", "been", "being", "the", "a", "an", "of", "in", "on", "at",
    "for", "to", "from", "by", "with", "about", "tell", "me", "show", "search",
    "lookup", "google", "current", "present", "today", "todays", "latest",
    "recent", "new", "news", "does", "did", "do", "can", "could", "would",
    "should", "will", "please", "find", "give", "and", "or", "that", "this",
    "online", "web", "internet",
}

_GENERIC_LOCATION_MODIFIERS = {
    "north", "south", "east", "west", "central", "upper", "lower", "inner", "outer"
}

_RECOGNIZED_ALIASES = {
    "united states": {"us", "usa", "u.s.", "u.s.a.", "america", "american"},
    "united states of america": {"us", "usa", "u.s.", "u.s.a.", "america", "american"},
    "usa": {"united states", "us", "u.s.", "america", "american"},
    "us": {"united states", "usa", "america", "american"},
    "united kingdom": {"uk", "u.k.", "britain", "british", "great britain"},
    "uk": {"united kingdom", "britain", "british", "great britain"},
    "britain": {"united kingdom", "uk", "british"},
    "great britain": {"united kingdom", "uk", "british"},
    "india": {"indian", "bharat"},
    "uae": {"united arab emirates", "emirates", "emirati"},
    "united arab emirates": {"uae", "emirates", "emirati"},
    "milan": {"milano"},
    "milano": {"milan"},
    "bangalore": {"bengaluru"},
    "bengaluru": {"bangalore"},
}

_MORPHOLOGICAL_VARIANTS = {
    "biology": {"biological", "biologist", "biologists"},
    "biological": {"biology", "biologist", "biologists"},
    "economy": {"economic", "economics", "economist", "economists"},
    "economic": {"economy", "economics", "economist", "economists"},
    "astronomy": {"astronomical", "astronomer", "astronomers"},
    "climate": {"climatic"},
    "technology": {"technological"},
}

_OFFICE_CONTEXT_TERMS = {
    "minister", "ministry", "ministerial", "governor", "gubernatorial",
    "president", "presidential", "presidency", "mayor", "mayoral",
    "chancellor", "premier", "capital", "government", "govt",
    "administration", "cabinet", "office", "elected", "election",
    "sworn", "swearing", "leader", "leadership", "head of state",
    "head of government", "politician", "political", "incumbent",
    "tenure", "term", "oath", "parliament", "assembly", "legislature",
    "ruler", "ruling", "monarch", "king", "queen",
}


def _extract_evidence_body(evidence_summary: str) -> str:
    """Extract search results body by stripping echoed query header line if present."""
    if not evidence_summary or not isinstance(evidence_summary, str) or not evidence_summary.strip():
        return ""
    lines = evidence_summary.strip().split("\n")
    if lines and re.match(
        r"^(?:(?:[A-Za-z\s]+)?SEARCH (?:RESULTS|EVIDENCE)|TAVILY SEARCH RESULTS)\s+for\s+['\"].+?['\"]:",
        lines[0].strip(),
        re.IGNORECASE,
    ):
        return "\n".join(lines[1:]).strip()
    return evidence_summary.strip()


def _entity_matches(clean_entity: str, evidence_tokens: set, evidence_lower: str) -> bool:
    """Conservative, explainable entity matching with explicit aliases and morphology."""
    ent_lower = clean_entity.lower()

    # Word boundary match with simple possessive/plural
    if re.search(r"\b" + re.escape(ent_lower) + r"(?:'s|s)?\b", evidence_lower):
        return True

    # Explicit recognized aliases
    for alias in _RECOGNIZED_ALIASES.get(ent_lower, set()):
        if alias in evidence_tokens or re.search(r"\b" + re.escape(alias) + r"\b", evidence_lower):
            return True

    # Explicit morphological variants
    for variant in _MORPHOLOGICAL_VARIANTS.get(ent_lower, set()):
        if variant in evidence_tokens or re.search(r"\b" + re.escape(variant) + r"\b", evidence_lower):
            return True

    # Token-level matching for compound/multi-word entities
    tokens = [
        w for w in re.findall(r"[a-zA-Z0-9]+", ent_lower)
        if w not in _EVIDENCE_RELEVANCE_STOP_WORDS and len(w) >= 3
    ]
    if not tokens:
        return False

    modifiers = [w for w in tokens if w in _GENERIC_LOCATION_MODIFIERS]
    distinctive = [w for w in tokens if w not in _GENERIC_LOCATION_MODIFIERS]

    if distinctive:
        # All distinctive tokens must be matched
        for dt in distinctive:
            dt_matched = (
                dt in evidence_tokens
                or bool(re.search(r"\b" + re.escape(dt) + r"(?:'s|s)?\b", evidence_lower))
                or any(a in evidence_tokens for a in _RECOGNIZED_ALIASES.get(dt, set()))
                or any(v in evidence_tokens for v in _MORPHOLOGICAL_VARIANTS.get(dt, set()))
            )
            if not dt_matched:
                return False
        # If generic modifiers (e.g. "north", "south") exist, they must also match
        if modifiers:
            for m in modifiers:
                if m not in evidence_tokens:
                    return False
        return True

    # Only generic modifiers present (rare fallback)
    return all(m in evidence_tokens for m in modifiers)


def _has_office_support(role: str, evidence_tokens: set, evidence_lower: str) -> bool:
    """Verify that evidence body contains terms supporting the requested political/governance office."""
    role_lower = role.lower()
    if role_lower in evidence_lower:
        return True
    role_words = [
        w for w in re.findall(r"[a-zA-Z0-9]+", role_lower)
        if w not in _EVIDENCE_RELEVANCE_STOP_WORDS
    ]
    for rw in role_words:
        if rw in evidence_tokens or rw in _OFFICE_CONTEXT_TERMS:
            if rw in evidence_tokens:
                return True
    for ct in _OFFICE_CONTEXT_TERMS:
        if ct in evidence_tokens or ct in evidence_lower:
            return True
    return False


def check_search_relevance(
    query: str, evidence_summary: str, original_text: str = ""
) -> tuple[bool, str]:
    """Conservative, deterministic evidence-relevance gate for live-information search results.

    Verifies that search evidence contains support signals for the requested entity or jurisdiction
    and requested role before sending evidence to the LLM for answer synthesis.

    Returns:
        (True, "ok") if evidence contains adequate relevance signals.
        (False, reason_string) if evidence fails relevance / support signals.

    Note:
        This gate checks relevance and support signals only; it does NOT verify factual truth.
    """
    if not evidence_summary or not isinstance(evidence_summary, str) or not evidence_summary.strip():
        return False, "empty_evidence"

    clean_evidence = evidence_summary.strip()
    if clean_evidence.lower().startswith("no usable results"):
        return False, "unusable_evidence"

    evidence_body = _extract_evidence_body(clean_evidence)
    if not evidence_body:
        return False, "empty_evidence_body"

    evidence_lower = evidence_body.lower()
    evidence_tokens = set(re.findall(r"[a-zA-Z0-9]+", evidence_lower))

    input_text = original_text.strip() if original_text and original_text.strip() else query.strip()

    # 1. Jurisdiction / Political Office Check
    role = None
    jurisdiction = None
    m_office = re.search(
        r"\b(chief\s+minister|prime\s+minister|president|governor|mayor|capital|premier|chancellor)\s+(?:of|for|in)\s+([^?.,;!]+)",
        input_text,
        re.IGNORECASE,
    )
    if m_office:
        role = m_office.group(1).strip()
        jurisdiction = m_office.group(2).strip()
    else:
        m_rev = re.search(
            r"\b(?:who\s+is\s+)?([a-zA-Z\s]+?)('s)?\s+(chief\s+minister|prime\s+minister|president|governor|mayor|capital|premier|chancellor)\b",
            input_text,
            re.IGNORECASE,
        )
        if m_rev:
            cand = m_rev.group(1).strip()
            cand = re.sub(r"^(?:who|what|where|tell\s+me|is|the)\s+", "", cand, flags=re.IGNORECASE).strip()
            if cand:
                jurisdiction = cand
                role = m_rev.group(3).strip()

    if not jurisdiction:
        m_weather = re.search(
            r"\b(?:weather|temperature|forecast)\s+(?:in|of|for|at)\s+([^?.,;!]+)",
            input_text,
            re.IGNORECASE,
        )
        if m_weather:
            jurisdiction = m_weather.group(1).strip()

    if not jurisdiction:
        m_topic = re.search(
            r"\b(?:developments?|news|updates?|versions?|research(?:\s+papers?)?)\s+(?:in|on|about|for|regarding|of)\s+([^?.,;!]+)",
            input_text,
            re.IGNORECASE,
        )
        if m_topic:
            jurisdiction = m_topic.group(1).strip()

    if jurisdiction:
        clean_jur = re.sub(r"^(?:the|a|an)\s+", "", jurisdiction, flags=re.IGNORECASE).strip()
        if not _entity_matches(clean_jur, evidence_tokens, evidence_lower):
            return False, f"jurisdiction_mismatch: {clean_jur!r} not supported in evidence"
        if role and not _has_office_support(role, evidence_tokens, evidence_lower):
            return False, f"office_support_missing: no governance or leadership terms for {role!r} in evidence"
        return True, "ok"

    # 2. General Query Salient Tokens Fallback
    salient_tokens = [
        w for w in re.findall(r"[a-zA-Z0-9]+", input_text.lower())
        if w not in _EVIDENCE_RELEVANCE_STOP_WORDS and len(w) >= 3
    ]
    if salient_tokens:
        for t in salient_tokens:
            if _entity_matches(t, evidence_tokens, evidence_lower):
                return True, "ok"
        return False, f"no_salient_terms_supported: none of {salient_tokens[:3]} found in evidence"

    return True, "ok"


class Orchestrator:
    """Central coordination layer for ARIS."""

    def __init__(
        self,
        state_manager: StateManager,
        llm_manager: LLMManager,
        system_prompt: str,
        internet_agent: InternetAgent = None,
        intent_router: IntentRouter = None,
        vision_agent: VisionAgent = None,
        media_agent: Optional[MediaAgent] = None,
        memory_manager: Optional[Any] = None,
        fact_extractor: Optional[Any] = None,
        chat_memory: bool = True,
        tts_enqueue_callback=None,
        stream_text_callback=None,
        camera_callback=None,
        planner: Optional[Any] = None,
        plan_executor: Optional[Any] = None,
        planner_enabled: bool = False,
    ):
        self.state_manager = state_manager
        self.llm_manager = llm_manager
        self.system_prompt = system_prompt
        self.internet_agent = internet_agent or InternetAgent()
        self.intent_router = intent_router or IntentRouter(llm_manager=self.llm_manager)
        self.vision_agent = vision_agent
        self.media_agent = media_agent
        self.tts_enqueue_callback = tts_enqueue_callback
        self.stream_text_callback = stream_text_callback
        self.camera_callback = camera_callback

        # Task Planning & Multi-Agent Dispatch (Phase 10.6 Integration)
        self.planner_enabled = bool(planner_enabled)
        self.planner = planner
        self.plan_executor = plan_executor
        if self.planner_enabled:
            if self.planner is None:
                try:
                    from task.compound_decomposer import CompoundDecomposer
                    self.planner = CompoundDecomposer(router=self.intent_router)
                except Exception as e:
                    print(f"[ORCHESTRATOR] Task planner initialization failed: {e}", flush=True)
                    self.planner = None
            if self.plan_executor is None:
                try:
                    from task.plan_executor import PlanExecutor
                    from task.real_handlers import create_real_handlers
                    handlers = create_real_handlers(
                        internet_agent=self.internet_agent,
                        media_agent=self.media_agent,
                        vision_agent=self.vision_agent,
                    )
                    self.plan_executor = PlanExecutor(handlers=handlers)
                except Exception as e:
                    print(f"[ORCHESTRATOR] Plan executor initialization failed: {e}", flush=True)
                    self.plan_executor = None

        # Memory Manager Initialization (Dependency Injection or Default SQLite)
        if memory_manager is None:
            try:
                from memory.sqlite_memory import SQLiteMemoryStore
                self.memory_manager = MemoryManager(store=SQLiteMemoryStore())
            except Exception as e:
                print(f"[ORCHESTRATOR] MemoryManager SQLite initialization fallback: {e}", flush=True)
                from memory.mock_memory import MockMemoryStore
                self.memory_manager = MemoryManager(store=MockMemoryStore())
        else:
            self.memory_manager = memory_manager

        self._closed = False
        self.chat_memory = bool(chat_memory)
        # Fact Extractor Initialization (Dependency Injection or Default FactExtractor)
        if fact_extractor is not None:
            self.fact_extractor = fact_extractor
        else:
            try:
                from memory.fact_extractor import FactExtractor
                self.fact_extractor = FactExtractor(
                    memory_manager=self.memory_manager,
                    llm_manager=self.llm_manager,
                )
            except Exception as e:
                print(f"[ORCHESTRATOR] FactExtractor initialization fallback: {e}", flush=True)
                self.fact_extractor = None



    @property
    def session_memory(self) -> list:
        """Backward-compatible view of recent conversation turns from MemoryManager."""
        if not self.memory_manager:
            return []
        try:
            turns = self.memory_manager.get_recent_conversation()
            res = []
            for t in turns:
                res.append({"role": "user", "content": t.user_message})
                res.append({"role": "assistant", "content": t.assistant_message})
            return res
        except Exception:
            return []

    @session_memory.setter
    def session_memory(self, value: list) -> None:
        """Allow resetting or clearing session memory for backward compatibility."""
        if not value and self.memory_manager:
            try:
                self.memory_manager.clear_conversation()
            except Exception:
                pass

    def record_turn(
        self,
        user_message: str,
        assistant_message: str,
        metadata: Optional[dict] = None,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> bool:
        """Record a complete user <-> assistant conversation turn in MemoryManager."""
        if not self.chat_memory:
            return False
        if not self.memory_manager:
            return False
        clean_user = user_message.strip() if user_message else ""
        clean_assistant = _clean_for_speech(assistant_message)
        if not clean_user or not clean_assistant:
            return False
        try:
            self.memory_manager.record_conversation_turn(
                user_message=clean_user,
                assistant_message=clean_assistant,
                metadata=metadata,
                session_id=session_id,
                client_id=client_id,
            )
            return True
        except Exception as e:
            if isinstance(e, PrivacyViolationError):
                print(f"[ORCHESTRATOR] Privacy guard blocked sensitive conversation turn: reason={e.reason}", flush=True)
            else:
                print(f"[ORCHESTRATOR] Failed to record conversation turn: {e}", flush=True)
            return False

    def close(self):
        if getattr(self, "_closed", False):
            return
        self._closed = True
        """Release allocated resources, closing fact extractor and memory manager if active."""
        if hasattr(self, "fact_extractor") and self.fact_extractor and hasattr(self.fact_extractor, "close"):
            try:
                self.fact_extractor.close()
            except Exception as e:
                print(f"[ORCHESTRATOR] Error closing fact extractor: {e}", flush=True)

        if self.memory_manager and hasattr(self.memory_manager, "close"):
            try:
                self.memory_manager.close()
            except Exception as e:
                print(f"[ORCHESTRATOR] Error closing memory manager: {e}", flush=True)

    def extract_action(self, text: str) -> dict | None:
        """Extract first valid JSON action object from model response text safely."""
        return extract_json_action(text)

    def execute_action(
        self,
        action_data: dict,
        record_turn_func: Optional[Callable[[str, str], None]] = None,
        original_user_text: Optional[str] = None,
        client_scopes: Optional[Iterable[str]] = None,
        from_llm_action: bool = False,
        confirmed: bool = False,
    ) -> str | None:
        """Authorize, schema-validate, and execute an allowlisted tool action."""
        if not isinstance(action_data, dict):
            return "INVALID_ACTION"

        raw_action = str(action_data.get("action") or "").lower().strip()
        value = action_data.get("value") if action_data.get("value") is not None else action_data.get("query")
        action = ALIASES.get(raw_action, raw_action)
        print(f"[ORCHESTRATOR] Action: {raw_action} -> {action}", flush=True)

        if action not in VALID_TOOLS:
            # Never turn prompt-injected payloads into chat fallbacks
            if original_user_text and detect_prompt_injection(original_user_text):
                return "TOOL_UNAUTHORIZED"
            if value and isinstance(value, str) and len(value.split()) > 1 and not detect_prompt_injection(value):
                return f"CHAT_FALLBACK::{sanitize_untrusted_text(value, max_length=1000)}"
            for k in ("message", "answer", "response", "text", "content"):
                v = action_data.get(k)
                if v and isinstance(v, str) and len(v.split()) > 1 and not detect_prompt_injection(v):
                    return f"CHAT_FALLBACK::{sanitize_untrusted_text(v, max_length=1000)}"
            return "INVALID_ACTION"

        effective_scopes = resolve_effective_scopes("legacy", client_scopes)
        try:
            validate_tool_authorization(
                action,
                effective_scopes,
                original_user_text=original_user_text,
                from_llm_action=from_llm_action,
                confirmed=confirmed or bool(action_data.get("confirmed", False)),
            )
            validated_args = validate_tool_arguments(action, action_data)
        except PromptInjectionError as exc:
            print(f"[ORCHESTRATOR SECURITY] Prompt injection blocked for '{action}': {exc}", flush=True)
            return "TOOL_UNAUTHORIZED"
        except ToolAuthorizationError as exc:
            print(f"[ORCHESTRATOR SECURITY] Authorization denied for '{action}': {exc}", flush=True)
            return "TOOL_CONFIRMATION_REQUIRED" if "confirmation" in str(exc).lower() else "TOOL_UNAUTHORIZED"
        except ToolValidationError as exc:
            print(f"[ORCHESTRATOR SECURITY] Invalid arguments for '{action}': {exc}", flush=True)
            return "INVALID_ACTION"

        if action == "get_time":
            now = datetime.datetime.now().strftime("%I:%M %p")
            return f"The current time is {now}."

        elif action == "search_web":
            query = validated_args["query"]
            self.state_manager.set_state(BotStates.SEARCHING, f"Searching for: {query}...")
            search_res = self.internet_agent.search(query)
            status = search_res.get("status")

            if status == "offline":
                self.state_manager.set_state(BotStates.OFFLINE, "Offline")
                return "SEARCH_OFFLINE"
            elif status == "empty":
                return "SEARCH_EMPTY"
            elif status == "error":
                return "SEARCH_ERROR"
            return search_res.get("summary", "")

        elif action == "capture_image":
            prompt_val = validated_args.get("prompt", "Describe what you see.")
            if self.vision_agent:
                self._handle_vision_request(
                    text=prompt_val,
                    img_path=None,
                    record_turn_func=record_turn_func,
                    original_user_text=original_user_text,
                    client_scopes=effective_scopes,
                )
                return "VISION_AGENT_EXECUTED"
            return "IMAGE_CAPTURE_TRIGGERED"

        return None

    def reset_memory(self, session_id: Optional[str] = None, client_id: Optional[str] = None):
        """Reset conversation session memory for the specified session and owner."""
        if self.memory_manager:
            try:
                self.memory_manager.clear_conversation(session_id=session_id, client_id=client_id)
            except SessionOwnershipError:
                raise
            except Exception as e:
                print(f"[ORCHESTRATOR] Failed to clear conversation memory: {e}", flush=True)


    def _handle_memory_request(
        self,
        text: str,
        intent_result: Any,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
        img_path: Optional[str] = None,
        record_turn_func: Optional[Callable[[str, str], None]] = None,
        client_scopes: Optional[Iterable[str]] = None,
    ) -> None:
        """Handle explicit deterministic memory commands (Save, Recall, Forget, Clear)."""
        action_data = intent_result.actions_needed[0] if intent_result.actions_needed else {}
        action = str(action_data.get("action") or "").strip().lower()
        effective_scopes = resolve_effective_scopes("legacy", client_scopes)

        response_text = ""

        if action in ("memory_clear", "memory_save", "memory_recall", "memory_forget"):
            try:
                validate_tool_authorization(action, effective_scopes, original_user_text=text)
                action_data = validate_tool_arguments(action, action_data)
            except ToolSecurityError as exc:
                print(f"[ORCHESTRATOR SECURITY] Memory operation '{action}' blocked: {exc}", flush=True)
                denied_msg = (
                    "I'm sorry, you do not have permission for that memory operation."
                    if isinstance(exc, (ToolAuthorizationError, PromptInjectionError))
                    else "I couldn't process that memory request safely."
                )
                self._speak_and_record(denied_msg, img_path)
                if record_turn_func:
                    record_turn_func(text, denied_msg)
                return

        # --- 1. MEMORY CLEAR ---
        if action == "memory_clear":
            scope = action_data.get("scope", "all_memories")
            if scope == "conversation":
                self.reset_memory(session_id=session_id, client_id=client_id)
                response_text = "Okay, I have cleared our conversation history."
            else:
                if self.memory_manager:
                    try:
                        self.memory_manager.clear_memories(client_id=client_id)
                        response_text = "I have cleared all your saved long-term memories."
                    except Exception as e:
                        print(f"[ORCHESTRATOR] Error clearing memories: {e}", flush=True)
                        response_text = "Sorry, I encountered an issue while clearing memories."
                else:
                    response_text = "I don't have active memory storage to clear right now."

        # --- 2. MEMORY SAVE ---
        elif action == "memory_save":
            status = action_data.get("status")
            if status == "unparseable":
                response_text = (
                    "I couldn't understand what specific fact or preference to remember. "
                    "Please say something like 'Remember that my name is Aditya' or 'Remember that my favorite color is blue.'"
                )
            elif not self.memory_manager:
                response_text = "I don't have active memory storage to save that right now."
            else:
                category = action_data.get("category", "fact")
                key = action_data.get("key", "note")
                value = action_data.get("value", "")
                try:
                    existing = self.memory_manager.get_memory_by_key(category, key, client_id=client_id)
                    saved_id = self.memory_manager.upsert_memory(category=category, key=key, value=value, client_id=client_id)
                    if not saved_id:
                        raise RuntimeError("Memory store did not return a valid record ID.")
                    display_key = key.replace("favorite_", "favorite ").replace("_", " ")
                    if existing:
                        response_text = f"I've updated your {display_key}: it is now {value}."
                    else:
                        if key == "name":
                            response_text = f"I will remember that your name is {value}."
                        elif key == "city":
                            response_text = f"I will remember that you live in {value}."
                        elif key.startswith("favorite_"):
                            response_text = f"I will remember that your {display_key} is {value}."
                        elif key in ("music_preference", "food_preference", "preference"):
                            response_text = f"I will remember your {display_key}: {value}."
                        else:
                            response_text = f"I will remember that your {display_key} is {value}."
                except PrivacyViolationError as e:
                    print(f"[ORCHESTRATOR] Privacy guard blocked sensitive memory: category={category}, key={key}, reason={e.reason}", flush=True)
                    response_text = "I can't save passwords or other sensitive credentials as memory."
                except Exception as e:
                    print(f"[ORCHESTRATOR] Error saving memory: {e}", flush=True)
                    response_text = "Sorry, I encountered an error saving that to memory."

        # --- 3. MEMORY RECALL ---
        elif action == "memory_recall":
            if not self.memory_manager:
                response_text = "I don't have access to memory storage right now."
            else:
                key = action_data.get("key")
                category = action_data.get("category")
                try:
                    if key:
                        entry = None
                        if category:
                            entry = self.memory_manager.get_memory_by_key(category, key, client_id=client_id)
                        if not entry:
                            for m in self.memory_manager.list_memories(client_id=client_id):
                                if m.key.lower() == key.lower():
                                    entry = m
                                    break
                        if entry:
                            display_key = entry.key.replace("favorite_", "favorite ").replace("_", " ")
                            if entry.key == "name":
                                response_text = f"Your name is {entry.value}."
                            elif entry.key == "city":
                                response_text = f"You live in {entry.value}."
                            elif entry.key.startswith("favorite_"):
                                response_text = f"Your {display_key} is {entry.value}."
                            else:
                                response_text = f"I remember that your {display_key} is {entry.value}."
                        else:
                            response_text = "I don't have any saved memories about that yet."

                    elif category:
                        entries = self.memory_manager.list_memories(category=category, client_id=client_id)
                        if not entries:
                            response_text = f"I don't have any saved memories about your {category}s yet."
                        else:
                            facts = []
                            for m in entries:
                                dk = m.key.replace("favorite_", "favorite ").replace("_", " ")
                                facts.append(f"your {dk} is {m.value}")
                            if len(facts) == 1:
                                facts_str = facts[0]
                            else:
                                facts_str = ", ".join(facts[:-1]) + f", and {facts[-1]}"
                            response_text = f"Here is what I remember about your {category}s: {facts_str}."

                    else:
                        entries = self.memory_manager.list_memories(client_id=client_id)
                        if not entries:
                            response_text = "I don't have any saved memories about you yet."
                        else:
                            facts = []
                            for m in entries:
                                dk = m.key.replace("favorite_", "favorite ").replace("_", " ")
                                if m.key == "name":
                                    facts.append(f"your name is {m.value}")
                                elif m.key == "city":
                                    facts.append(f"you live in {m.value}")
                                else:
                                    facts.append(f"your {dk} is {m.value}")
                            if len(facts) == 1:
                                facts_str = facts[0]
                            else:
                                facts_str = ", ".join(facts[:-1]) + f", and {facts[-1]}"
                            response_text = f"Here is what I remember: {facts_str}."
                except Exception as e:
                    print(f"[ORCHESTRATOR] Error recalling memory: {e}", flush=True)
                    response_text = "Sorry, I encountered an error retrieving my memories."

        # --- 4. MEMORY FORGET ---
        elif action == "memory_forget":
            if not self.memory_manager:
                response_text = "I don't have access to memory storage right now."
            else:
                key = action_data.get("key")
                val = action_data.get("value")
                target = action_data.get("target")
                try:
                    entries = self.memory_manager.list_memories(client_id=client_id)
                    matches = []
                    if key:
                        for m in entries:
                            if m.key.lower() == key.lower():
                                if val:
                                    if val.lower() in m.value.lower():
                                        matches.append(m)
                                else:
                                    matches.append(m)
                    elif target:
                        norm = target.lower()
                        for m in entries:
                            if norm in m.key.lower() or norm in m.value.lower():
                                matches.append(m)

                    if not matches:
                        response_text = "I don't have any saved memory about that."
                    elif len(matches) == 1:
                        target_entry = matches[0]
                        self.memory_manager.forget(target_entry.id, client_id=client_id)
                        dk = target_entry.key.replace("favorite_", "favorite ").replace("_", " ")
                        response_text = f"I have forgotten your {dk}."
                    else:
                        response_text = "I found multiple memories matching that. Could you please specify which one you would like me to forget?"
                except Exception as e:
                    print(f"[ORCHESTRATOR] Error forgetting memory: {e}", flush=True)
                    response_text = "Sorry, I encountered an error updating my memory."

        else:
            response_text = "I couldn't process that memory request. Please try asking again."

        self._speak_and_record(response_text, img_path)
        if record_turn_func:
            record_turn_func(text, response_text)

    def _validate_plan_execution(
        self,
        plan: Any,
        client_scopes: Optional[Iterable[str]] = None,
        original_user_text: Optional[str] = None,
    ) -> tuple[bool, Optional[str]]:
        """Validate TaskPlan structural invariants, caller scopes, step schemas, and agent availability."""
        if not plan:
            return False, "Plan is empty"

        if not self.plan_executor:
            return False, "PlanExecutor is not configured"

        if original_user_text:
            inj = detect_prompt_injection(original_user_text)
            if inj:
                return False, f"Blocked due to prompt injection detection ({inj})"

        # Validate DAG structure and constraints
        try:
            plan.validate()
        except Exception as val_err:
            return False, f"Validation failed: {val_err}"

        effective_scopes = resolve_effective_scopes("legacy", client_scopes)

        # Verify capability handlers, caller scopes, parameter schemas, and agent availability
        registered = getattr(self.plan_executor, "registered_step_types", [])
        for step in plan.steps:
            if step.step_type not in registered:
                return False, f"Step type '{step.step_type}' is not supported"

            try:
                validate_tool_authorization(
                    step.step_type,
                    effective_scopes,
                    original_user_text=original_user_text,
                )
                validate_tool_arguments(step.step_type, step.parameters)
            except ToolSecurityError as sec_err:
                return False, f"Security policy rejected step '{step.step_type}': {sec_err}"

            if step.step_type == "play_media" and self.media_agent is None:
                return False, "Media playback capability is not available"

            if step.step_type == "vision" and self.vision_agent is None:
                return False, "Vision capability is not available"

            if step.step_type == "web_search" and self.internet_agent is None:
                return False, "Internet search capability is not available"

        return True, None

    def _execute_task_plan(
        self,
        plan: Any,
        text: str,
        img_path: Optional[str],
        record_turn_func: Optional[Callable[[str, str], None]],
        client_scopes: Optional[Iterable[str]] = None,
        is_interrupted_func: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """Execute validated TaskPlan via PlanExecutor and handle speech synthesis and turn recording."""
        if self._is_interrupted(is_interrupted_func):
            return True
        effective_scopes = resolve_effective_scopes("legacy", client_scopes)
        valid, rejection_reason = self._validate_plan_execution(
            plan,
            client_scopes=effective_scopes,
            original_user_text=text,
        )
        if not valid:
            print(f"[ORCHESTRATOR] Plan pre-execution validation rejected: {rejection_reason}", flush=True)
            if rejection_reason and ("Security policy" in rejection_reason or "prompt injection" in rejection_reason.lower()):
                error_response = "I'm sorry, you do not have permission to execute that multi-step request."
            else:
                error_response = "Sorry, I cannot complete that task because a required capability is unavailable."
            self._speak_and_record(error_response, img_path)
            if record_turn_func:
                record_turn_func(text, error_response)
            return True

        self.state_manager.set_state(BotStates.THINKING, "Executing task...", cam_path=img_path)
        self.state_manager.sound_manager.start_thinking_sound_loop()

        try:
            exec_kwargs: Dict[str, Any] = {}
            try:
                sig_params = inspect.signature(self.plan_executor.execute).parameters
                if "client_scopes" in sig_params:
                    exec_kwargs["client_scopes"] = effective_scopes
                if is_interrupted_func is not None and "is_interrupted_func" in sig_params:
                    exec_kwargs["is_interrupted_func"] = is_interrupted_func
            except (TypeError, ValueError):
                pass
            exec_result = self.plan_executor.execute(plan, **exec_kwargs)
        except Exception as e:
            print(f"[ORCHESTRATOR] Unexpected execution engine crash: {e}", flush=True)
            from task.task_models import TaskState
            from task.plan_executor import ExecutionResult
            exec_result = ExecutionResult(
                success=False,
                task_id=getattr(plan, "task_id", "unknown"),
                state=TaskState.FAILED,
                error=str(e),
            )
        finally:
            self.state_manager.sound_manager.stop_thinking_sound_loop()

        # Handle Plan Failure (Fail-Fast boundary: never falls back to router)
        if not exec_result.success:
            print(f"[ORCHESTRATOR] TaskPlan execution failed: {exec_result.error}", flush=True)
            error_response = "Sorry, I encountered an issue completing that multi-step task."
            self._speak_and_record(error_response, img_path)
            if record_turn_func:
                record_turn_func(text, error_response)
            return True

        # Handle Plan Success: Synthesize concise user-facing response from final step result
        final_response_text = ""
        last_step = None
        if hasattr(self.plan_executor, "_topological_sort") and getattr(plan, "steps", None):
            try:
                topo_sorted = self.plan_executor._topological_sort(plan.steps)
                if topo_sorted:
                    last_step = topo_sorted[-1]
            except Exception:
                pass

        if not last_step and getattr(plan, "steps", None) and exec_result.context:
            last_step_id = list(exec_result.context.keys())[-1]
            last_step = next((s for s in plan.steps if s.step_id == last_step_id), None)

        last_result = exec_result.result

        if last_step and last_step.step_type == "play_media":
            if isinstance(last_result, dict) and last_result.get("message"):
                final_response_text = str(last_result["message"])
            else:
                final_response_text = "Playback started."

        elif last_step and last_step.step_type == "web_search":
            search_summary = ""
            if isinstance(last_result, dict):
                status = last_result.get("status")
                if status == "offline":
                    final_response_text = "I cannot search the web because I am offline."
                elif status == "empty":
                    final_response_text = "I searched, but I could not find any information about that."
                elif status == "error":
                    final_response_text = "I cannot reach the internet right now."
                else:
                    search_summary = last_result.get("summary") or last_result.get("snippet") or ""

            if not final_response_text:
                if search_summary:
                    fenced_evidence = wrap_untrusted_evidence("SEARCH_EVIDENCE", search_summary)
                    fenced_question = wrap_untrusted_evidence("USER_QUESTION", text, max_length=600)
                    summary_prompt = [
                        {
                            "role": "system",
                            "content": (
                                "You are ARIS, a helpful voice assistant speaking directly to the user. "
                                f"{UNTRUSTED_SYSTEM_GUARD} "
                                "Answer the user's question using ONLY facts explicitly supported by the supplied search evidence. "
                                "Never invent names, titles, dates, numbers, or other factual details. "
                                "Speak in a concise, natural conversational sentence. "
                                "Do NOT output markdown bullet points, asterisks, URLs, or JSON."
                            ),
                        },
                        {"role": "user", "content": f"{fenced_evidence}\n\n{fenced_question}"},
                    ]
                    try:
                        target_model = self.llm_manager.text_model
                        final_response_text = self.llm_manager.chat(
                            summary_prompt, model=target_model, options={"temperature": 0.1}
                        )
                    except Exception as e:
                        print(f"[ORCHESTRATOR] LLM synthesis error on search result: {e}", flush=True)
                        final_response_text = f"Here is what I found: {search_summary[:200]}"
                else:
                    final_response_text = "I completed the search."

        elif last_step and last_step.step_type == "vision":
            if isinstance(last_result, str):
                final_response_text = last_result
            else:
                final_response_text = "I analyzed the image."

        else:
            final_response_text = "Task completed successfully."

        if self._is_interrupted(is_interrupted_func):
            return True

        clean_spoken = _clean_for_speech(final_response_text)
        self._speak_and_record(clean_spoken, img_path)
        if record_turn_func:
            record_turn_func(text, clean_spoken)
        return True

    @staticmethod
    def _is_interrupted(is_interrupted_func: Optional[Callable[[], bool]]) -> bool:
        """Safely check cooperative cancellation callback."""
        if not callable(is_interrupted_func):
            return False
        try:
            return bool(is_interrupted_func())
        except Exception:
            return False

    def handle_request(
        self,
        text: str,
        img_path: str = None,
        is_interrupted_func=None,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
        client_type: Optional[str] = None,
        client_scopes: Optional[Iterable[str]] = None,
    ):
        """Coordinate LLM reasoning, state updates, tool dispatch, and speech synthesis."""
        if self._is_interrupted(is_interrupted_func):
            return
        active_session_id = (
            session_id.strip()
            if isinstance(session_id, str) and session_id.strip()
            else DEFAULT_SESSION_ID
        )
        active_client_id = (
            client_id.strip()
            if isinstance(client_id, str) and client_id.strip()
            else DEFAULT_CLIENT_ID
        )
        active_client_type = (
            client_type.strip()
            if isinstance(client_type, str) and client_type.strip()
            else "legacy"
        )
        effective_scopes = resolve_effective_scopes(active_client_type, client_scopes)
        if not has_scope(effective_scopes, "chat"):
            denied = "I'm sorry, you do not have permission to use chat."
            self._speak_and_record(denied, None)
            return
        if (session_id is not None or client_id is not None) and self.memory_manager:
            try:
                if hasattr(self.memory_manager, "authorize_session"):
                    self.memory_manager.authorize_session(
                        session_id=active_session_id,
                        client_id=active_client_id,
                        client_type=active_client_type,
                        allow_create=True,
                    )
                elif hasattr(self.memory_manager, "register_session"):
                    self.memory_manager.register_session(
                        session_id=active_session_id,
                        client_id=active_client_id,
                        client_type=active_client_type,
                    )
            except SessionOwnershipError:
                raise
            except Exception as e:
                print(f"[ORCHESTRATOR] Session registration warning: {e}", flush=True)
        turn_recorded = False
        intent_result = None

        def _record_completed_turn(user_msg: str, assistant_msg: str):
            nonlocal turn_recorded
            if self._is_interrupted(is_interrupted_func):
                return
            if not turn_recorded:
                success = self.record_turn(
                    user_msg,
                    assistant_msg,
                    session_id=active_session_id,
                    client_id=active_client_id,
                )
                turn_recorded = True
                curr_intent = getattr(intent_result, "intent", None) if intent_result is not None else None
                if (
                    success
                    and hasattr(self, "fact_extractor")
                    and self.fact_extractor
                    and curr_intent not in (
                        Intent.MEMORY_REQUEST,
                        Intent.MEDIA_REQUEST,
                        Intent.VISION_REQUEST,
                        Intent.SYSTEM_COMMAND,
                    )
                ):
                    try:
                        extract_cid = active_client_id if active_client_id != DEFAULT_CLIENT_ID else None
                        self.fact_extractor.process_turn_async(
                            user_msg,
                            assistant_msg,
                            client_id=extract_cid,
                        )
                    except Exception as e:
                        print(f"[ORCHESTRATOR] Fact extraction dispatch error: {e}", flush=True)

        # 0. Task Planning & Multi-Agent Dispatch (Phase 10.6 — when enabled and compound plan formulated)
        if self.planner_enabled and self.planner:
            try:
                candidate_plan = None
                if hasattr(self.planner, "decompose"):
                    candidate_plan = self.planner.decompose(text)
                elif hasattr(self.planner, "plan"):
                    candidate_plan = self.planner.plan(text)

                if candidate_plan is not None:
                    handled = self._execute_task_plan(
                        plan=candidate_plan,
                        text=text,
                        img_path=img_path,
                        record_turn_func=_record_completed_turn,
                        client_scopes=effective_scopes,
                        is_interrupted_func=is_interrupted_func,
                    )
                    if handled:
                        return
            except Exception as plan_err:
                print(f"[ORCHESTRATOR] Task planner invocation failed: {plan_err}", flush=True)
                # Fall through cleanly to standard intent routing

        if self._is_interrupted(is_interrupted_func):
            return

        # 1. Classify User Intent
        intent_result = self.intent_router.classify(text, img_path=img_path)
        print(
            f"[ARIS_DIAG 7] Intent classification: {intent_result.intent.value} "
            f"({intent_result.classification_method}, confidence={intent_result.confidence})",
            flush=True,
        )
        print(f"[ARIS_DIAG 8] Text passed to the LLM: '{text}'", flush=True)

        # 2. Fast-Path Handling for Specialized Intents
        if intent_result.intent == Intent.MEMORY_REQUEST:
            self._handle_memory_request(
                text=text,
                intent_result=intent_result,
                session_id=active_session_id,
                client_id=active_client_id,
                img_path=img_path,
                record_turn_func=_record_completed_turn,
                client_scopes=effective_scopes,
            )
            return

        elif intent_result.intent == Intent.SYSTEM_COMMAND:
            lower = text.lower()
            if "time" in lower:
                time_res = self.execute_action(
                    {"action": "get_time"},
                    client_scopes=effective_scopes,
                    original_user_text=text,
                )
                if time_res == "TOOL_UNAUTHORIZED":
                    time_msg = "I'm sorry, you do not have permission to access system time tools."
                elif not time_res or time_res == "INVALID_ACTION":
                    time_msg = "I am not sure how to do that."
                else:
                    time_msg = time_res
                self._speak_and_record(time_msg, img_path)
                _record_completed_turn(text, time_msg)
                return

        elif intent_result.intent == Intent.VISION_REQUEST:
            self._handle_vision_request(
                text=text,
                img_path=img_path,
                record_turn_func=_record_completed_turn,
                client_scopes=effective_scopes,
            )
            return

        elif intent_result.intent == Intent.COMPLEX_MULTI_STEP_TASK and intent_result.is_compound:
            # Handle multi-intent compound query (e.g. math + weather + CM + time)
            self.state_manager.set_state(BotStates.THINKING, "Gathering information...", cam_path=img_path)
            self.state_manager.sound_manager.start_thinking_sound_loop()

            context_items = []
            for act in intent_result.actions_needed:
                if self._is_interrupted(is_interrupted_func):
                    self.state_manager.sound_manager.stop_thinking_sound_loop()
                    return
                action_name = act.get("action")
                val = act.get("value") or act.get("query")
                res = self.execute_action(
                    act,
                    client_scopes=effective_scopes,
                    original_user_text=text,
                )
                if res and not res.startswith(("SEARCH_", "TOOL_", "INVALID_")):
                    safe_val = sanitize_untrusted_text(str(val or action_name), max_length=200)
                    safe_res = sanitize_untrusted_text(str(res), max_length=2000)
                    context_items.append(f"{safe_val}: {safe_res}")

            if self._is_interrupted(is_interrupted_func):
                self.state_manager.sound_manager.stop_thinking_sound_loop()
                return

            context_str = "\n".join(context_items) if context_items else "No external context available."
            fenced_context = wrap_untrusted_evidence("LIVE_CONTEXT", context_str)
            fenced_question = wrap_untrusted_evidence("USER_QUESTION", text, max_length=600)

            synthesis_prompt = [
                {
                    "role": "system",
                    "content": (
                        "You are ARIS, an intelligent and helpful voice assistant. "
                        f"{UNTRUSTED_SYSTEM_GUARD} "
                        "Answer ALL parts of the user's question completely using your own reasoning, calculations, "
                        "and the provided real-time context. Speak directly to the user in a short, natural conversational paragraph. "
                        "Do NOT use bullet points, asterisks, raw URLs, or JSON."
                    ),
                },
                {"role": "user", "content": f"{fenced_context}\n\n{fenced_question}"},
            ]

            target_model = self.llm_manager.text_model
            final_text = self.llm_manager.chat(synthesis_prompt, model=target_model)
            self.state_manager.sound_manager.stop_thinking_sound_loop()
            if self._is_interrupted(is_interrupted_func):
                return
            self._speak_and_record(final_text, img_path)
            _record_completed_turn(text, final_text)
            return


        elif intent_result.intent in (Intent.WEB_SEARCH, Intent.LIVE_INFORMATION):
            # Fast-path web search without LLM action prompt delay
            query = intent_result.entity or text
            search_result = self.execute_action(
                {"action": "search_web", "value": query},
                client_scopes=effective_scopes,
                original_user_text=text,
            )
            if search_result == "TOOL_UNAUTHORIZED":
                msg = "I'm sorry, you do not have permission to search the web."
                self._speak_and_record(msg, img_path)
                _record_completed_turn(text, msg)
                return
            elif search_result == "INVALID_ACTION":
                msg = "I couldn't process that search query safely."
                self._speak_and_record(msg, img_path)
                _record_completed_turn(text, msg)
                return
            elif search_result == "SEARCH_OFFLINE":
                msg = "I cannot search the web because I am offline."
                self._speak_and_record(msg, img_path)
                _record_completed_turn(text, msg)
                return
            elif search_result == "SEARCH_EMPTY":
                msg = "I searched, but I could not find any information about that."
                self._speak_and_record(msg, img_path)
                _record_completed_turn(text, msg)
                return
            elif search_result == "SEARCH_ERROR":
                msg = "I cannot reach the internet right now."
                self._speak_and_record(msg, img_path)
                _record_completed_turn(text, msg)
                return
            elif search_result:
                is_relevant, reason = check_search_relevance(
                    query=query, evidence_summary=search_result, original_text=text
                )
                if not is_relevant:
                    print(
                        f"[ORCHESTRATOR] Evidence relevance gate rejected search result: {reason}",
                        flush=True,
                    )
                    unverified_msg = (
                        "I searched, but I could not verify that information from the results."
                    )
                    self._speak_and_record(unverified_msg, img_path)
                    _record_completed_turn(text, unverified_msg)
                    return

                fenced_evidence = wrap_untrusted_evidence("SEARCH_EVIDENCE", search_result)
                fenced_question = wrap_untrusted_evidence("USER_QUESTION", text, max_length=600)
                summary_prompt = [
                    {
                        "role": "system",
                        "content": (
                            "You are ARIS, a helpful voice assistant speaking directly to the user. "
                            f"{UNTRUSTED_SYSTEM_GUARD} "
                            "Answer the user's question using ONLY facts explicitly supported by the supplied search evidence. "
                            "Never invent names, titles, dates, numbers, or other factual details. "
                            "If the supplied evidence does not establish the answer, say that you cannot verify the answer. "
                            "If sources are contradictory, treat them as unresolved instead of guessing. "
                            "When only one source supports a factual claim, explicitly qualify the answer with wording such as 'According to one source...'; do not imply that a claim is true merely because it appears in a source. "
                            "If the question is based on a mistaken premise, clarify it or explain that the premise cannot be verified. "
                            "Speak in a concise, natural conversational sentence. "
                            "Do NOT output markdown bullet points, asterisks, URLs, or JSON."
                        ),
                    },
                    {"role": "user", "content": f"{fenced_evidence}\n\n{fenced_question}"},
                ]
                self.state_manager.set_state(BotStates.THINKING, "Reading search results...")
                self.state_manager.sound_manager.start_thinking_sound_loop()

                target_model = self.llm_manager.text_model
                final_text = self.llm_manager.chat(summary_prompt, model=target_model, options={"temperature": 0.1})
                self.state_manager.sound_manager.stop_thinking_sound_loop()
                if self._is_interrupted(is_interrupted_func):
                    return
                self._speak_and_record(final_text, img_path)
                _record_completed_turn(text, final_text)
                return

        elif intent_result.intent == Intent.MEDIA_REQUEST:
            self._handle_media_request(
                text=text,
                entity=intent_result.entity,
                img_path=img_path,
                record_turn_func=_record_completed_turn,
                client_scopes=effective_scopes,
            )
            return

        # 3. Standard Local LLM Reasoning & Streaming Path (General query, Vision with image, or Fallback)

        if img_path and not has_scope(effective_scopes, "vision"):
            denied_msg = "I'm sorry, you do not have permission to use vision analysis."
            self._speak_and_record(denied_msg, None)
            _record_completed_turn(text, denied_msg)
            return

        target_model = self.llm_manager.vision_model if img_path else self.llm_manager.text_model
        self.state_manager.set_state(BotStates.THINKING, "ARIS thinking...", cam_path=img_path)
        self.state_manager.sound_manager.start_thinking_sound_loop()

        messages = []
        if img_path:
            safe_img_prompt = sanitize_untrusted_text(text, max_length=500) or "Describe what you see."
            messages = [{"role": "user", "content": safe_img_prompt, "images": [img_path]}]
        else:
            history_context = ""
            if self.memory_manager:
                try:
                    history_context = self.memory_manager.build_context(
                        include_conversation=self.chat_memory,
                        include_memories=True,
                        session_id=active_session_id,
                        client_id=active_client_id,
                    )
                except Exception as e:
                    print(f"[ORCHESTRATOR] Failed to retrieve conversation context: {e}", flush=True)
                    history_context = ""

            safe_history = (
                wrap_untrusted_evidence("HISTORY_CONTEXT", history_context, max_length=6000)
                if history_context
                else ""
            )

            if intent_result.intent == Intent.GENERAL_LOCAL_QUERY:
                local_prompt = (
                    "You are ARIS, an offline-first multimodal AI assistant. Personality: Helpful, intelligent, concise, responsive. "
                    "Style: Clear and direct. Short sentences. Friendly and proactive. "
                    f"{UNTRUSTED_SYSTEM_GUARD} "
                    "Answer the user's question directly in natural conversational language. Do NOT output JSON or action tools."
                )
                if safe_history:
                    system_content = f"{local_prompt}\n\n{safe_history}"
                else:
                    system_content = local_prompt
                messages = [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": text},
                ]
            else:
                guarded_system = f"{self.system_prompt}\n\n{UNTRUSTED_SYSTEM_GUARD}"
                if safe_history:
                    system_content = f"{guarded_system}\n\n{safe_history}"
                else:
                    system_content = guarded_system
                messages = [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": text},
                ]

        full_response = ""
        sentence_buffer = ""
        is_action_mode = False
        was_interrupted = False

        try:
            stream = self.llm_manager.chat_stream(messages, model=target_model)

            for chunk in stream:
                if is_interrupted_func and is_interrupted_func():
                    was_interrupted = True
                    break
                content = chunk["message"]["content"]
                full_response += content

                # Check if full_response has any action or JSON markers
                if any(m in full_response for m in ['{"action"', "{'action'", '```json', '"action":', "'action':"]):
                    is_action_mode = True
                    self.state_manager.sound_manager.stop_thinking_sound_loop()
                    continue

                if is_action_mode:
                    continue

                self.state_manager.sound_manager.stop_thinking_sound_loop()
                if self.state_manager.current_state != BotStates.SPEAKING:
                    self.state_manager.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                    if self.stream_text_callback:
                        self.stream_text_callback("ARIS: ", newline=False)

                if self.stream_text_callback:
                    self.stream_text_callback(content, newline=False)

                sentence_buffer += content
                if any(punct in content for punct in ".!?\n"):
                    clean = _clean_for_speech(sentence_buffer)
                    if clean and re.search(r"[a-zA-Z0-9]", clean):
                        if self.tts_enqueue_callback:
                            self.tts_enqueue_callback(clean)
                    sentence_buffer = ""

            if was_interrupted or self._is_interrupted(is_interrupted_func):
                self.state_manager.sound_manager.stop_thinking_sound_loop()
                return

            # Handle action tools
            if is_action_mode:
                action_data = self.extract_action(full_response)
                if action_data:
                    tool_result = self.execute_action(
                        action_data,
                        record_turn_func=_record_completed_turn,
                        original_user_text=text,
                        client_scopes=effective_scopes,
                        from_llm_action=True,
                    )

                    if tool_result and tool_result.startswith("CHAT_FALLBACK::"):
                        chat_text = tool_result.split("::", 1)[1]
                        self._speak_and_record(chat_text, img_path)
                        _record_completed_turn(text, chat_text)
                        return

                    if tool_result == "VISION_AGENT_EXECUTED":
                        return

                    if tool_result == "TOOL_UNAUTHORIZED":
                        msg = "I'm sorry, you do not have permission to perform that action."
                        self._speak_and_record(msg, img_path)
                        _record_completed_turn(text, msg)
                        return

                    if tool_result == "TOOL_CONFIRMATION_REQUIRED":
                        msg = "That camera action requires a direct visual request from you."
                        self._speak_and_record(msg, img_path)
                        _record_completed_turn(text, msg)
                        return

                    if tool_result == "IMAGE_CAPTURE_TRIGGERED":
                        if self.camera_callback:
                            new_img = self.camera_callback()
                            if new_img:
                                self.handle_request(
                                    text,
                                    img_path=new_img,
                                    is_interrupted_func=is_interrupted_func,
                                    session_id=active_session_id,
                                    client_id=active_client_id,
                                    client_type=active_client_type,
                                    client_scopes=effective_scopes,
                                )
                                return

                    elif tool_result == "INVALID_ACTION":
                        msg = "I am not sure how to do that."
                        self._speak_and_record(msg, img_path)
                        _record_completed_turn(text, msg)

                    elif tool_result == "SEARCH_OFFLINE":
                        msg = "I cannot search the web because I am offline."
                        self._speak_and_record(msg, img_path)
                        _record_completed_turn(text, msg)

                    elif tool_result == "SEARCH_EMPTY":
                        msg = "I searched, but I couldn't find any news about that."
                        self._speak_and_record(msg, img_path)
                        _record_completed_turn(text, msg)

                    elif tool_result == "SEARCH_ERROR":
                        msg = "I cannot reach the internet right now."
                        self._speak_and_record(msg, img_path)
                        _record_completed_turn(text, msg)

                    elif tool_result:
                        fenced_evidence = wrap_untrusted_evidence("TOOL_RESULT", tool_result)
                        fenced_question = wrap_untrusted_evidence("USER_QUESTION", text, max_length=600)
                        summary_prompt = [
                            {
                                "role": "system",
                                "content": (
                                    "You are ARIS, a helpful voice assistant speaking directly to the user. "
                                    f"{UNTRUSTED_SYSTEM_GUARD} "
                                    "Using the provided tool result, answer the user's question directly in a concise, "
                                    "conversational sentence for speech. "
                                    "Do NOT output markdown bullet points, asterisks, URLs, or JSON."
                                ),
                            },
                            {"role": "user", "content": f"{fenced_evidence}\n\n{fenced_question}"},
                        ]
                        self.state_manager.set_state(BotStates.THINKING, "Reading...")
                        self.state_manager.sound_manager.start_thinking_sound_loop()

                        final_text = self.llm_manager.chat(summary_prompt, model=target_model)
                        self.state_manager.sound_manager.stop_thinking_sound_loop()
                        if self._is_interrupted(is_interrupted_func):
                            return
                        self._speak_and_record(final_text, img_path)
                        _record_completed_turn(text, final_text)
                else:
                    refusal_msg = "I am not sure how to process that safely."
                    self._speak_and_record(refusal_msg, img_path)
                    _record_completed_turn(text, refusal_msg)
            else:
                if self.stream_text_callback:
                    self.stream_text_callback("", newline=True)
                print(f"[ARIS_DIAG 9] Full LLM response ({len(full_response)} chars):\n{full_response}\n", flush=True)
                if not was_interrupted:
                    _record_completed_turn(text, full_response)


        except Exception as e:
            print(f"[ORCHESTRATOR ERROR] {e}", flush=True)
            self.state_manager.sound_manager.stop_thinking_sound_loop()
            self.state_manager.set_state(BotStates.ERROR, "Brain Freeze!")
            self._speak_and_record("I encountered an error trying to process that.", img_path)


    def _handle_vision_request(
        self,
        text: str,
        img_path: Optional[str] = None,
        record_turn_func: Optional[Callable[[str, str], None]] = None,
        original_user_text: Optional[str] = None,
        client_scopes: Optional[Iterable[str]] = None,
    ):
        """Process visual query via VisionAgent with server-side authorization and safe prompts."""
        effective_scopes = resolve_effective_scopes("legacy", client_scopes)
        if not has_scope(effective_scopes, "vision"):
            denied_msg = "I'm sorry, you do not have permission to use vision or camera features."
            self._speak_and_record(denied_msg, None)
            if record_turn_func:
                record_turn_func(original_user_text or text, denied_msg)
            return

        if detect_prompt_injection(original_user_text or text):
            denied_msg = "I'm sorry, I cannot process that camera request due to invalid control instructions."
            self._speak_and_record(denied_msg, None)
            if record_turn_func:
                record_turn_func(original_user_text or text, denied_msg)
            return

        self.state_manager.set_state(BotStates.THINKING, "ARIS looking...", cam_path=img_path)
        self.state_manager.sound_manager.start_thinking_sound_loop()

        if not self.vision_agent:
            # Fallback if no vision agent is injected: check legacy camera_callback or report
            if not img_path and self.camera_callback:
                new_img = self.camera_callback()
                if new_img:
                    self._handle_vision_request(
                        text=text,
                        img_path=new_img,
                        record_turn_func=record_turn_func,
                        original_user_text=original_user_text or text,
                        client_scopes=effective_scopes,
                    )
                    return
            unconfigured_msg = "My vision system is not currently configured."
            self._speak_and_record(unconfigured_msg, None)
            if record_turn_func:
                record_turn_func(original_user_text or text, unconfigured_msg)
            return

        # Execute vision reasoning
        clean_vision_prompt = sanitize_untrusted_text(text, max_length=300) or "Describe what you see."
        if img_path:
            result_text = self.vision_agent.analyze_image(image_path=img_path, prompt=clean_vision_prompt)
            final_img = img_path
        else:
            result_text = self.vision_agent.capture_and_analyze(prompt=clean_vision_prompt)
            final_img = getattr(self.vision_agent, "last_captured_path", None) or getattr(
                getattr(self.vision_agent, "camera", None), "last_captured_path", None
            )


        self.state_manager.sound_manager.stop_thinking_sound_loop()

        # Format error messages for natural speech without raw JSON or tech jargon
        if result_text.startswith("Vision Error:") or result_text.startswith("OCR Error:"):
            lower_err = result_text.lower()
            if "insufficient memory" in lower_err or "low memory" in lower_err:
                spoken_response = "I cannot analyze the image because available system memory is too low."
            elif "camera is unavailable" in lower_err or "failed to capture" in lower_err:
                spoken_response = "I tried to access the camera, but could not capture an image."
            elif "vision model is unavailable" in lower_err or "backend is unavailable" in lower_err:
                spoken_response = "I cannot analyze the image because my vision model is unavailable."
            elif "not found" in lower_err:
                spoken_response = "I could not find the image file to analyze."
            else:
                spoken_response = "I encountered an error trying to process what I see."
        else:
            spoken_response = result_text

        self._speak_and_record(spoken_response, img_path=final_img)
        if record_turn_func:
            record_turn_func(original_user_text or text, spoken_response)

    def _handle_media_request(
        self,
        text: str,
        entity: Optional[str] = None,
        img_path: Optional[str] = None,
        record_turn_func: Optional[Callable[[str, str], None]] = None,
        client_scopes: Optional[Iterable[str]] = None,
    ):
        """Process media playback request or control command via MediaAgent."""
        effective_scopes = resolve_effective_scopes("legacy", client_scopes)
        if not has_scope(effective_scopes, "tools:media"):
            denied_msg = "I'm sorry, you do not have permission to control media playback."
            self._speak_and_record(denied_msg, None)
            if record_turn_func:
                record_turn_func(text, denied_msg)
            return

        if detect_prompt_injection(text):
            denied_msg = "I'm sorry, I cannot process that media command safely."
            self._speak_and_record(denied_msg, None)
            if record_turn_func:
                record_turn_func(text, denied_msg)
            return

        if not self.media_agent:
            norm = text.lower().strip()
            norm_clean = norm.rstrip(".!?,;:")
            if re.match(r"^play\b", norm_clean):
                msg = "Media playback isn't available."
            else:
                raw = norm_clean[7:].strip() if norm_clean.startswith("please ") else norm_clean
                parts = raw.split(None, 1)
                cmd = parts[0] if parts else ""
                suf = parts[1].strip() if len(parts) > 1 else ""

                is_valid_control = (
                    cmd in ALLOWED_MEDIA_CONTROL_WORDS
                    and suf in ALLOWED_MEDIA_CONTROL_SUFFIXES
                    and _DISABLED_MEDIA_STOP_PATTERN is not None
                    and bool(_DISABLED_MEDIA_STOP_PATTERN.fullmatch(norm) or _DISABLED_MEDIA_STOP_PATTERN.fullmatch(norm_clean))
                )
                msg = "Nothing is playing right now." if is_valid_control else "Media playback isn't available."
            self._speak_and_record(msg, img_path)
            if record_turn_func:
                record_turn_func(text, msg)
            return

        lower = text.lower().strip().rstrip(".!?,;:")

        # 1. Pause command
        if re.search(r"^(please\s+)?(pause|pause\s+(the\s+)?(music|playback|audio|song|track))\b", lower):
            try:
                if self.media_agent.is_playing():
                    ok = self.media_agent.pause()
                    msg = "Music paused." if ok else "I could not pause the music."
                else:
                    msg = "There is no music playing right now."
            except Exception:
                msg = "I could not pause the music."
            self._speak_and_record(msg, img_path)
            if record_turn_func:
                record_turn_func(text, msg)
            return

        # 2. Resume command
        if re.search(r"^(please\s+)?(resume|unpause|continue|resume\s+(the\s+)?(music|playback|audio|song|track))\b", lower):
            try:
                if self.media_agent.get_state() == MediaState.PAUSED:
                    ok = self.media_agent.resume()
                    msg = "Resuming playback." if ok else "I could not resume playback."
                else:
                    msg = "There is no paused music to resume."
            except Exception:
                msg = "I could not resume playback."
            self._speak_and_record(msg, img_path)
            if record_turn_func:
                record_turn_func(text, msg)
            return

        # 3. Stop command
        if re.search(r"^(please\s+)?(stop|stop\s+(the\s+)?(music|playback|audio|song|track))\b", lower):
            try:
                self.media_agent.stop()
            except Exception:
                pass
            stop_msg = "Music stopped."
            self._speak_and_record(stop_msg, img_path)
            if record_turn_func:
                record_turn_func(text, stop_msg)
            return


        # 4. Play query
        raw_query = entity if entity else text
        query_to_play = re.sub(r"^(play|stream|listen to)(\s+(the\s+|a\s+)?(song|track|music))?(\s+by)?\s+", "", raw_query, flags=re.IGNORECASE).strip()
        query_to_play = re.sub(r"^(the\s+|a\s+)?(song|track|music)\s+", "", query_to_play, flags=re.IGNORECASE).strip()
        query_to_play = re.sub(r"^by\s+", "", query_to_play, flags=re.IGNORECASE).strip()
        query_to_play = re.sub(r"\s+(on|from)\s+youtube$", "", query_to_play, flags=re.IGNORECASE).strip()
        query_to_play = query_to_play.rstrip(".!?,;:").strip()
        if not query_to_play or query_to_play.lower() in ("a song", "music", "something", "track", "youtube"):
            query_to_play = text

        self.state_manager.set_state(BotStates.THINKING, "Searching media...")
        self.state_manager.sound_manager.start_thinking_sound_loop()

        try:
            resp = self.media_agent.play_query(query_to_play)
            spoken_text = resp.message if hasattr(resp, "message") else str(resp)
        except Exception:
            spoken_text = "Media playback encountered an error."

        self.state_manager.sound_manager.stop_thinking_sound_loop()
        self._speak_and_record(spoken_text, img_path)
        if record_turn_func:
            record_turn_func(text, spoken_text)

    def _speak_and_record(self, text: str, img_path: str = None):
        """Helper to send a message to TTS and screen display."""
        self.state_manager.sound_manager.stop_thinking_sound_loop()
        clean_text = _clean_for_speech(text)
        if not clean_text:
            print(f"[ORCHESTRATOR] Blocked internal JSON or empty text from Piper TTS: '{text}'", flush=True)
            return

        self.state_manager.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
        if self.stream_text_callback:
            self.stream_text_callback("ARIS: ", newline=False)
            self.stream_text_callback(clean_text, newline=True)
        if self.tts_enqueue_callback:
            self.tts_enqueue_callback(clean_text)

