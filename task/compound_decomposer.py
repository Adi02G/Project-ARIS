"""ARIS Phase 10.3 — Deterministic Compound Request Decomposer.

Provides a conservative, deterministic decomposition layer converting clearly recognized
two-action sequential compound requests into validated Phase 10.2 TaskPlan instances.

Core Principles:
1. False Negatives Preferred: If a request is ambiguous or does not match a supported
   compound pattern with high confidence, return None. Do not guess.
2. Explicit Sequencing: Must contain an explicit sequencing cue ('then', 'and then',
   'after that', 'once that's done'). The presence of 'and' alone is never sequencing.
3. Two-Sided Actions: Both sides of the sequencing cue must independently resolve to
   supported capability actions aligned with IntentRouter.
4. Exactly Two Steps: Phase 10.3 strictly supports 2-step plans. Requests with >2 steps
   or <2 steps return None.
5. Frozen File & Safety Protection: Memory operations (Phase 9) and Media controls
   (pause/resume/stop, Phase 8) are strictly rejected to None.
6. Validation Gate: Every generated TaskPlan must pass TaskPlan.validate() before return.
7. Planner Enable Gate: Gated by planner.enabled (default: OFF).
"""

import hashlib
import json
import logging
import os
import re
from typing import Dict, List, Optional, Set, Tuple

from core.intent_router import Intent, IntentRouter
from task.planner_interface import PlannerInterface
from task.task_models import PlanValidationError, TaskPlan, TaskStep

logger = logging.getLogger("ARIS.CompoundDecomposer")

# Module-level enable gate flag (default: OFF)
_PLANNER_ENABLED: bool = False

# Explicit sequencing cues in order of descending specificity
SEQUENCING_CUES: Tuple[str, ...] = (
    "once that's done",
    "after that",
    "and then",
    "then",
)

# Supported two-step compound patterns
# Key: (step_1_type, step_2_type) -> human-readable pattern name
SUPPORTED_COMPOUND_PATTERNS: Dict[Tuple[str, str], str] = {
    ("web_search", "play_media"): "Search -> Play",
    ("vision", "web_search"): "Vision -> Search",
}

# Fixed sets of required referential cues for dependent Step 2 actions
_VISION_REFERENTIAL_CUES: Set[str] = {
    "it",
    "this",
    "that",
    "them",
    "the object",
    "the scene",
    "more about it",
    "more about this",
    "more about that",
}

_PLAY_REFERENTIAL_CUES: Set[str] = {
    "it",
    "this",
    "that",
    "the result",
    "the results",
    "the song",
    "the track",
    "the music",
    "music",
    "a song",
    "",
}

# Regex to detect memory operations that must NEVER be turned into planner workflows
_MEMORY_GUARD_RE = re.compile(
    r"\b(?:"
    r"remember\s+that|"
    r"remember|"
    r"don'?t\s+forget|"
    r"do\s+not\s+forget|"
    r"save\s+(?:this\s+)?to\s+memory|"
    r"store\s+(?:this\s+)?in\s+memory|"
    r"forget|"
    r"clear\s+(?:all\s+)?(?:saved\s+)?memories|"
    r"clear\s+my\s+memories|"
    r"wipe\s+memor(?:y|ies)|"
    r"reset\s+memory|"
    r"what\s+do\s+you\s+remember|"
    r"tell\s+me\s+what\s+you\s+remember|"
    r"what\s+are\s+my\s+(?:preferences?|profile)|"
    r"who\s+am\s+i|"
    r"what\s+is\s+my\s+name|"
    r"what'?s\s+my\s+name"
    r")\b",
    re.IGNORECASE,
)

# Regex to detect media playback controls that must NEVER be decomposed as new media actions
_MEDIA_CONTROL_GUARD_RE = re.compile(
    r"\b(?:pause|resume|unpause|stop)(?:\s+(?:the\s+)?(?:music|playback|audio|song|track))?\b",
    re.IGNORECASE,
)

# Regex to extract query from web search clause
_SEARCH_CLEAN_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"search\s+(?:the\s+web\s+|online\s+|brave\s+|duckduckgo\s+)?for\s+|"
    r"search\s+(?:the\s+web|online|brave|duckduckgo)\s+|"
    r"look\s+up\s+(?:on\s+the\s+web\s+)?for\s+|"
    r"google\s+|"
    r"brave\s+search\s+|"
    r"search\s+"
    r")",
    re.IGNORECASE,
)

# Regex to extract track/query from play clause
_PLAY_CLEAN_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"play\s+(?:a\s+)?(?:song|track|music|lofi|youtube|podcast)\s+(?:about|of|by|for)?\s*|"
    r"play\s+(?:the\s+)?(?:result|song|track|music)?|"
    r"play\s+"
    r")",
    re.IGNORECASE,
)

# Regex to extract prompt from vision clause
_VISION_CLEAN_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"look\s+at\s+(?:this|that|me)|"
    r"take\s+a\s+picture|"
    r"describe\s+(?:what\s+you\s+(?:can\s+)?see|this\s+image|the\s+image)|"
    r"what\s+(?:do|can)\s+you\s+see|"
    r"what\s+is\s+(?:this|that|in\s+front\s+of\s+(?:you|me))|"
    r"look\s+and\s+tell|"
    r"read\s+(?:the\s+|this\s+)?text"
    r")",
    re.IGNORECASE,
)

# Shared IntentRouter instance for zero-latency deterministic classification
_CACHED_ROUTER: Optional[IntentRouter] = None


def _get_router() -> IntentRouter:
    """Return a cached, standalone IntentRouter instance."""
    global _CACHED_ROUTER
    if _CACHED_ROUTER is None:
        _CACHED_ROUTER = IntentRouter()
    return _CACHED_ROUTER


def is_planner_enabled() -> bool:
    """Return True if task planning is enabled globally or via config.json."""
    if _PLANNER_ENABLED:
        return True

    # Check config.json if accessible
    config_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                if cfg.get("planner_enabled") is True or cfg.get("planner", {}).get("enabled") is True:
                    return True
        except Exception:
            pass

    return False


def set_planner_enabled(enabled: bool) -> None:
    """Programmatically toggle the planner enabled gate flag."""
    global _PLANNER_ENABLED
    _PLANNER_ENABLED = bool(enabled)


class CompoundDecomposer(PlannerInterface):
    """Deterministic decomposer converting supported compound queries into TaskPlans.

    Adheres strictly to the ARIS Phase 10.3 specification:
    - Conservative two-sided action requirement.
    - Explicit sequencing cue verification.
    - Zero modification of frozen subsystems.
    """

    def __init__(self, router: Optional[IntentRouter] = None):
        """Initialize decomposer with optional IntentRouter instance."""
        self._router = router if router is not None else _get_router()

    def plan(self, user_request: str) -> TaskPlan:
        """PlannerInterface implementation: construct TaskPlan or raise ValueError.

        Args:
            user_request: Raw user utterance string.

        Returns:
            TaskPlan: Validated 2-step TaskPlan.

        Raises:
            ValueError: If user_request cannot be decomposed into a supported compound plan.
        """
        plan = self.decompose(user_request)
        if plan is None:
            raise ValueError(
                f"CompoundDecomposer cannot decompose request into a supported 2-step plan: '{user_request}'"
            )
        return plan

    def decompose(self, text: str, check_enabled: bool = False) -> Optional[TaskPlan]:
        """Decompose a raw user request string into a validated 2-step TaskPlan or return None.

        Args:
            text: Raw input query from user or STT transcript.
            check_enabled: If True, checks is_planner_enabled() and returns None if OFF.

        Returns:
            TaskPlan: Validated 2-step plan if recognized with certainty, or None.
        """
        # 0. Planner Enable Gate Check
        if check_enabled and not is_planner_enabled():
            logger.debug("Task planner is disabled (planner.enabled = OFF). Returning None.")
            return None

        # 1. Basic Type and Null Guards
        if not text or not isinstance(text, str):
            return None

        raw_text = text.strip()
        if not raw_text:
            return None

        # Conservative normalization: lowercase, strip punctuation and extra whitespace
        normalized = raw_text.lower().rstrip(".?!")
        normalized = " ".join(normalized.split())

        # 2. Safety Guards: Memory Operations Protection (Phase 9)
        # Any appearance of explicit/implicit memory commands -> reject immediately
        if _MEMORY_GUARD_RE.search(normalized):
            logger.debug(f"Memory directive detected in '{raw_text}'. Rejecting from compound decomposition.")
            return None

        # 3. Safety Guards: Media Controls Protection (Phase 8)
        # Pause, resume, and stop controls must never be decomposed into plans
        if _MEDIA_CONTROL_GUARD_RE.search(normalized):
            logger.debug(f"Media playback control detected in '{raw_text}'. Rejecting from compound decomposition.")
            return None

        # 4. Sequencing Cue Extraction
        cue_match = self._find_single_sequencing_cue(normalized)
        if cue_match is None:
            # Either no sequencing cue, or multiple cues (>2 steps)
            return None

        clause_1_raw, cue_used, clause_2_raw = cue_match

        # Normalize clauses
        clause_1 = clause_1_raw.strip().rstrip(",;:- ")
        clause_2 = clause_2_raw.strip().rstrip(",;:- ")

        # Both clauses must be substantial (>1 word)
        if not clause_1 or not clause_2:
            return None
        if len(clause_1.split()) < 2 or len(clause_2.split()) < 2:
            return None

        # 5. Two-Sided Action Classification & Extraction
        step1 = self._parse_clause_action(clause_1, step_id=1, is_first_step=True)
        if step1 is None:
            return None

        step2 = self._parse_clause_action(
            clause_2,
            step_id=2,
            is_first_step=False,
            preceding_step_type=step1.step_type,
        )
        if step2 is None:
            return None

        # 6. Supported Compound Pattern Verification
        pattern_key = (step1.step_type, step2.step_type)
        if pattern_key not in SUPPORTED_COMPOUND_PATTERNS:
            logger.debug(f"Unsupported pattern combination: {pattern_key} for '{raw_text}'. Returning None.")
            return None

        # 7. Router Consistency Check
        # Verify that each clause independently agrees with IntentRouter classification
        if not self._verify_router_consistency(clause_1, step1.step_type):
            logger.debug(f"Router consistency failed for Step 1 clause: '{clause_1}' (expected {step1.step_type})")
            return None

        if not self._verify_router_consistency(clause_2, step2.step_type):
            logger.debug(f"Router consistency failed for Step 2 clause: '{clause_2}' (expected {step2.step_type})")
            return None

        # 8. Dependency Wiring: Step 2 depends on Step 1
        step2.dependencies = [1]

        # 9. Deterministic Plan ID Generation
        # Stable SHA-256 hash derived exclusively from normalized text
        norm_key = " ".join(raw_text.lower().split())
        task_hash = hashlib.sha256(norm_key.encode("utf-8")).hexdigest()[:8]
        plan_id = f"plan_{task_hash}"

        # 10. Construct TaskPlan (created_at=0.0 for deterministic stability)
        plan = TaskPlan(
            task_id=plan_id,
            original_request=raw_text,
            steps=[step1, step2],
            created_at=0.0,
        )

        # 11. Pre-Return Structural Validation Gate
        try:
            plan.validate()
        except PlanValidationError as val_err:
            logger.warning(f"Constructed plan failed TaskPlan.validate(): {val_err}. Returning None.")
            return None

        return plan

    def _find_single_sequencing_cue(self, text: str) -> Optional[Tuple[str, str, str]]:
        """Find exactly one sequencing cue in text and split into two clauses.

        Returns (clause_1, cue, clause_2) if exactly one cue is present.
        Returns None if no cue or more than one cue is found (multi-step protection).
        """
        # Find all cue matches across the string with word boundaries
        matches: List[Tuple[int, int, str]] = []  # (start, end, cue)

        for cue in SEQUENCING_CUES:
            pattern = r"\b" + re.escape(cue) + r"\b"
            for m in re.finditer(pattern, text):
                matches.append((m.start(), m.end(), cue))

        if not matches:
            return None

        # Filter overlapping matches (e.g. "and then" contains "then")
        # Keep only non-overlapping, prioritizing longest match
        matches.sort(key=lambda x: (x[0], -(x[1] - x[0])))
        distinct_matches: List[Tuple[int, int, str]] = []

        for m in matches:
            # Check if this match overlaps with any already selected
            overlap = False
            for existing in distinct_matches:
                if not (m[1] <= existing[0] or m[0] >= existing[1]):
                    overlap = True
                    break
            if not overlap:
                distinct_matches.append(m)

        # EXACTLY TWO STEPS: If more than one distinct sequencing cue, reject (>2 actions)
        if len(distinct_matches) != 1:
            return None

        start, end, matched_cue = distinct_matches[0]
        c1 = text[:start].strip()
        c2 = text[end:].strip()

        return (c1, matched_cue, c2)

    def _parse_clause_action(
        self,
        clause: str,
        step_id: int,
        is_first_step: bool,
        preceding_step_type: Optional[str] = None,
    ) -> Optional[TaskStep]:
        """Classify a clause and construct a TaskStep, or return None if unsupported.

        Enforces strict pattern dependency:
        - Step 1 can be 'vision' or 'web_search'.
        - Step 2 can ONLY be 'web_search' (following vision) or 'play_media' (following web_search).
        - Step 2 MUST contain an explicit referential cue pointing back to Step 1's result.
          Independent queries that do not depend on Step 1 strictly return None.
        """
        lower = clause.lower().strip()

        # A. Vision Capability (Only permitted as Step 1)
        if any(re.search(pat, lower) for pat in IntentRouter.VISION_PATTERNS) or _VISION_CLEAN_RE.search(lower):
            if not is_first_step:
                # Vision cannot consume prior step results in a 2-step plan
                return None
            prompt = clause.strip()
            return TaskStep(
                step_id=step_id,
                step_type="vision",
                parameters={"prompt": prompt},
            )

        # B. Web Search Capability
        is_search = any(re.search(pat, lower) for pat in IntentRouter.SEARCH_PATTERNS) or _SEARCH_CLEAN_RE.search(lower)
        if is_search:
            raw_query = _SEARCH_CLEAN_RE.sub("", clause).strip()
            clean_query = raw_query.strip().rstrip(".?!")

            if is_first_step:
                if not clean_query:
                    clean_query = clause.strip()
                return TaskStep(
                    step_id=step_id,
                    step_type="web_search",
                    parameters={"query": clean_query},
                )
            else:
                # Dependent Step 2: Only permitted following vision, and MUST require a referential cue
                if preceding_step_type != "vision":
                    return None
                if clean_query.lower() not in _VISION_REFERENTIAL_CUES:
                    # Independent search query (e.g. "search for pizza") does not depend on vision result
                    return None
                return TaskStep(
                    step_id=step_id,
                    step_type="web_search",
                    parameters={"query": "identified object", "selection": "first"},
                )

        # C. Media Play Capability (Only permitted as dependent Step 2 following web_search)
        is_media = any(re.search(pat, lower) for pat in IntentRouter.MEDIA_PATTERNS) or _PLAY_CLEAN_RE.search(lower)
        if is_media and not _MEDIA_CONTROL_GUARD_RE.search(lower):
            raw_query = _PLAY_CLEAN_RE.sub("", clause).strip()
            clean_query = raw_query.strip().rstrip(".?!")

            if is_first_step:
                # Single playback is handled by standard router, not Step 1 of a plan
                return None
            else:
                # Dependent Step 2: Only permitted following web_search, and MUST require a referential cue
                if preceding_step_type != "web_search":
                    return None
                if clean_query.lower() not in _PLAY_REFERENTIAL_CUES:
                    # Independent track query (e.g. "play bohemian rhapsody") does not depend on search result
                    return None
                return TaskStep(
                    step_id=step_id,
                    step_type="play_media",
                    parameters={"query": "search result", "selection": "first"},
                )

        # If clause does not match any supported atomic capability, return None
        return None

    def _verify_router_consistency(self, clause: str, step_type: str) -> bool:
        """Verify that IntentRouter classifies the clause consistently with step_type."""
        res = self._router.classify(clause)

        if step_type == "web_search":
            return res.intent == Intent.WEB_SEARCH
        elif step_type == "play_media":
            return res.intent == Intent.MEDIA_REQUEST
        elif step_type == "vision":
            return res.intent == Intent.VISION_REQUEST

        return False


def decompose_compound_request(text: str, check_enabled: bool = False) -> Optional[TaskPlan]:
    """Public functional API: decompose a compound request into a TaskPlan or None.

    Args:
        text: Raw user utterance string.
        check_enabled: If True, returns None if planner.enabled is OFF.

    Returns:
        TaskPlan | None: Validated 2-step TaskPlan if recognized, else None.
    """
    decomposer = CompoundDecomposer()
    return decomposer.decompose(text, check_enabled=check_enabled)
