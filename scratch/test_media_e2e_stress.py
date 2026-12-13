"""ARIS Phase 8.8 — Repeated Media E2E Stress & Latency Profiling.

Executes:
1. Part A: 10 complete cycles of PLAY -> PAUSE -> RESUME -> STOP
2. Part B: 20 rapid cycles of PLAY -> STOP

Measures and reports:
- play-start latency
- pause latency
- resume latency
- stop latency
- total cycle duration
(Min, Median, Average, Max using time.perf_counter())
"""

import os
import statistics
import sys
import time
from typing import Dict, List

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.media_agent import MediaAgent
from core.intent_router import IntentRouter
from core.llm_manager import LLMManager
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from core.state_manager import SoundManager, StateManager
from tools.media_player import MediaState, SystemMediaPlayer
from tools.media_search import MediaResult, MockMediaSearch

LOCAL_AUDIO = os.path.abspath(os.path.join(PROJECT_ROOT, "scratch", "test_long_song.wav"))
SYSTEM_PROMPT = "You are ARIS, an offline multimodal AI assistant."


def print_stats(title: str, values: List[float]):
    if not values:
        print(f"  {title}: N/A")
        return
    v_ms = [v * 1000 for v in values]
    print(f"  {title:30s}: Min = {min(v_ms):6.2f} ms | Med = {statistics.median(v_ms):6.2f} ms | Avg = {statistics.mean(v_ms):6.2f} ms | Max = {max(v_ms):6.2f} ms")


def run_e2e_stress_test():
    print("=" * 80)
    print("ARIS PHASE 8.8: REPEATED E2E CYCLES & LATENCY PROFILING")
    print("=" * 80)

    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)

    catalog = [
        MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd",
            source_url=LOCAL_AUDIO,
            source_type="local",
            duration=30.0,
        )
    ]
    media_search = MockMediaSearch(catalog=catalog)
    media_player = SystemMediaPlayer()
    if not media_player.is_available():
        print("[FAIL] LibVLC is not available on this environment.")
        return

    media_agent = MediaAgent(media_search=media_search, media_player=media_player)
    spoken_tts = []

    def tts_callback(text: str):
        spoken_tts.append(text)

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt=SYSTEM_PROMPT,
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
    )

    try:
        # ---------------------------------------------------------------------
        # PART A: 10 COMPLETE CYCLES (PLAY -> PAUSE -> RESUME -> STOP)
        # ---------------------------------------------------------------------
        print("\n--- PART A: 10 FULL CYCLES (PLAY -> PAUSE -> RESUME -> STOP) ---")
        full_cycle_stats: Dict[str, List[float]] = {
            "play": [],
            "pause": [],
            "resume": [],
            "stop": [],
            "total": [],
        }

        for i in range(1, 11):
            cycle_start = time.perf_counter()

            # 1. PLAY
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("play Starboy")
            # Wait until LibVLC confirms state or timeout
            while time.perf_counter() - t0 < 2.0:
                if media_player.is_playing():
                    break
                time.sleep(0.01)
            t_play = time.perf_counter() - t0
            assert media_player.get_state() == MediaState.PLAYING, f"Cycle {i} PLAY failed: {media_player.get_state()}"
            full_cycle_stats["play"].append(t_play)

            # Small listening delay
            time.sleep(0.05)

            # 2. PAUSE
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("pause music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.get_state() == MediaState.PAUSED:
                    break
                time.sleep(0.01)
            t_pause = time.perf_counter() - t0
            assert media_player.get_state() == MediaState.PAUSED, f"Cycle {i} PAUSE failed: {media_player.get_state()}"
            full_cycle_stats["pause"].append(t_pause)

            time.sleep(0.05)

            # 3. RESUME
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("resume music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.get_state() == MediaState.PLAYING:
                    break
                time.sleep(0.01)
            t_resume = time.perf_counter() - t0
            assert media_player.get_state() == MediaState.PLAYING, f"Cycle {i} RESUME failed: {media_player.get_state()}"
            full_cycle_stats["resume"].append(t_resume)

            time.sleep(0.05)

            # 4. STOP
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("stop music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.get_state() == MediaState.STOPPED:
                    break
                time.sleep(0.01)
            t_stop = time.perf_counter() - t0
            assert media_player.get_state() == MediaState.STOPPED, f"Cycle {i} STOP failed: {media_player.get_state()}"
            full_cycle_stats["stop"].append(t_stop)

            t_cycle = time.perf_counter() - cycle_start
            full_cycle_stats["total"].append(t_cycle)
            print(f"  Cycle {i:2d}/10: Play={t_play*1000:5.1f}ms | Pause={t_pause*1000:5.1f}ms | Resume={t_resume*1000:5.1f}ms | Stop={t_stop*1000:5.1f}ms | Total={t_cycle*1000:5.1f}ms")

        print("\n[PART A SUMMARY - 10 FULL CYCLES]")
        print_stats("Play Latency", full_cycle_stats["play"])
        print_stats("Pause Latency", full_cycle_stats["pause"])
        print_stats("Resume Latency", full_cycle_stats["resume"])
        print_stats("Stop Latency", full_cycle_stats["stop"])
        print_stats("Total Cycle Duration", full_cycle_stats["total"])

        # ---------------------------------------------------------------------
        # PART B: 20 PLAY/STOP CYCLES
        # ---------------------------------------------------------------------
        print("\n--- PART B: 20 RAPID PLAY/STOP CYCLES ---")
        play_stop_stats: Dict[str, List[float]] = {
            "play": [],
            "stop": [],
            "total": [],
        }

        for j in range(1, 21):
            cycle_start = time.perf_counter()

            # 1. PLAY
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("play Starboy")
            while time.perf_counter() - t0 < 2.0:
                if media_player.is_playing():
                    break
                time.sleep(0.01)
            t_play = time.perf_counter() - t0
            assert media_player.get_state() == MediaState.PLAYING, f"Cycle {j} PLAY failed: {media_player.get_state()}"
            play_stop_stats["play"].append(t_play)

            time.sleep(0.05)

            # 2. STOP
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("stop music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.get_state() == MediaState.STOPPED:
                    break
                time.sleep(0.01)
            t_stop = time.perf_counter() - t0
            assert media_player.get_state() == MediaState.STOPPED, f"Cycle {j} STOP failed: {media_player.get_state()}"
            play_stop_stats["stop"].append(t_stop)

            t_cycle = time.perf_counter() - cycle_start
            play_stop_stats["total"].append(t_cycle)
            if j % 5 == 0 or j == 1:
                print(f"  Cycle {j:2d}/20: Play={t_play*1000:5.1f}ms | Stop={t_stop*1000:5.1f}ms | Total={t_cycle*1000:5.1f}ms")

        print("\n[PART B SUMMARY - 20 PLAY/STOP CYCLES]")
        print_stats("Play Latency", play_stop_stats["play"])
        print_stats("Stop Latency", play_stop_stats["stop"])
        print_stats("Total Cycle Duration", play_stop_stats["total"])

        print("\n" + "=" * 80)
        print("ALL 10 FULL CYCLES AND 20 PLAY/STOP CYCLES COMPLETED WITH 100% STABILITY!")
        print("=" * 80)

    finally:
        media_player.release()


if __name__ == "__main__":
    run_e2e_stress_test()
