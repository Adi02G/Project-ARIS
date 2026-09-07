"""ARIS Internet Agent — Controlled Online Access & Bridge.

Handles connectivity awareness, controlled web access, external context
retrieval, and graceful offline fallback.
"""

import socket
from tools.web_search import WebSearchTool


class InternetAgent:
    """Provides controlled internet access with connectivity checking and offline fallback."""

    def __init__(self, search_tool: WebSearchTool = None):
        self.search_tool = search_tool or WebSearchTool()
        self._last_connected_state = None

    def is_connected(self, host: str = "1.1.1.1", port: int = 53, timeout: float = 1.5) -> bool:
        """Fast, non-blocking check to determine if the device has internet access."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect((host, port))
            sock.close()
            self._last_connected_state = True
            return True
        except (socket.timeout, OSError):
            self._last_connected_state = False
            return False

    def search(self, query: str) -> dict:
        """Perform web search with explicit connectivity verification and offline fallback."""
        if not self.is_connected():
            print(f"[INTERNET AGENT] Offline — blocked search query: '{query}'", flush=True)
            return {
                "status": "offline",
                "query": query,
                "summary": "I am currently offline and cannot search the web.",
                "error": "No internet connection detected.",
            }

        print(f"[INTERNET AGENT] Online — routing search query: '{query}'", flush=True)
        return self.search_tool.search(query)

    def fetch_news(self, topic: str = "technology") -> dict:
        """Retrieve recent news for a topic if online."""
        return self.search(f"latest {topic} news")
