"""ARIS Phase 10.4b — Real-Model Evaluation Script (Offline / Edge Evaluation).

Evaluates a real local model (e.g. Ollama gemma3:1b or mistral) against the
Phase 10.4 proposal schema, paraphrase positive set, and near-miss corpus.

NOTE:
- This script is completely separate from the unit test suite.
- It is skipped gracefully if no local LLM daemon is running.
- Per requirements: DO NOT RUN in this task.
- All performance benchmarks on this machine are labeled:
  'Windows development baseline'
"""

import json
import os
import sys
import time
import urllib.request
import urllib.error
from typing import Dict, List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from task.llm_planner import (
    LLMPlanner,
    LLMProposalProvider,
    build_planner_prompt,
    evaluate_pre_gate,
    PreGateStatus,
)


class OllamaProposalProvider(LLMProposalProvider):
    """Real HTTP client provider for local Ollama instances."""

    def __init__(self, model_name: str = "gemma3:1b", endpoint: str = "http://localhost:11434/api/generate", timeout_seconds: float = 3.0):
        self.model_name = model_name
        self.endpoint = endpoint
        self.timeout_seconds = timeout_seconds
        self.last_resp: str = ""

    def propose(self, utterance: str) -> str:
        prompt = build_planner_prompt(utterance)
        payload = {
            "model": self.model_name,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {
                "temperature": 0.0,
            },
        }

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.last_resp = data.get("response", "")
                return self.last_resp
        except urllib.error.URLError as e:
            raise TimeoutError(f"Ollama connection error or timeout: {e}")


def is_ollama_available(endpoint: str = "http://localhost:11434/api/tags") -> bool:
    """Check if local Ollama daemon is reachable."""
    try:
        req = urllib.request.Request(endpoint, method="GET")
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def run_evaluation():
    """Run offline evaluation if local model is available, otherwise skip."""
    print("============================================================")
    print("ARIS PHASE 10.4b — REAL-MODEL EVALUATION HARNESS")
    print("Benchmark Environment: Windows development baseline")
    print("============================================================")

    if not is_ollama_available():
        print("[SKIP] Local Ollama daemon not reachable on localhost:11434.")
        print("Real-model evaluation safely skipped (offline/CI mode).")
        return

    model_name = "gemma3:1b"
    provider = OllamaProposalProvider(model_name=model_name, timeout_seconds=4.0)
    planner = LLMPlanner(provider, llm_enabled=True, timeout_seconds=4.0)

    # Evaluation categories
    eval_categories = {
        "Paraphrase Positive Set": [
            "search for jazz then play the first one",
            "look up lofi and then start the top result",
            "find queen tracks then put on the result",
            "google acoustic guitar and then play the top track",
            "search for beethoven tracks and then play the result",
        ],
        "Near-Miss Negative Set": [
            "play Then by Brad Paisley",
            "play find me a way then play it",
            "researching jazz then playing it",
            "what happened back then",
            "search for cats then",
            "search for pizza then buy it",
            "remember that I like rock and then play music",
            "play music then pause",
            "search for rock music then play bohemian rhapsody",
            "look at this then search for it then play music",
        ],
    }

    category_stats = {}
    total_playback_plans = 0

    for cat_name, queries in eval_categories.items():
        print(f"\n--- Evaluating Category: {cat_name} ---")
        cat_valid = 0
        cat_abstained = 0
        cat_blocked = 0
        cat_playback = 0
        latencies = []

        for q in queries:
            t0 = time.perf_counter()
            plan = planner.propose(q)
            lat_ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(lat_ms)

            if plan is not None:
                cat_valid += 1
                status = "VALID_PLAN"
                # Track playback plans separately (Step 2 is play_media)
                if len(plan.steps) >= 2 and plan.steps[1].step_type == "play_media":
                    cat_playback += 1
                    total_playback_plans += 1
            elif provider.last_resp and "null" in provider.last_resp:
                cat_abstained += 1
                status = "MODEL_ABSTAINED"
            else:
                cat_blocked += 1
                status = "PRE_GATE_OR_VALIDATOR_BLOCKED"

            print(f"  Utterance: '{q[:45]:<45}' -> {status:<28} ({lat_ms:.1f} ms)")

        avg_cat_lat = sum(latencies) / len(latencies) if latencies else 0.0
        category_stats[cat_name] = {
            "total": len(queries),
            "valid": cat_valid,
            "abstained": cat_abstained,
            "blocked": cat_blocked,
            "playback_plans": cat_playback,
            "avg_latency_ms": avg_cat_lat,
        }

    print("\n============================================================")
    print("REAL-MODEL EVALUATION SUMMARY REPORT")
    print("Environment: Windows development baseline")
    print("============================================================")
    for cat_name, stats in category_stats.items():
        print(f"Category: {cat_name}")
        print(f"  Total Queries Tested    : {stats['total']}")
        print(f"  Valid Plans Formulated  : {stats['valid']}")
        print(f"  Playback Plans Tracked  : {stats['playback_plans']}")
        print(f"  Model Abstained         : {stats['abstained']}")
        print(f"  Blocked at Gate/Schema  : {stats['blocked']}")
        print(f"  Avg Latency per Query   : {stats['avg_latency_ms']:.2f} ms")
        print("------------------------------------------------------------")
    print(f"TOTAL PLAYBACK PLANS PRODUCED: {total_playback_plans}")
    print("============================================================\n")


if __name__ == "__main__":
    run_evaluation()
