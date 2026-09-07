"""ARIS Web Search Tool.

Encapsulates web search queries via DuckDuckGo with news-first retrieval
and general text fallback.
"""

from duckduckgo_search import DDGS


class WebSearchTool:
    """Provides news and general search capability."""

    def __init__(self, region: str = "us-en", max_results: int = 3):
        self.region = region
        self.max_results = max_results

    def search(self, query: str) -> dict:
        """Perform search returning structured status and results."""
        if not query or not query.strip():
            return {"status": "empty", "results": [], "summary": ""}

        clean_query = query.strip()
        try:
            with DDGS() as ddgs:
                results = []
                # 1. News search first
                try:
                    results = list(
                        ddgs.news(clean_query, region=self.region, max_results=self.max_results)
                    )
                except Exception as ne:
                    print(f"[SEARCH] News query failed: {ne}", flush=True)

                # 2. Text fallback
                if not results:
                    try:
                        results = list(
                            ddgs.text(clean_query, region=self.region, max_results=self.max_results)
                        )
                    except Exception as te:
                        print(f"[SEARCH] Text query failed: {te}", flush=True)

                if not results:
                    return {
                        "status": "empty",
                        "query": clean_query,
                        "results": [],
                        "summary": f"No results found for '{clean_query}'.",
                    }

                top = results[0]
                title = top.get("title", "No Title")
                body = top.get("body", top.get("snippet", "No Content"))
                snippet = body[:350]

                return {
                    "status": "success",
                    "query": clean_query,
                    "title": title,
                    "snippet": snippet,
                    "results": results,
                    "summary": f"SEARCH RESULTS for '{clean_query}':\nTitle: {title}\nSnippet: {snippet}",
                }

        except Exception as e:
            print(f"[SEARCH ERROR] {e}", flush=True)
            return {
                "status": "error",
                "query": clean_query,
                "error": str(e),
                "summary": "Search operation encountered a connection error.",
            }
