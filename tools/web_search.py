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

    @staticmethod
    def _build_multi_result_summary(
        query: str,
        results: list,
        direct_answer: str = None,
        prefix: str = "SEARCH RESULTS",
        max_snippet_len: int = 500,
        max_total_len: int = 2500,
    ) -> str:
        """Construct bounded multi-result summary respecting per-snippet and total-length caps.

        Limits:
        - Per-snippet maximum: max_snippet_len (500 chars).
        - Total summary maximum: max_total_len (2,500 chars).
        """
        header = f"{prefix} for '{query}':"
        blocks = []

        if direct_answer and isinstance(direct_answer, str) and direct_answer.strip():
            ans_clean = direct_answer.strip()[:max_snippet_len].strip()
            if ans_clean:
                blocks.append(f"Direct Answer: {ans_clean}")

        for idx, r in enumerate(results, start=1):
            if not isinstance(r, dict):
                continue
            title = (r.get("title") or "No Title").strip()
            raw_body = (r.get("body") or r.get("content") or r.get("description") or "").strip()
            snippet = raw_body[:max_snippet_len].strip()

            if not snippet and (not title or title == "No Title"):
                continue

            if snippet:
                blocks.append(f"[{idx}] {title}\nSnippet: {snippet}")
            else:
                blocks.append(f"[{idx}] {title}")

        if not blocks:
            return f"No usable results found for '{query}'."

        summary_text = f"{header}\n" + "\n\n".join(blocks)
        if len(summary_text) > max_total_len:
            summary_text = summary_text[: max_total_len - 3].rstrip() + "..."
        return summary_text

    def search(self, query: str) -> dict:
        """Perform search returning structured status and results."""
        if not query or not query.strip():
            return {
                "status": "empty",
                "source": "",
                "query": "",
                "title": "",
                "snippet": "",
                "results": [],
                "summary": "",
            }

        clean_query = query.strip()
        last_source = ""

        # 1. Primary: Tavily AI Search (Clean facts, fast, low CPU for Raspberry Pi)
        if self.tavily_api_key:
            last_source = "tavily"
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

                    summary = self._build_multi_result_summary(
                        clean_query,
                        results,
                        direct_answer=answer,
                        prefix="TAVILY SEARCH RESULTS",
                    )

                    if not results and not answer:
                        return {
                            "status": "empty",
                            "source": "tavily",
                            "query": clean_query,
                            "title": "",
                            "snippet": "",
                            "results": [],
                            "summary": f"No usable results found for '{clean_query}'.",
                        }

                    if summary.startswith("No usable results"):
                        return {
                            "status": "empty",
                            "source": "tavily",
                            "query": clean_query,
                            "title": "",
                            "snippet": "",
                            "results": [],
                            "summary": summary,
                        }

                    top_snippet = results[0].get("body", "") if results else ""
                    title = results[0].get("title", "No Title") if results else "Tavily Search"

                    print(f"[SEARCH] Tavily search succeeded for '{clean_query}'", flush=True)
                    return {
                        "status": "success",
                        "source": "tavily",
                        "query": clean_query,
                        "title": title,
                        "snippet": (answer or top_snippet)[:500],
                        "results": results,
                        "summary": summary,
                    }
                else:
                    print(f"[TAVILY SEARCH ERROR] HTTP {resp.status_code}: {resp.text}", flush=True)
            except Exception as te:
                print(f"[TAVILY SEARCH EXCEPTION] {te}", flush=True)

        # 2. Secondary: Brave Search API (if Brave key is configured)
        if self.brave_api_key:
            last_source = "brave"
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
                    results = []
                    for r in web_results[:self.max_results]:
                        results.append({
                            "title": r.get("title", ""),
                            "href": r.get("url", ""),
                            "body": r.get("description", ""),
                        })

                    summary = self._build_multi_result_summary(
                        clean_query,
                        results,
                        prefix="SEARCH RESULTS",
                    )

                    if not results or summary.startswith("No usable results"):
                        return {
                            "status": "empty",
                            "source": "brave",
                            "query": clean_query,
                            "title": "",
                            "snippet": "",
                            "results": [],
                            "summary": f"No usable results found for '{clean_query}'.",
                        }

                    top = results[0]
                    title = top.get("title", "No Title")
                    snippet = top.get("body", "No snippet available.")

                    print(f"[SEARCH] Brave search succeeded for '{clean_query}'", flush=True)
                    return {
                        "status": "success",
                        "source": "brave",
                        "query": clean_query,
                        "title": title,
                        "snippet": snippet[:500],
                        "results": results,
                        "summary": summary,
                    }
            except Exception as be:
                print(f"[BRAVE SEARCH EXCEPTION] {be}", flush=True)

        # 3. Tertiary Fallback: Free Keyless DDGS text search
        if DDGS:
            last_source = "fallback"
            try:
                with DDGS() as ddgs:
                    raw_res = list(ddgs.text(clean_query, max_results=self.max_results))
                    results = []
                    for r in raw_res[:self.max_results]:
                        results.append({
                            "title": r.get("title", ""),
                            "href": r.get("href", ""),
                            "body": r.get("body", ""),
                        })

                    summary = self._build_multi_result_summary(
                        clean_query,
                        results,
                        prefix="SEARCH RESULTS",
                    )

                    if not results or summary.startswith("No usable results"):
                        return {
                            "status": "empty",
                            "source": "fallback",
                            "query": clean_query,
                            "title": "",
                            "snippet": "",
                            "results": [],
                            "summary": f"No usable results found for '{clean_query}'.",
                        }

                    top = results[0]
                    title = top.get("title", "No Title")
                    body = top.get("body", "")
                    snippet = body[:500]

                    print(f"[SEARCH] Fallback search succeeded for '{clean_query}'", flush=True)
                    return {
                        "status": "success",
                        "source": "fallback",
                        "query": clean_query,
                        "title": title,
                        "snippet": snippet,
                        "results": results,
                        "summary": summary,
                    }
            except Exception as fe:
                print(f"[FALLBACK SEARCH ERROR] {fe}", flush=True)

        return {
            "status": "empty",
            "source": last_source,
            "query": clean_query,
            "title": "",
            "snippet": "",
            "results": [],
            "summary": f"No results found for '{clean_query}'.",
        }
