"""ARIS Web Search Tool — Powered by Tavily Search.

Encapsulates web search queries via Tavily AI Search API with Brave & DDGS fallback.
Optimized for Raspberry Pi and AI Agent workflows.
"""

import json
import os
import requests

try:
    from ddgs import DDGS
except ImportError:
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        DDGS = None


class WebSearchTool:
    """Provides fast, AI-optimized search capability using Tavily with fallbacks."""

    def __init__(self, tavily_api_key: str = None, brave_api_key: str = None, max_results: int = 3):
        self.tavily_api_key = tavily_api_key or os.environ.get("TAVILY_API_KEY")
        self.brave_api_key = brave_api_key or os.environ.get("BRAVE_API_KEY")

        if not self.tavily_api_key or not self.brave_api_key:
            try:
                if os.path.exists("config.json"):
                    with open("config.json", "r", encoding="utf-8") as f:
                        cfg = json.load(f)
                        if not self.tavily_api_key:
                            self.tavily_api_key = cfg.get("tavily_api_key") or None
                        if not self.brave_api_key:
                            self.brave_api_key = cfg.get("brave_api_key") or None
            except Exception:
                pass

        self.max_results = max_results
        self.tavily_endpoint = "https://api.tavily.com/search"
        self.brave_endpoint = "https://api.search.brave.com/res/v1/web/search"

    def search(self, query: str) -> dict:
        """Perform search returning structured status and results."""
        if not query or not query.strip():
            return {"status": "empty", "results": [], "summary": ""}

        clean_query = query.strip()

        # 1. Primary: Tavily AI Search (Clean facts, fast, low CPU for Raspberry Pi)
        if self.tavily_api_key:
            try:
                payload = {
                    "api_key": self.tavily_api_key,
                    "query": clean_query,
                    "search_depth": "basic",
                    "include_answer": True,
                    "max_results": self.max_results,
                }
                resp = requests.post(self.tavily_endpoint, json=payload, timeout=8)
                if resp.status_code == 200:
                    data = resp.json()
                    answer = data.get("answer", "")
                    raw_results = data.get("results", [])
                    results = []
                    for r in raw_results[:self.max_results]:
                        results.append({
                            "title": r.get("title", ""),
                            "href": r.get("url", ""),
                            "body": r.get("content", ""),
                        })

                    top_snippet = raw_results[0].get("content", "") if raw_results else ""
                    title = raw_results[0].get("title", "No Title") if raw_results else "Tavily Search"

                    summary_parts = []
                    if answer:
                        summary_parts.append(f"Direct Answer: {answer}")
                    if top_snippet:
                        summary_parts.append(f"Details: {top_snippet[:350]}")

                    summary_text = "\n".join(summary_parts) or f"Results found for '{clean_query}'."

                    print(f"[SEARCH] Tavily search succeeded for '{clean_query}'", flush=True)
                    return {
                        "status": "success",
                        "source": "tavily",
                        "query": clean_query,
                        "title": title,
                        "snippet": answer or top_snippet[:350],
                        "results": results,
                        "summary": f"TAVILY SEARCH RESULTS for '{clean_query}':\n{summary_text}",
                    }
                else:
                    print(f"[TAVILY SEARCH ERROR] HTTP {resp.status_code}: {resp.text}", flush=True)
            except Exception as te:
                print(f"[TAVILY SEARCH EXCEPTION] {te}", flush=True)

        # 2. Secondary: Brave Search API (if Brave key is configured)
        if self.brave_api_key:
            try:
                headers = {
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                    "X-Subscription-Token": self.brave_api_key,
                }
                params = {"q": clean_query, "count": self.max_results}
                resp = requests.get(self.brave_endpoint, headers=headers, params=params, timeout=6)
                if resp.status_code == 200:
                    data = resp.json()
                    web_results = data.get("web", {}).get("results", [])
                    if web_results:
                        top = web_results[0]
                        title = top.get("title", "No Title")
                        snippet = top.get("description", "No snippet available.")
                        results = []
                        for r in web_results[:self.max_results]:
                            results.append({
                                "title": r.get("title", ""),
                                "href": r.get("url", ""),
                                "body": r.get("description", ""),
                            })
                        print(f"[SEARCH] Brave search succeeded for '{clean_query}'", flush=True)
                        return {
                            "status": "success",
                            "source": "brave",
                            "query": clean_query,
                            "title": title,
                            "snippet": snippet,
                            "results": results,
                            "summary": f"SEARCH RESULTS for '{clean_query}':\nTitle: {title}\nSnippet: {snippet}",
                        }
            except Exception as be:
                print(f"[BRAVE SEARCH EXCEPTION] {be}", flush=True)

        # 3. Tertiary Fallback: Free Keyless DDGS text search
        if DDGS:
            try:
                with DDGS() as ddgs:
                    raw_res = list(ddgs.text(clean_query, max_results=self.max_results))
                    if raw_res:
                        top = raw_res[0]
                        title = top.get("title", "No Title")
                        body = top.get("body", "")
                        snippet = body[:350]
                        print(f"[SEARCH] Fallback search succeeded for '{clean_query}'", flush=True)
                        return {
                            "status": "success",
                            "source": "fallback",
                            "query": clean_query,
                            "title": title,
                            "snippet": snippet,
                            "results": raw_res,
                            "summary": f"SEARCH RESULTS for '{clean_query}':\nTitle: {title}\nSnippet: {snippet}",
                        }
            except Exception as fe:
                print(f"[FALLBACK SEARCH ERROR] {fe}", flush=True)

        return {
            "status": "empty",
            "query": clean_query,
            "results": [],
            "summary": f"No results found for '{clean_query}'.",
        }
