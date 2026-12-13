"""ARIS Phase 8.8 — Media Performance, Resource Stability & Longer-Run Validation.

Covers:
- Step 6: Detailed Component & End-to-End Latency Benchmarking (Min, Med, Avg, Max)
- Step 7: Memory / Resource Stability (RSS before/after 25 cycles, thread counts)
- Step 8: Complete Cleanup Lifecycle & Re-instantiation Validation
- Step 9: E2E Failure Recovery Validation (Search failure & Player failure recovery)
- Step 10: 30-Command Longer-Run Stability (Deterministic cycle cascade, latency drift check)
"""

import ctypes
import ctypes.wintypes
import gc
import os
import statistics
import sys
import threading
import time
from typing import Dict, List, Optional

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
from tools.media_player import MediaPlayerInterface, MediaState, SystemMediaPlayer
from tools.media_search import MediaResult, MediaSearchInterface, MockMediaSearch

LOCAL_AUDIO = os.path.abspath(os.path.join(PROJECT_ROOT, "scratch", "test_long_song.wav"))
SYSTEM_PROMPT = "You are ARIS, an offline multimodal AI assistant."


def get_process_rss_mb() -> float:
    """Get current process working set size (RSS) in megabytes using Windows API."""
    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.wintypes.DWORD),
            ("PageFaultCount", ctypes.wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    psapi = ctypes.windll.psapi
    kernel32 = ctypes.windll.kernel32
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PMC), ctypes.wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
    kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE

    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    res = psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    if not res:
        return 0.0
    return pmc.WorkingSetSize / (1024.0 * 1024.0)


def fmt_stats(name: str, values: List[float]) -> str:
    v_ms = [v * 1000 for v in values]
    return f"{name:32s}: Min = {min(v_ms):6.2f} ms | Med = {statistics.median(v_ms):6.2f} ms | Avg = {statistics.mean(v_ms):6.2f} ms | Max = {max(v_ms):6.2f} ms"


def main():
    print("=" * 80)
    print("ARIS PHASE 8.8: PERFORMANCE, MEMORY, CLEANUP & STABILITY TEST SUITE")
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
        print("[FAIL] LibVLC not available.")
        return

    media_agent = MediaAgent(media_search=media_search, media_player=media_player)
    spoken_tts = []

    def tts_callback(text):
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
        # =====================================================================
        # 1. COMPONENT & E2E LATENCY MEASUREMENTS (STEP 6)
        # =====================================================================
        print("\n" + "=" * 70)
        print("SECTION 1: COMPONENT & E2E LATENCY MEASUREMENTS (25 ITERATIONS)")
        print("=" * 70)

        latencies: Dict[str, List[float]] = {
            "intent": [],
            "search": [],
            "vlc_play_call": [],
            "cmd_to_play": [],
            "pause": [],
            "resume": [],
            "stop": [],
        }

        for i in range(25):
            # A. Intent classification
            t0 = time.perf_counter()
            intent_router.classify("play Starboy")
            latencies["intent"].append(time.perf_counter() - t0)

            # B. Media search
            t0 = time.perf_counter()
            media_search.search("Starboy")
            latencies["search"].append(time.perf_counter() - t0)

            # C. LibVLC direct play call
            t0 = time.perf_counter()
            media_player.play(LOCAL_AUDIO)
            latencies["vlc_play_call"].append(time.perf_counter() - t0)
            media_player.stop()

            # D. Total command-to-play start
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("play Starboy")
            while time.perf_counter() - t0 < 2.0:
                if media_player.is_playing():
                    break
                time.sleep(0.005)
            latencies["cmd_to_play"].append(time.perf_counter() - t0)

            # E. Pause latency
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("pause music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.get_state() == MediaState.PAUSED:
                    break
                time.sleep(0.005)
            latencies["pause"].append(time.perf_counter() - t0)

            # F. Resume latency
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("resume music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.is_playing():
                    break
                time.sleep(0.005)
            latencies["resume"].append(time.perf_counter() - t0)

            # G. Stop latency
            t0 = time.perf_counter()
            spoken_tts.clear()
            orchestrator.handle_request("stop music")
            while time.perf_counter() - t0 < 1.0:
                if media_player.get_state() == MediaState.STOPPED:
                    break
                time.sleep(0.005)
            latencies["stop"].append(time.perf_counter() - t0)

        print(fmt_stats("A. Intent Classification", latencies["intent"]))
        print(fmt_stats("B. Media Search", latencies["search"]))
        print(fmt_stats("C. LibVLC Play Call", latencies["vlc_play_call"]))
        print(fmt_stats("D. Total Command-to-Play", latencies["cmd_to_play"]))
        print(fmt_stats("E. Pause Latency", latencies["pause"]))
        print(fmt_stats("F. Resume Latency", latencies["resume"]))
        print(fmt_stats("G. Stop Latency", latencies["stop"]))

        # =====================================================================
        # 2. MEMORY & RESOURCE STABILITY (STEP 7)
        # =====================================================================
        print("\n" + "=" * 70)
        print("SECTION 2: MEMORY & RESOURCE STABILITY (25 CYCLES)")
        print("=" * 70)

        gc.collect()
        initial_rss = get_process_rss_mb()
        initial_threads = threading.active_count()
        print(f"  Initial Process RSS : {initial_rss:.2f} MB")
        print(f"  Initial Active Threads: {initial_threads}")

        for cycle in range(1, 26):
            orchestrator.handle_request("play Starboy")
            time.sleep(0.02)
            orchestrator.handle_request("stop music")
            time.sleep(0.02)

        time.sleep(0.5)
        gc.collect()
        final_rss = get_process_rss_mb()
        final_threads = threading.active_count()
        delta_rss = final_rss - initial_rss

        print(f"  Final Process RSS   : {final_rss:.2f} MB")
        print(f"  Delta RSS           : {delta_rss:+.2f} MB")
        print(f"  Final Active Threads: {final_threads} (delta = {final_threads - initial_threads})")
        # Ensure memory growth is negligible (less than 15MB allowance for native buffer caches)
        assert delta_rss < 15.0, f"Memory leak detected: {delta_rss:.2f} MB growth"
        assert final_threads <= initial_threads + 5, f"Thread growth detected: initial={initial_threads}, final={final_threads}"
        print("  PASS: Resource stability verified; no memory or thread leaks.")


        # =====================================================================
        # 3. CLEANUP & RE-INSTANTIATION VALIDATION (STEP 8)
        # =====================================================================
        print("\n" + "=" * 70)
        print("SECTION 3: CLEANUP & RE-INSTANTIATION VALIDATION")
        print("=" * 70)

        # Step 1: Play
        assert media_player.play(LOCAL_AUDIO) is True
        assert media_player.is_playing() is True

        # Step 2: Stop
        assert media_player.stop() is True
        assert media_player.get_state() == MediaState.STOPPED

        # Step 3: Release
        media_player.release()
        assert media_player.is_available() is False

        # Step 4: Create new SystemMediaPlayer
        new_player = SystemMediaPlayer()
        assert new_player.is_available() is True
        print("  PASS: New SystemMediaPlayer created cleanly after releasing previous instance.")

        # Step 5: Play again
        assert new_player.play(LOCAL_AUDIO) is True
        time.sleep(0.1)
        assert new_player.is_playing() is True

        # Step 6: Stop
        assert new_player.stop() is True
        assert new_player.get_state() == MediaState.STOPPED

        # Step 7: Release
        new_player.release()
        assert new_player.is_available() is False

        # Verify repeated release() does not crash
        new_player.release()
        new_player.release()
        print("  PASS: Repeated release() calls executed cleanly without exception.")

        # Verify post-release behavior remains controlled
        assert new_player.play(LOCAL_AUDIO) is False
        assert new_player.pause() is False
        assert new_player.resume() is False
        assert new_player.stop() is True
        assert new_player.is_playing() is False
        print("  PASS: Controlled rejection of all post-release operations verified.")

        # =====================================================================
        # 4. FAILURE RECOVERY E2E (STEP 9)
        # =====================================================================
        print("\n" + "=" * 70)
        print("SECTION 4: FAILURE RECOVERY E2E")
        print("=" * 70)

        # Sub-test 4A: Search Failure Recovery
        class FlakySearch(MediaSearchInterface):
            def __init__(self):
                self.failing = True
            def search(self, query: str, limit: int = 5):
                if self.failing:
                    raise RuntimeError("Remote catalog index down")
                return [MediaResult("Starboy", "The Weeknd", LOCAL_AUDIO, "local", 30.0)]

        flaky_search = FlakySearch()
        rec_player = SystemMediaPlayer()
        rec_agent = MediaAgent(media_search=flaky_search, media_player=rec_player)
        rec_orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt=SYSTEM_PROMPT,
            intent_router=intent_router,
            media_agent=rec_agent,
            memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
        )

        spoken_tts.clear()
        rec_orch.handle_request("play Starboy")
        assert "unavailable" in spoken_tts[-1].lower()
        print(f"  [4A-1] Search failure produced clean response: '{spoken_tts[-1]}'")
        assert rec_player.is_playing() is False

        # Recover search
        flaky_search.failing = False
        spoken_tts.clear()
        rec_orch.handle_request("play Starboy")
        time.sleep(0.2)
        assert rec_player.is_playing() is True
        assert "now playing starboy" in spoken_tts[-1].lower()
        print(f"  [4A-2] Post-failure request recovered cleanly: '{spoken_tts[-1]}' (state={rec_player.get_state().name})")
        rec_player.stop()

        # Sub-test 4B: Player Failure Recovery
        class FlakyPlayer(MediaPlayerInterface):
            def __init__(self):
                self.failing = True
                self._state = MediaState.IDLE
            def play(self, src: str) -> bool:
                if self.failing:
                    self._state = MediaState.ERROR
                    raise RuntimeError("Hardware audio endpoint locked")
                self._state = MediaState.PLAYING
                return True
            def pause(self) -> bool:
                return False
            def resume(self) -> bool:
                return False
            def stop(self) -> bool:
                self._state = MediaState.STOPPED
                return True
            def is_playing(self) -> bool:
                return self._state == MediaState.PLAYING
            def get_state(self) -> MediaState:
                return self._state
            def get_current_source(self) -> Optional[str]:
                return None

        flaky_player = FlakyPlayer()
        player_fail_agent = MediaAgent(media_search=media_search, media_player=flaky_player)
        player_fail_orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt=SYSTEM_PROMPT,
            intent_router=intent_router,
            media_agent=player_fail_agent,
            memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
        )

        spoken_tts.clear()
        player_fail_orch.handle_request("play Starboy")
        assert "unable to play" in spoken_tts[-1].lower()
        print(f"  [4B-1] Player failure produced clean response: '{spoken_tts[-1]}'")
        assert flaky_player.is_playing() is False

        # Recover player
        flaky_player.failing = False
        spoken_tts.clear()
        player_fail_orch.handle_request("play Starboy")
        assert flaky_player.is_playing() is True
        assert "now playing starboy" in spoken_tts[-1].lower()
        print(f"  [4B-2] Post-failure recovery succeeded without restart: '{spoken_tts[-1]}' (state={flaky_player.get_state().name})")

        rec_player.release()

        # =====================================================================
        # 5. LONGER RUN STABILITY (30 CONSECUTIVE COMMANDS) (STEP 10)
        # =====================================================================
        print("\n" + "=" * 70)
        print("SECTION 5: LONGER RUN STABILITY (30 CONSECUTIVE COMMANDS)")
        print("=" * 70)

        stable_player = SystemMediaPlayer()
        stable_agent = MediaAgent(media_search=media_search, media_player=stable_player)
        stable_orch = Orchestrator(
            state_manager=state_mgr,
            llm_manager=llm_mgr,
            system_prompt=SYSTEM_PROMPT,
            intent_router=intent_router,
            media_agent=stable_agent,
            memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
        )

        sequence = [
            ("play Starboy", MediaState.PLAYING),
            ("pause music", MediaState.PAUSED),
            ("resume music", MediaState.PLAYING),
            ("stop music", MediaState.STOPPED),
            ("play Starboy", MediaState.PLAYING),
            ("stop music", MediaState.STOPPED),
        ] * 5  # 6 * 5 = 30 consecutive commands

        exceptions_caught = 0
        state_corruptions = 0
        cycle_times = []

        for idx, (cmd, expected_st) in enumerate(sequence, 1):
            t_cmd = time.perf_counter()
            try:
                spoken_tts.clear()
                stable_orch.handle_request(cmd)
                st = stable_player.get_state()
                if st != expected_st:
                    # Give LibVLC 100ms grace for async state update
                    time.sleep(0.1)
                    st = stable_player.get_state()
                if st != expected_st:
                    state_corruptions += 1
            except Exception as e:
                exceptions_caught += 1
                print(f"  [ERROR] Command {idx} ('{cmd}') failed: {e}")
            dur = (time.perf_counter() - t_cmd) * 1000
            cycle_times.append(dur)
            if idx % 6 == 0:
                print(f"  Completed command {idx:2d}/30: '{cmd}' -> {stable_player.get_state().name} ({dur:5.1f} ms)")

        # Compare latency drift between first 6 and last 6 commands
        first_6_avg = statistics.mean(cycle_times[:6])
        last_6_avg = statistics.mean(cycle_times[-6:])
        print(f"\n  Latency Drift Check: First 6 Avg = {first_6_avg:.2f} ms | Last 6 Avg = {last_6_avg:.2f} ms")
        print(f"  Exceptions Caught  : {exceptions_caught}")
        print(f"  State Corruptions  : {state_corruptions}")

        assert exceptions_caught == 0, f"{exceptions_caught} exceptions occurred during 30 commands!"
        assert state_corruptions == 0, f"{state_corruptions} state corruptions detected!"
        assert stable_player.get_state() == MediaState.STOPPED
        assert stable_agent.is_playing() is False

        # Verify agent is immediately ready for next command
        spoken_tts.clear()
        stable_orch.handle_request("play Starboy")
        assert stable_player.is_playing() is True
        print(f"  PASS: Post-stability command verification succeeded: '{spoken_tts[-1]}'")
        stable_player.stop()
        stable_player.release()

        print("\n" + "=" * 80)
        print("ALL SECTIONS OF PERFORMANCE, MEMORY, CLEANUP & STABILITY TEST PASSED!")
        print("=" * 80)
        return True

    finally:
        media_player.release()


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
