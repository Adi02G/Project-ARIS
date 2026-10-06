"""ARIS Phase 10.2 — Deterministic Mock Capability Handlers.

Provides safe, in-memory mock handlers for web search, media playback, and vision analysis.
Completely isolated from real audio/video hardware, cameras, network sockets, SQLite, and LLMs.
"""

from typing import Any, Callable, Dict


def mock_web_search(parameters: Dict[str, Any], context: Dict[int, Any]) -> Dict[str, Any]:
    """Deterministic mock handler for web search capability."""
    query = parameters.get("query", "")
    return {
        "status": "success",
        "action": "web_search",
        "query": query,
        "summary": f"Mock web search result for query: '{query}'",
        "result_count": 2,
    }


def mock_play_media(parameters: Dict[str, Any], context: Dict[int, Any]) -> Dict[str, Any]:
    """Deterministic mock handler for media playback capability."""
    query = parameters.get("query", "")
    return {
        "status": "playing",
        "action": "play_media",
        "query": query,
        "track_title": f"Mock Track ({query})",
        "player_state": "PLAYING",
    }


def mock_vision(parameters: Dict[str, Any], context: Dict[int, Any]) -> Dict[str, Any]:
    """Deterministic mock handler for visual capture and analysis capability."""
    prompt = parameters.get("prompt", "")
    return {
        "status": "success",
        "action": "vision",
        "prompt": prompt,
        "description": f"Mock visual scene description for prompt: '{prompt}'",
    }


def mock_failing_handler(parameters: Dict[str, Any], context: Dict[int, Any]) -> Dict[str, Any]:
    """Deterministic mock handler that always raises an unrecoverable exception."""
    raise RuntimeError("Simulated handler execution failure")


def get_default_mock_handlers() -> Dict[str, Callable[[Dict[str, Any], Dict[int, Any]], Any]]:
    """Return dictionary mapping step types to mock capability handlers."""
    return {
        "web_search": mock_web_search,
        "play_media": mock_play_media,
        "vision": mock_vision,
        "fail_action": mock_failing_handler,
    }
