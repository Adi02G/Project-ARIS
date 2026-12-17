"""ARIS Phase 10.6 — Production Real-Handler Adapters.

Bridges the PlanExecutor handler callable contract:
    handler(parameters: Dict[str, Any], context: Dict[int, Any]) -> Any
to live ARIS agents (InternetAgent, MediaAgent, VisionAgent).

Key Responsibilities:
1. Web Search Adapter:
   - Dispatches to InternetAgent.search().
   - Resolves Vision-to-Search dependency placeholders ('identified object')
     into concise, meaningful search terms deterministically.
   - Rejects empty, generic, or unusable queries without issuing web requests.
2. Media Adapter:
   - Dispatches to MediaAgent.play_query().
   - Resolves Search-to-Play dependency placeholders ('search result', 'it', 'this')
     into real track titles or queries from preceding search results.
   - Never passes the literal placeholder to MediaAgent.
3. Vision Adapter:
   - Dispatches to VisionAgent.capture_and_analyze().
   - Fails fast on camera or model errors so downstream steps do not run.
4. Adapter Safety:
   - Strict dependency injection.
   - Explicit errors when required agents are unavailable.
   - Zero execution of arbitrary unallowlisted tools.
"""

from copy import deepcopy
import logging
import re
from typing import Any, Callable, Dict, Optional, Set

from core.tool_security import validate_tool_arguments

logger = logging.getLogger("ARIS.RealHandlers")

# Generic stop words and place-holders that cannot serve as a valid search subject
GENERIC_VISION_STOPWORDS: Set[str] = {
    "something",
    "an object",
    "object",
    "objects",
    "item",
    "items",
    "the object",
    "nothing",
    "anything",
    "scene",
    "image",
    "picture",
    "photo",
    "view",
    "view of the scene",
    "view of the room",
    "thing",
    "things",
    "identified object",
    "in this image",
    "in the image",
    "in a photo",
    "in the photo",
    "in this picture",
    "in the picture",
    "this image",
    "the image",
    "this photo",
    "the photo",
    "this picture",
    "the picture",
    "the scene",
}


def extract_subject_from_vision_description(text: str) -> Optional[str]:
    """Deterministically extract a concise, meaningful search subject from a vision description.

    Args:
        text: Natural language vision description from VisionAgent.

    Returns:
        Cleaned, concise search subject string, or None if no meaningful subject could be extracted.
    """
    if not text or not isinstance(text, str):
        return None

    clean = text.strip()
    if not clean:
        return None

    # Abort if the vision result represents an error message
    if clean.lower().startswith("vision error"):
        return None

    # 1. Strip common narrative lead-in prefixes in a loop
    prefix_patterns = [
        r"^(?:in|from|within|looking at|based on)\s+(?:this|the|a|an)\s+(?:image|picture|photo|scene)[:,\-–—]?\s*",
        r"^(?:looking at (?:this|the scene|the camera view)[:,\-–—]?\s*)",
        r"^(?:i (?:can )?(?:see|notice|observe)|there (?:is|are|appears to be|seems to be)|this (?:appears to be|seems to be|is|looks like)|it (?:appears to be|seems to be|is|looks like)|this (?:image|picture|photo) (?:shows|contains|depicts))\s+",
        r"^(?:an|a|the|some)\s+",
    ]
    extracted = clean
    changed = True
    while changed:
        changed = False
        for pat in prefix_patterns:
            m = re.match(pat, extracted, re.IGNORECASE)
            if m:
                extracted = extracted[m.end():].strip()
                changed = True
                break

    # 2. Split on punctuation, clause boundaries, or setting/location prepositions
    boundary_pattern = (
        r"(?:[\.,;\n]|(?:\s+(?:sitting on|placed on|lying on|standing on|in front of|next to|near|beside|under|against|on|in|at)\b))"
    )
    split_parts = re.split(boundary_pattern, extracted, maxsplit=1, flags=re.IGNORECASE)
    subject = split_parts[0].strip()

    # Clean up trailing punctuation, articles, or dashes
    subject = re.sub(r"^(?:an|a|the|some)\s+", "", subject, flags=re.IGNORECASE).strip()
    subject = subject.strip(" .,;:-")

    # 3. Validation: subject must be non-empty, >= 3 characters, and not in generic stopwords
    if (
        not subject
        or len(subject) < 3
        or subject.lower() in GENERIC_VISION_STOPWORDS
        or subject.lower().startswith(("view of", "in the ", "in this ", "in a ", "in an "))
    ):
        return None

    # Bound maximum query length to 100 characters
    if len(subject) > 100:
        subject = subject[:100].strip()

    return subject


class RealHandlerAdapter:
    """Adapts ARIS agents into PlanExecutor-compatible handler functions."""

    def __init__(
        self,
        internet_agent: Optional[Any] = None,
        media_agent: Optional[Any] = None,
        vision_agent: Optional[Any] = None,
    ):
        self.internet_agent = internet_agent
        self.media_agent = media_agent
        self.vision_agent = vision_agent

    def handle_web_search(self, parameters: Dict[str, Any], context: Dict[int, Any]) -> Dict[str, Any]:
        """Execute web search, resolving Vision-to-Search dependency if present.

        Args:
            parameters: Step parameters, e.g. {"query": str}.
            context: Prior completed step results.

        Returns:
            Dict containing search results from InternetAgent.

        Raises:
            RuntimeError: If InternetAgent is unavailable.
            ValueError: If query is invalid or cannot be resolved from vision context.
        """
        if not self.internet_agent:
            raise RuntimeError("InternetAgent is unavailable")

        validated = validate_tool_arguments("web_search", parameters)
        raw_query = validated.get("query", "")
        clean_query = raw_query.strip()

        # Resolve referential dependency from preceding vision step
        is_exact_placeholder = clean_query.lower() in ("identified object", "the object", "it", "this", "that")
        has_embedded_placeholder = bool(re.search(r"\bidentified\s+object\b", clean_query, re.IGNORECASE))

        if is_exact_placeholder or has_embedded_placeholder:
            resolved_subject = None
            for dep_id in sorted(context.keys(), reverse=True):
                dep = context[dep_id]
                if dep.get("step_type") == "vision" and dep.get("result"):
                    resolved_subject = extract_subject_from_vision_description(dep["result"])
                    break

            if not resolved_subject:
                raise ValueError(
                    f"Could not extract a meaningful search topic from preceding vision result for placeholder '{clean_query}'"
                )

            if is_exact_placeholder:
                clean_query = resolved_subject
            else:
                clean_query = re.sub(r"\bidentified\s+object\b", resolved_subject, clean_query, flags=re.IGNORECASE).strip()

        # Safety check: ensure placeholder terms are never sent literally to search
        if re.search(r"\bidentified\s+object\b", clean_query, re.IGNORECASE):
            raise ValueError(f"Refusing to execute web search with unresolved placeholder: '{clean_query}'")

        if not clean_query:
            raise ValueError("Web search query cannot be empty")

        logger.info(f"[REAL_HANDLER] Executing web search for: '{clean_query}'")
        validate_tool_arguments("web_search", {"query": clean_query})
        return self.internet_agent.search(clean_query)

    def handle_play_media(self, parameters: Dict[str, Any], context: Dict[int, Any]) -> Dict[str, Any]:
        """Execute media playback, resolving Search-to-Play dependency if present.

        Args:
            parameters: Step parameters, e.g. {"query": str, "selection": str}.
            context: Prior completed step results.

        Returns:
            Dict containing playback result message and status.

        Raises:
            RuntimeError: If MediaAgent is unavailable.
            ValueError: If query is invalid or cannot be resolved from search context.
        """
        if not self.media_agent:
            raise RuntimeError("MediaAgent is unavailable")

        unknown_keys = set(parameters.keys()) - {"query", "selection", "confirmed"} if isinstance(parameters, dict) else {"*"}
        if unknown_keys:
            raise ValueError(f"Unexpected media parameters: {', '.join(sorted(unknown_keys))}")

        raw_query = parameters.get("query", "")
        if not isinstance(raw_query, str):
            raise ValueError(f"Media query must be a string, got {type(raw_query).__name__}")
        if raw_query.strip():
            validate_tool_arguments("play_media", parameters)

        clean_query = raw_query.strip()

        # Resolve referential placeholder from preceding web search step
        referential_placeholders = {
            "search result", "the result", "the results", "result",
            "it", "this", "that", "the song", "the track", "the music", "music", "a song", ""
        }
        is_exact_media_placeholder = clean_query.lower() in referential_placeholders
        has_embedded_media_placeholder = bool(re.search(r"\bsearch\s+result\b", clean_query, re.IGNORECASE))

        if is_exact_media_placeholder or has_embedded_media_placeholder:
            resolved_track_query = None
            for dep_id in sorted(context.keys(), reverse=True):
                dep = context[dep_id]
                if dep.get("step_type") == "web_search" and dep.get("result"):
                    search_res = dep["result"]
                    if isinstance(search_res, dict):
                        # 1. Prefer individual result title from results array if present
                        results_list = search_res.get("results")
                        if isinstance(results_list, list) and results_list:
                            first_item = results_list[0]
                            if isinstance(first_item, dict) and first_item.get("title"):
                                resolved_track_query = str(first_item["title"]).strip()

                        # 2. Fall back to top-level title
                        if not resolved_track_query and search_res.get("title"):
                            resolved_track_query = str(search_res["title"]).strip()

                        # 3. Fall back to original search query
                        if not resolved_track_query and search_res.get("query"):
                            resolved_track_query = str(search_res["query"]).strip()

                    elif isinstance(search_res, str) and search_res.strip():
                        resolved_track_query = search_res.strip()

                    break

            if not resolved_track_query:
                raise ValueError(
                    f"Could not resolve media track query from preceding search result for placeholder '{clean_query}'"
                )

            if is_exact_media_placeholder:
                clean_query = resolved_track_query
            else:
                clean_query = re.sub(r"\bsearch\s+result\b", resolved_track_query, clean_query, flags=re.IGNORECASE).strip()

        # Safety check: ensure placeholder was not left unresolved
        if re.search(r"\b(?:search\s+result|identified\s+object)\b", clean_query, re.IGNORECASE):
            raise ValueError(f"Refusing to execute media playback with unresolved literal placeholder '{clean_query}'")

        if not clean_query:
            raise ValueError("Media query cannot be empty")

        logger.info(f"[REAL_HANDLER] Executing media playback for: '{clean_query}'")
        validate_tool_arguments("play_media", {"query": clean_query})
        resp = self.media_agent.play_query(clean_query)
        if not resp.success:
            raise RuntimeError(resp.message or f"Media playback failed for '{clean_query}'")

        return {
            "success": True,
            "message": resp.message,
            "track": resp.track,
            "query": clean_query,
        }

    def handle_vision(self, parameters: Dict[str, Any], context: Dict[int, Any]) -> str:
        """Execute vision capture and analysis.

        Args:
            parameters: Step parameters, e.g. {"prompt": str}.
            context: Prior completed step results.

        Returns:
            String description of captured visual scene.

        Raises:
            RuntimeError: If VisionAgent is unavailable or capture/analysis returns an error.
            ValueError: If prompt is invalid.
        """
        if not self.vision_agent:
            raise RuntimeError("VisionAgent is unavailable")

        validated = validate_tool_arguments("vision", parameters)
        clean_prompt = validated["prompt"]
        logger.info(f"[REAL_HANDLER] Executing vision capture with prompt: '{clean_prompt}'")
        result = self.vision_agent.capture_and_analyze(clean_prompt)

        # Fail fast if vision analysis produced an explicit error
        if isinstance(result, str) and result.lower().startswith("vision error"):
            raise RuntimeError(f"Vision capture failed: {result}")

        return result


def create_real_handlers(
    internet_agent: Optional[Any] = None,
    media_agent: Optional[Any] = None,
    vision_agent: Optional[Any] = None,
) -> Dict[str, Callable[[Dict[str, Any], Dict[int, Any]], Any]]:
    """Create allowlisted dictionary of capability handlers bound to live ARIS agents.

    Args:
        internet_agent: InternetAgent instance for web searches.
        media_agent: MediaAgent instance for media playback.
        vision_agent: VisionAgent instance for camera capture and vision analysis.

    Returns:
        Dict mapping step_type strings to callable handler functions.
    """
    adapter = RealHandlerAdapter(
        internet_agent=internet_agent,
        media_agent=media_agent,
        vision_agent=vision_agent,
    )
    return {
        "web_search": adapter.handle_web_search,
        "play_media": adapter.handle_play_media,
        "vision": adapter.handle_vision,
    }
