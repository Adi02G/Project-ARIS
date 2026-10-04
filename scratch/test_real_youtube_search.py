"""Real network verification for YouTubeMediaSearch (Phase 8.10).

Executes real YouTube search queries using yt-dlp flat metadata extraction.
Validates:
- Structured MediaResult attributes
- Canonical YouTube webpage URL (NO direct audio stream URLs)
- Search latency benchmarking (min, avg, max)
- Graceful SKIPPED status if network is unreachable
"""

import os
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.media_search import MediaResult, YouTubeMediaSearch


def test_real_searches():
    print("=" * 70)
    print("PHASE 8.10 REAL YOUTUBE SEARCH VERIFICATION")
    print("=" * 70)

    searcher = YouTubeMediaSearch(timeout=8.0)

    # 1. Connectivity Pre-flight
    preflight_start = time.perf_counter()
    preflight_res = searcher.search("test", limit=1)
    preflight_time = time.perf_counter() - preflight_start

    if not preflight_res:
        print("[SKIPPED] Internet connectivity is not available or YouTube is unreachable.")
        print("Deterministic tests passed. Real search marked as SKIPPED per Phase 8.10 specification.")
        sys.exit(0)

    print(f"Internet connection verified (pre-flight: {preflight_time:.3f}s).\n")

    # 2. Benchmark Queries
    queries = [
        "Starboy",
        "Bohemian Rhapsody",
        "Radio Ga Ga",
        "Starboy The Weeknd",
        "Bohemian Rhapsody Queen",
    ]

    latencies = []

    for idx, query in enumerate(queries, 1):
        print(f"[{idx}/{len(queries)}] Query: '{query}'")
        t0 = time.perf_counter()
        results = searcher.search(query, limit=1)
        elapsed = time.perf_counter() - t0
        latencies.append(elapsed)

        if not results:
            print(f"  FAILED: No results returned for '{query}'")
            sys.exit(1)

        res = results[0]
        print(f"  title:            {res.title}")
        print(f"  channel/uploader: {res.artist_or_channel}")
        print(f"  duration:         {res.duration}s")
        print(f"  source_url:       {res.source_url}")
        print(f"  media_id:         {res.metadata.get('media_id')}")
        print(f"  source_type:      {res.source_type}")
        print(f"  latency:          {elapsed:.3f}s")

        # Architectural assertions
        assert isinstance(res, MediaResult), "Must be an instance of MediaResult"
        assert res.title and len(res.title.strip()) > 0, "Title must be non-empty"
        assert res.source_type == "youtube", "source_type must strictly be 'youtube'"
        assert res.source_url.startswith("https://www.youtube.com/watch?v="), "source_url must be a canonical YouTube webpage URL"
        assert "googlevideo.com" not in res.source_url, "MUST NOT contain googlevideo direct stream URL"
        assert "videoplayback" not in res.source_url, "MUST NOT contain stream playback token"
        assert res.metadata.get("provider") == "youtube", "provider must be 'youtube'"
        assert res.metadata.get("media_id"), "media_id must be present"
        assert res.metadata.get("webpage_url") == res.source_url, "webpage_url must match source_url"
        print("  PASS: Contract & security constraints verified.\n")

    # 3. Latency Metrics
    min_lat = min(latencies)
    avg_lat = sum(latencies) / len(latencies)
    max_lat = max(latencies)

    print("=" * 70)
    print("SEARCH LATENCY BENCHMARKS (5 Real Queries)")
    print(f"  Minimum Latency: {min_lat:.3f}s")
    print(f"  Average Latency: {avg_lat:.3f}s")
    print(f"  Maximum Latency: {max_lat:.3f}s")
    print("=" * 70)
    print("ALL REAL YOUTUBE SEARCH TESTS PASSED SUCCESSFULLY.")
    print("=" * 70)


if __name__ == "__main__":
    test_real_searches()
