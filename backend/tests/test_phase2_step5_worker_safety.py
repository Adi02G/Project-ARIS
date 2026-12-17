"""Phase 2 Step 5 regression tests: Bridge Cooperative Cancellation & Worker Lifecycle Safety."""

import asyncio
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest

import httpx
import uvicorn

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.aris_bridge import (  # noqa: E402
    ARISBridge,
    BridgeResponse,
    BridgeTimeoutError,
    BridgeUnavailableError,
)
from backend.config import BackendConfig  # noqa: E402
from backend.server import create_app  # noqa: E402
from core.intent_router import IntentRouter  # noqa: E402
from core.orchestrator import Orchestrator  # noqa: E402
from core.state_manager import BotStates, SilentSoundManager, StateManager  # noqa: E402
from memory.memory_manager import MemoryManager  # noqa: E402
from memory.sqlite_memory import SQLiteMemoryStore  # noqa: E402
from task.plan_executor import PlanExecutor  # noqa: E402
from task.task_models import TaskPlan, TaskStep  # noqa: E402


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _SynchronizedLLM:
    """Deterministic fake LLM controllable via threading.Event hooks."""

    def __init__(self):
        self.text_model = "gemma3:1b"
        self.vision_model = "moondream"
        self.entered_stream = threading.Event()
        self.release_stream = threading.Event()
        self.release_stream.set()
        self.second_chunk_gate = threading.Event()
        self.second_chunk_gate.set()
        self.block_once = False
        self.calls = []
        self._lock = threading.Lock()
        self.in_flight = 0
        self.max_in_flight = 0

    def chat_stream(self, messages, model=None):
        user_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user_text = msg.get("content", "")
                break

        with self._lock:
            self.calls.append(user_text)
            self.in_flight += 1
            if self.in_flight > self.max_in_flight:
                self.max_in_flight = self.in_flight

        try:
            self.entered_stream.set()
            yield {"message": {"content": f"Part1({user_text}) "}}
            if self.block_once or not self.release_stream.is_set():
                self.block_once = False
                self.release_stream.wait(timeout=5.0)
            yield {"message": {"content": f"Part2({user_text})"}}
        finally:
            with self._lock:
                self.in_flight -= 1

    def chat(self, messages, model=None, options=None):
        return "Summary reply"


class _BlockingOrchestratorDouble:
    """Minimal deterministic Orchestrator test double for worker lifecycle & callback isolation."""

    def __init__(self, state_manager: StateManager, memory_manager: MemoryManager):
        self.state_manager = state_manager
        self.memory_manager = memory_manager
        self.llm_manager = type("LLM", (), {"text_model": "gemma3:1b", "vision_model": None})()
        self.media_agent = None
        self.vision_agent = None
        self.intent_router = IntentRouter(llm_manager=self.llm_manager)
        self.planner_enabled = False
        self.planner = None
        self.chat_memory = True
        self.stream_text_callback = None
        self.tts_enqueue_callback = None

        self.worker_entered = threading.Event()
        self.worker_release = threading.Event()
        self.worker_release.set()
        self.late_callbacks_done = threading.Event()
        self.invocations = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.observed_interrupted_fn = None
        self.interrupted_after_release = None
        self._guard = threading.Lock()
        self.block_next = False
        self.emit_late_after_release = False

    def handle_request(
        self,
        text,
        img_path=None,
        session_id=None,
        client_id=None,
        client_type="web",
        client_scopes=None,
        is_interrupted_func=None,
    ):
        with self._guard:
            self.invocations += 1
            self.in_flight += 1
            if self.in_flight > self.max_in_flight:
                self.max_in_flight = self.in_flight
            self.observed_interrupted_fn = is_interrupted_func
            should_block = self.block_next
            self.block_next = False

        try:
            self.state_manager.set_state(BotStates.THINKING, "Thinking...")
            if should_block and self.stream_text_callback:
                self.stream_text_callback(f"Early({client_id}:{text}) ", newline=False)

            self.worker_entered.set()
            if should_block:
                self.worker_release.wait(timeout=5.0)

            self.interrupted_after_release = bool(is_interrupted_func and is_interrupted_func())
            if self.emit_late_after_release and self.interrupted_after_release:
                # Simulate a worker blindly firing late callbacks after caller timed out
                if self.stream_text_callback:
                    self.stream_text_callback("LATE_STALE_TEXT", newline=False)
                if self.tts_enqueue_callback:
                    self.tts_enqueue_callback("Late stale TTS sentence.")
                self.state_manager.set_state(BotStates.SPEAKING, "Stale speaking transition")
                self.late_callbacks_done.set()
                return

            self.state_manager.set_state(BotStates.SPEAKING, "Speaking")
            reply = f"OK[{client_id}] {text}"
            if self.stream_text_callback:
                self.stream_text_callback(reply, newline=True)
            if self.tts_enqueue_callback:
                self.tts_enqueue_callback(reply)
            if session_id:
                self.memory_manager.record_conversation_turn(
                    user_message=text,
                    assistant_message=reply,
                    session_id=session_id,
                    client_id=client_id,
                )
        finally:
            with self._guard:
                self.in_flight -= 1

    def close(self):
        return None


class TestPhase2Step5WorkerSafety(unittest.IsolatedAsyncioTestCase):
    """Verifies Step 5 bridge cooperative cancellation, worker locking, callback isolation, and recovery."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="aris_step5_ws_", ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp_dir.name) / "step5.db"
        self.store = SQLiteMemoryStore(db_path=self.db_path)
        self.mem_mgr = MemoryManager(store=self.store)
        self.state_mgr = StateManager(sound_manager=SilentSoundManager())

    async def asyncTearDown(self):
        self.store.close()
        self.tmp_dir.cleanup()

    async def _wait_until(self, predicate, timeout: float = 3.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() >= deadline:
                raise AssertionError("Condition was not met before timeout.")
            await asyncio.sleep(0.01)

    async def test_1_slow_orchestrator_timeout_and_2_cancellation_propagation(self):
        """Slow Orchestrator triggers BridgeTimeoutError (504), propagates cancel_event, and skips DB save."""
        llm = _SynchronizedLLM()
        llm.release_stream.clear()
        llm.block_once = True

        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=llm,
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(llm_manager=llm),
            memory_manager=self.mem_mgr,
            fact_extractor=None,
        )
        observed_flags = []
        orig_handle = orch.handle_request

        def _spied_handle(*args, **kwargs):
            fn = kwargs.get("is_interrupted_func")
            observed_flags.append(fn)
            return orig_handle(*args, **kwargs)

        orch.handle_request = _spied_handle

        bridge = ARISBridge(orchestrator=orch, state_manager=self.state_mgr, request_timeout_seconds=0.12)
        try:
            with self.assertRaises(BridgeTimeoutError):
                await bridge.process_message(
                    "Explain quantum tunneling",
                    source="web",
                    client_id="alice",
                    session_id="alice:s1",
                )

            # Worker is still alive inside chat_stream until we release it
            self.assertTrue(bridge.active_worker_alive)
            self.assertEqual(bridge.abandoned_worker_count, 1)
            self.assertEqual(self.state_mgr.get_state()[0], BotStates.ERROR)

            # Cooperative cancellation flag was passed into Orchestrator and is now True
            self.assertEqual(len(observed_flags), 1)
            self.assertIsNotNone(observed_flags[0])
            self.assertTrue(orch._is_interrupted(observed_flags[0]))

            # Unblock worker and wait cleanly for it to unwind
            llm.release_stream.set()
            await self._wait_until(lambda: not bridge.active_worker_alive)
            self.assertEqual(bridge.abandoned_worker_count, 0)

            # Cancelled turn must NOT persist partial assistant output into conversation history
            turns = await bridge.get_session_history("alice:s1", client_id="alice")
            self.assertEqual(turns, [])
        finally:
            llm.release_stream.set()
            bridge.shutdown()

    async def test_2b_plan_executor_respects_cooperative_interruption(self):
        """Multi-step TaskPlan halts cleanly between steps when cancellation event fires."""
        step1_started = threading.Event()
        step1_release = threading.Event()
        executed_steps = []
        cancel_ev = threading.Event()

        class _FakePlanLLM:
            text_model = "gemma3:1b"
            vision_model = None

        orch = Orchestrator(
            state_manager=self.state_mgr,
            llm_manager=_FakePlanLLM(),
            system_prompt="You are ARIS.",
            intent_router=IntentRouter(llm_manager=_FakePlanLLM()),
            internet_agent=object(),
            memory_manager=self.mem_mgr,
            fact_extractor=None,
            planner_enabled=True,
        )

        def _fake_decompose(_text):
            return TaskPlan(
                task_id="plan-step5",
                original_request="search then respond",
                steps=[
                    TaskStep(step_id=1, step_type="web_search", parameters={"query": "quantum"}),
                    TaskStep(step_id=2, step_type="web_search", parameters={"query": "physics"}, dependencies=[1]),
                ],
            )

        orch.planner = type("FakePlanner", (), {"decompose": staticmethod(_fake_decompose)})()
        orch.intent_router = type(
            "PlanRouter",
            (),
            {
                "classify": staticmethod(
                    lambda _t: type(
                        "IR",
                        (),
                        {"intent": __import__("core.intent_router", fromlist=["Intent"]).Intent.COMPLEX_MULTI_STEP_TASK},
                    )()
                )
            },
        )()

        def _step_search(params, _context):
            executed_steps.append(params.get("query"))
            step1_started.set()
            step1_release.wait(timeout=3.0)
            return {"summary": "quantum result"}

        orch.plan_executor = PlanExecutor(handlers={"web_search": _step_search})

        worker = threading.Thread(
            target=orch.handle_request,
            kwargs={
                "text": "search and tell me",
                "session_id": "alice:plan",
                "client_id": "alice",
                "client_type": "web",
                "client_scopes": {"chat", "tools:search"},
                "is_interrupted_func": cancel_ev.is_set,
            },
            daemon=True,
        )
        worker.start()
        self.assertTrue(step1_started.wait(timeout=2.0))
        cancel_ev.set()
        step1_release.set()
        worker.join(timeout=2.0)

        self.assertEqual(executed_steps, ["quantum"])

    async def test_3_second_request_blocked_while_first_worker_still_active(self):
        """Second request fails with BridgeUnavailableError (503) and never overlaps shared Orchestrator."""
        orch = _BlockingOrchestratorDouble(self.state_mgr, self.mem_mgr)
        orch.block_next = True
        orch.worker_release.clear()

        bridge = ARISBridge(orchestrator=orch, state_manager=self.state_mgr, request_timeout_seconds=0.1)
        try:
            with self.assertRaises(BridgeTimeoutError):
                await bridge.process_message("Slow turn", source="web", client_id="alice", session_id="alice:s1")

            self.assertTrue(bridge.active_worker_alive)
            self.assertTrue(orch.observed_interrupted_fn())

            # Second turn must be refused while first worker is still active
            with self.assertRaises(BridgeUnavailableError):
                await bridge.process_message("Fast turn", source="web", client_id="bob", session_id="bob:s1")

            self.assertEqual(orch.invocations, 1)
            self.assertEqual(orch.max_in_flight, 1)
        finally:
            orch.worker_release.set()
            await self._wait_until(lambda: not bridge.active_worker_alive)
            bridge.shutdown()

    async def test_4_callback_isolation_and_5_callback_restoration(self):
        """Timed-out turn cannot leak late chunks/TTS/state updates and callbacks restore cleanly."""
        orch = _BlockingOrchestratorDouble(self.state_mgr, self.mem_mgr)
        sentinel_stream = lambda *_a, **_kw: None  # noqa: E731
        sentinel_tts = lambda *_a, **_kw: None  # noqa: E731
        orch.stream_text_callback = sentinel_stream
        orch.tts_enqueue_callback = sentinel_tts
        orch.block_next = True
        orch.emit_late_after_release = True
        orch.worker_release.clear()

        state_events = []

        async def _on_state(state: str, expr: str, msg: str | None) -> None:
            state_events.append((state, expr, msg))

        bridge = ARISBridge(
            orchestrator=orch,
            state_manager=self.state_mgr,
            request_timeout_seconds=0.1,
            on_state_change=_on_state,
        )
        try:
            with self.assertRaises(BridgeTimeoutError):
                await bridge.process_message("Stale prompt", source="web", client_id="alice", session_id="alice:s1")

            # Mark length right after timeout ERROR transition is recorded
            await asyncio.sleep(0.02)
            count_at_timeout = len(state_events)

            # Release worker so it tries to emit late stream chunk, TTS, and SPEAKING state
            orch.worker_release.set()
            self.assertTrue(orch.late_callbacks_done.wait(timeout=2.0))
            await self._wait_until(lambda: not bridge.active_worker_alive)
            await asyncio.sleep(0.02)

            # Late SPEAKING state update from cancelled worker thread must be suppressed
            late_events = state_events[count_at_timeout:]
            self.assertFalse(any(ev[0] == "SPEAKING" for ev in late_events), f"Leaked late state: {late_events}")

            # Original sentinel callbacks must be restored cleanly
            self.assertIs(orch.stream_text_callback, sentinel_stream)
            self.assertIs(orch.tts_enqueue_callback, sentinel_tts)

            # Next request must NOT contain any stale text from previous timed-out run
            res = await bridge.process_message("Fresh prompt", source="web", client_id="bob", session_id="bob:s1")
            self.assertEqual(res.response, "OK[bob] Fresh prompt")
            self.assertNotIn("Early(", res.response)
            self.assertNotIn("LATE_STALE_TEXT", res.response)
            self.assertIs(orch.stream_text_callback, sentinel_stream)
            self.assertIs(orch.tts_enqueue_callback, sentinel_tts)
        finally:
            orch.worker_release.set()
            bridge.shutdown()

    async def test_6_concurrent_requests_different_clients_serialize_safely(self):
        """Concurrent requests from two clients serialize safely with isolated responses & sessions."""
        orch = _BlockingOrchestratorDouble(self.state_mgr, self.mem_mgr)
        orch.block_next = True
        orch.worker_release.clear()

        bridge = ARISBridge(orchestrator=orch, state_manager=self.state_mgr, request_timeout_seconds=2.0)
        try:
            task_a = asyncio.create_task(
                bridge.process_message("Hello from Alice", source="web", client_id="alice", session_id="alice:main")
            )
            await self._wait_until(lambda: orch.worker_entered.is_set())

            task_b = asyncio.create_task(
                bridge.process_message("Hello from Bob", source="web", client_id="bob", session_id="bob:main")
            )
            await asyncio.sleep(0.02)
            # Release Alice's worker while Bob is queued on _lock within timeout
            orch.worker_release.set()

            res_a, res_b = await asyncio.gather(task_a, task_b)
            self.assertEqual(res_a.response, "Early(alice:Hello from Alice) OK[alice] Hello from Alice")
            self.assertEqual(res_b.response, "OK[bob] Hello from Bob")
            self.assertEqual(orch.max_in_flight, 1)

            hist_a = await bridge.get_session_history("alice:main", client_id="alice")
            hist_b = await bridge.get_session_history("bob:main", client_id="bob")
            self.assertEqual([t["assistant_message"] for t in hist_a], ["OK[alice] Hello from Alice"])
            self.assertEqual([t["assistant_message"] for t in hist_b], ["OK[bob] Hello from Bob"])
        finally:
            orch.worker_release.set()
            bridge.shutdown()

    async def test_7_worker_completion_and_clean_recovery(self):
        """After timed-out worker completes, normal processing recovers immediately."""
        orch = _BlockingOrchestratorDouble(self.state_mgr, self.mem_mgr)
        orch.block_next = True
        orch.worker_release.clear()

        bridge = ARISBridge(orchestrator=orch, state_manager=self.state_mgr, request_timeout_seconds=0.1)
        try:
            with self.assertRaises(BridgeTimeoutError):
                await bridge.process_message("Slow", source="web", client_id="alice", session_id="alice:rec")

            self.assertTrue(bridge.is_busy)
            orch.worker_release.set()
            await self._wait_until(lambda: not bridge.active_worker_alive)
            self.assertFalse(bridge.is_busy)
            self.assertEqual(bridge.abandoned_worker_count, 0)

            res = await bridge.process_message("Recovered", source="web", client_id="alice", session_id="alice:rec")
            self.assertEqual(res.status, "success")
            self.assertEqual(res.response, "OK[alice] Recovered")
        finally:
            orch.worker_release.set()
            bridge.shutdown()

    async def test_8_bounded_abandoned_worker_tracking(self):
        """Abandoned worker tracking is bounded, pruned on exit, and enforces max_abandoned_workers."""
        orch = _BlockingOrchestratorDouble(self.state_mgr, self.mem_mgr)
        orch.block_next = True
        orch.worker_release.clear()

        bridge = ARISBridge(
            orchestrator=orch,
            state_manager=self.state_mgr,
            request_timeout_seconds=0.08,
            max_abandoned_workers=1,
        )
        try:
            with self.assertRaises(BridgeTimeoutError):
                await bridge.process_message("Hang 1", source="web", client_id="alice", session_id="alice:cap")

            self.assertEqual(bridge.abandoned_worker_count, 1)

            # While still occupied / at abandoned limit, further attempts must fail without spawning threads
            for _ in range(3):
                with self.assertRaises(BridgeUnavailableError):
                    await bridge.process_message("Hang 2", source="web", client_id="alice", session_id="alice:cap")
            self.assertEqual(orch.invocations, 1)
            self.assertEqual(bridge.abandoned_worker_count, 1)

            # Also verify capacity guard directly if active_turn were clear while abandoned threads remain alive
            hold_alive = threading.Event()
            dummy_thread = threading.Thread(target=hold_alive.wait, kwargs={"timeout": 5.0}, daemon=True)
            dummy_thread.start()
            with bridge._worker_state_lock:
                bridge._abandoned_workers.append(dummy_thread)

            orch.worker_release.set()
            await self._wait_until(lambda: orch.in_flight == 0)
            # Even with active_turn finished, live abandoned dummy_thread fills cap=1 -> 503
            with self.assertRaises(BridgeUnavailableError):
                await bridge.process_message("Blocked by cap", source="web", client_id="alice", session_id="alice:cap")

            # Once dummy_thread exits, dead thread prunes automatically and recovery succeeds
            hold_alive.set()
            dummy_thread.join(timeout=2.0)
            self.assertEqual(bridge.abandoned_worker_count, 0)
            ok = await bridge.process_message("After prune", source="web", client_id="alice", session_id="alice:cap")
            self.assertEqual(ok.response, "OK[alice] After prune")
        finally:
            orch.worker_release.set()
            bridge.shutdown()

    async def test_9_asyncio_cancellation_and_http_status_flow(self):
        """Asyncio task cancellation tracks worker safely; REST endpoints return 504 -> 503 -> 200 cleanly."""
        orch = _BlockingOrchestratorDouble(self.state_mgr, self.mem_mgr)
        bridge = ARISBridge(orchestrator=orch, state_manager=self.state_mgr, request_timeout_seconds=0.12)

        # Part A: Coroutine cancellation via Task.cancel()
        orch.block_next = True
        orch.worker_release.clear()
        task = asyncio.create_task(
            bridge.process_message("Cancel me", source="web", client_id="alice", session_id="alice:cancel")
        )
        await self._wait_until(lambda: orch.worker_entered.is_set())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertTrue(orch.observed_interrupted_fn())
        self.assertTrue(bridge.active_worker_alive)
        self.assertFalse(bridge._lock.locked())

        orch.worker_release.set()
        await self._wait_until(lambda: not bridge.active_worker_alive)

        # Part B: Full FastAPI + Uvicorn HTTP REST 504 -> 503 -> 200 flow
        orch.worker_entered.clear()
        orch.block_next = True
        orch.worker_release.clear()

        port = _pick_free_port()
        cfg = BackendConfig(
            host="127.0.0.1",
            port=port,
            log_level="WARNING",
            client_keys=json.dumps({"s5-key": {"client_id": "web-s5", "client_type": "web"}}),
        )
        app = create_app(config=cfg, bridge=bridge, auto_initialize_bridge=False)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        server_task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)

        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
                hdr = {"X-ARIS-API-Key": "s5-key"}
                # 1. Slow request times out -> 504
                r1 = await client.post("/api/chat", headers=hdr, json={"message": "Slow HTTP", "source": "web"})
                self.assertEqual(r1.status_code, 504)

                # 2. Second request while worker still blocked -> 503
                r2 = await client.post("/api/chat", headers=hdr, json={"message": "Too soon", "source": "web"})
                self.assertEqual(r2.status_code, 503)

                # /api/status accurately reflects agent busy state without throwing
                st = await client.get("/api/status", headers=hdr)
                self.assertEqual(st.status_code, 200)
                self.assertTrue(st.json()["aris_agent"]["busy"])

                # 3. Release blocked worker -> recovery to HTTP 200
                orch.worker_release.set()
                await self._wait_until(lambda: not bridge.active_worker_alive)

                r3 = await client.post("/api/chat", headers=hdr, json={"message": "Hello again", "source": "web"})
                self.assertEqual(r3.status_code, 200)
                self.assertEqual(r3.json()["response"], "OK[web-s5] Hello again")
        finally:
            orch.worker_release.set()
            server.should_exit = True
            await server_task
            bridge.shutdown()


if __name__ == "__main__":
    unittest.main()
