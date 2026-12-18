"""Bridge adapter connecting the ARIS Phase 1 backend to the existing ARIS agent."""

import asyncio
from dataclasses import dataclass, field
import inspect
import json
import logging
import os
from pathlib import Path
import socket
import threading
import time
from typing import Any, Awaitable, Callable, Dict, Iterable, Optional, Tuple

from agents.media_agent import MediaAgent
from api.adapters import ReplyAccumulator
from tools.media_player import MediaPlayerInterface, MediaState
from backend.expression_manager import Expression, ExpressionManager, SystemState
from core.intent_router import Intent, IntentRouter
from core.llm_manager import DEFAULT_OLLAMA_OPTIONS, LLMManager
from core.orchestrator import Orchestrator
from core.state_manager import BotStates, SilentSoundManager, StateManager
from core.tool_security import ToolSecurityError, validate_tool_arguments
from memory.memory_interface import SessionNotFoundError, SessionOwnershipError
from memory.memory_manager import MemoryManager, authorize_session
from memory.sqlite_memory import SQLiteMemoryStore


logger = logging.getLogger("aris.backend.bridge")

DEFAULT_SYSTEM_PROMPT = (
    "You are ARIS (Artificial Responsive Intelligence System), an offline-first multimodal AI assistant. "
    "Personality: Helpful, intelligent, concise, responsive. Style: Clear and direct. Short sentences. "
    "Friendly and proactive. If no tool is needed, reply normally."
)


class BridgeError(Exception):
    """Base error raised when ARIS agent processing fails."""


class BridgeTimeoutError(BridgeError):
    """Raised when ARIS agent processing exceeds the configured timeout."""


class BridgeUnavailableError(BridgeError):
    """Raised when the ARIS agent has not been initialized."""


class BridgeForbiddenError(BridgeError):
    """Raised when a client violates session ownership boundaries."""


class BridgeNotFoundError(BridgeError):
    """Raised when referencing an unregistered conversation session."""


@dataclass(frozen=True)
class BridgeResponse:
    """Structured result returned after routing a message through ARIS Orchestrator."""

    status: str
    user_message: str
    response: str
    state: str
    expression: str
    session_id: str
    conversation_id: Optional[int]
    duration_ms: float
    error: Optional[str] = None


def load_aris_runtime_config(config_path: Path) -> Dict[str, Any]:
    """Load ARIS configuration from config.json with safe defaults."""
    cfg: Dict[str, Any] = {
        "text_model": "gemma3:1b",
        "vision_model": "moondream",
        "chat_memory": True,
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "system_prompt_extras": "",
    }
    if config_path and config_path.is_file():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception as exc:
            logger.warning("Failed to parse ARIS config at %s: %s", config_path, exc)

    prompt = str(cfg.get("system_prompt") or DEFAULT_SYSTEM_PROMPT)
    extras = str(cfg.get("system_prompt_extras") or "").strip()
    if extras:
        prompt = f"{prompt}\n\n{extras}"
    cfg["resolved_system_prompt"] = prompt
    return cfg


class _LazyMediaPlayer(MediaPlayerInterface):
    """Defer loading native LibVLC until first playback to save memory during idle/STT turns."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._player: Optional[MediaPlayerInterface] = None

    def _ensure_player(self) -> Optional[MediaPlayerInterface]:
        with self._lock:
            if self._player is None:
                from tools.media_player import SystemMediaPlayer

                self._player = SystemMediaPlayer()
            return self._player

    def play(self, source: str) -> bool:
        player = self._ensure_player()
        return player.play(source) if player is not None else False

    def pause(self) -> bool:
        return self._player.pause() if self._player is not None else False

    def resume(self) -> bool:
        return self._player.resume() if self._player is not None else False

    def stop(self) -> bool:
        return self._player.stop() if self._player is not None else True

    def is_playing(self) -> bool:
        return self._player.is_playing() if self._player is not None else False

    def get_state(self) -> MediaState:
        return self._player.get_state() if self._player is not None else MediaState.IDLE

    def get_current_source(self) -> Optional[str]:
        return self._player.get_current_source() if self._player is not None else None

    def release(self) -> None:
        with self._lock:
            if self._player is not None and hasattr(self._player, "release"):
                self._player.release()
                self._player = None


def _build_media_agent(runtime_cfg: Dict[str, Any]) -> Tuple[Optional[MediaAgent], Optional[MediaPlayerInterface]]:
    """Initialize MediaAgent and lazy SystemMediaPlayer from config.json when enabled."""
    if not bool(runtime_cfg.get("media_enabled", False)):
        return None, None
    try:
        media_source = str(runtime_cfg.get("media_source") or "mock").strip().lower()
        if media_source in ("online", "youtube"):
            from tools.media_resolver import YouTubeMediaResolver
            from tools.media_search import YouTubeMediaSearch

            search_backend = YouTubeMediaSearch()
            resolver_backend = YouTubeMediaResolver()
        else:
            from tools.media_search import MockMediaSearch

            search_backend = MockMediaSearch()
            resolver_backend = None

        player = _LazyMediaPlayer()
        agent = MediaAgent(
            media_search=search_backend,
            media_player=player,
            media_resolver=resolver_backend,
        )
        logger.info("MediaAgent initialized for backend (media_source=%s)", media_source)
        return agent, player
    except Exception as exc:
        logger.warning("MediaAgent initialization skipped/failed: %s", exc)
        return None, None


def _resolve_vision_num_gpu(runtime_cfg: Dict[str, Any]) -> Optional[int]:
    """Resolve and validate optional vision num_gpu override.

    Returns:
        None for Ollama automatic GPU allocation (default), or a validated integer >= -1
        (0 = CPU-only, -1 = all layers / auto, > 0 = explicit layer count).
    """
    raw_value: Any = os.environ.get("ARIS_VISION_NUM_GPU")
    source = "ARIS_VISION_NUM_GPU"
    if raw_value is None or str(raw_value).strip() == "":
        raw_value = runtime_cfg.get("vision_num_gpu")
        source = "config.vision_num_gpu"

    if raw_value is None:
        return None
    if isinstance(raw_value, bool):
        logger.warning("Invalid %s boolean value ignored; using Ollama automatic GPU allocation.", source)
        return None
    if isinstance(raw_value, str):
        stripped = raw_value.strip().lower()
        if not stripped or stripped == "auto":
            return None
        if not (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())):
            logger.warning("Invalid %s value %r ignored; using Ollama automatic GPU allocation.", source, raw_value)
            return None
        parsed = int(stripped)
    elif isinstance(raw_value, int):
        parsed = raw_value
    else:
        logger.warning("Invalid %s value type %s ignored; using Ollama automatic GPU allocation.", source, type(raw_value).__name__)
        return None

    if parsed < -1 or parsed > 1000:
        logger.warning("Out-of-range %s value %d ignored; using Ollama automatic GPU allocation.", source, parsed)
        return None
    return parsed


def _build_vision_agent(
    runtime_cfg: Dict[str, Any],
    vision_model_name: str,
    llm_opts: Dict[str, Any],
) -> Tuple[Optional[Any], Optional[Any]]:
    """Initialize VisionAgent (SystemCamera + OllamaVisionModel/Moondream + OCR)."""
    try:
        from agents.vision_agent import VisionAgent
        from core.ocr import TesseractOCR
        from core.vision_models import OllamaVisionModel
        from tools.camera import SystemCamera

        camera = SystemCamera(rotation=int(runtime_cfg.get("camera_rotation", 0) or 0))
        min_ram_override = None if os.environ.get("ARIS_VISION_MIN_RAM_MB") else 256.0
        vision_num_gpu = _resolve_vision_num_gpu(runtime_cfg)
        vision_opts = {
            **llm_opts,
            "keep_alive": "2m",
        }
        if vision_num_gpu is None:
            vision_opts.pop("num_gpu", None)
        else:
            vision_opts["num_gpu"] = vision_num_gpu

        vision_backend = OllamaVisionModel(
            model_name=vision_model_name,
            timeout=60.0,
            options=vision_opts,
            min_ram_mb=min_ram_override,
        )
        ocr_engine = TesseractOCR()
        agent = VisionAgent(camera=camera, vision_model=vision_backend, ocr=ocr_engine)
        logger.info(
            "VisionAgent initialized for backend (vision_model=%s, num_gpu=%s, keep_alive=%s, min_ram_mb=%.0f)",
            vision_model_name,
            "auto" if vision_num_gpu is None else vision_num_gpu,
            vision_opts.get("keep_alive"),
            vision_backend.min_ram_mb,
        )
        return agent, camera
    except Exception as exc:
        logger.warning("VisionAgent initialization skipped/failed: %s", exc)
        return None, None


@dataclass
class _TurnContext:
    """Tracks lifecycle, cooperative cancellation, and worker ownership for one turn."""

    turn_id: int
    client_id: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
    thread: Optional[threading.Thread] = None
    abandoned: bool = False


class ARISBridge:
    """Adapter connecting FastAPI REST/WebSocket handlers to existing ARIS Orchestrator."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        expression_manager: Optional[ExpressionManager] = None,
        request_timeout_seconds: float = 60.0,
        orchestrator: Optional[Orchestrator] = None,
        state_manager: Optional[StateManager] = None,
        on_state_change: Optional[Callable[[str, str, Optional[str]], Awaitable[None]]] = None,
        max_abandoned_workers: int = 4,
    ) -> None:
        self._config_path = config_path or (Path(__file__).resolve().parent.parent / "config.json")
        self._expression_manager = expression_manager or ExpressionManager()
        self._request_timeout = request_timeout_seconds
        self._on_state_change = on_state_change

        self._orchestrator: Optional[Orchestrator] = orchestrator
        self._state_manager: Optional[StateManager] = state_manager
        self._media_agent: Optional[MediaAgent] = getattr(orchestrator, "media_agent", None) if orchestrator else None
        self._media_player: Optional[Any] = getattr(self._media_agent, "media_player", None) if self._media_agent else None
        self._vision_agent: Optional[Any] = getattr(orchestrator, "vision_agent", None) if orchestrator else None
        self._camera: Optional[Any] = getattr(self._vision_agent, "camera", None) if self._vision_agent else None
        self._owns_vision_model: bool = False
        self._shutdown_lock = threading.Lock()
        self._runtime_cfg: Dict[str, Any] = {}
        self._initialized = orchestrator is not None
        self._lock = asyncio.Lock()
        self._worker_state_lock = threading.Lock()
        self._active_turn: Optional[_TurnContext] = None
        self._abandoned_workers: list[threading.Thread] = []
        self._cancelled_worker_idents: set[int] = set()
        self._max_abandoned_workers = max(1, int(max_abandoned_workers))
        self._turn_seq = 0
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._listener_registered = False
        self._suppress_state_listener = False
        self._pending_state_tasks: set[asyncio.Task] = set()
        self._media_owner_lock = threading.RLock()
        self._media_owner_client_id: Optional[str] = None

        if self._state_manager is not None:
            self._register_state_listener()

    def _prune_abandoned_workers_locked(self) -> list[threading.Thread]:
        """Prune exited abandoned threads; caller must hold _worker_state_lock."""
        self._abandoned_workers = [t for t in self._abandoned_workers if t.is_alive()]
        return self._abandoned_workers

    @property
    def active_worker_alive(self) -> bool:
        """Return True while an active or recently timed-out worker thread is still executing."""
        with self._worker_state_lock:
            turn = self._active_turn
            return turn is not None and not turn.done_event.is_set()

    @property
    def abandoned_worker_count(self) -> int:
        """Return current number of live abandoned worker threads."""
        with self._worker_state_lock:
            return len(self._prune_abandoned_workers_locked())

    @property
    def is_busy(self) -> bool:
        """Return True when the bridge lock is held or a worker thread is still running."""
        return self._lock.locked() or self.active_worker_alive

    def set_state_change_callback(
        self,
        callback: Optional[Callable[[str, str, Optional[str]], Awaitable[None]]],
    ) -> None:
        """Register async callback invoked whenever ARIS transitions interaction state."""
        self._on_state_change = callback

    def _register_state_listener(self) -> None:
        if self._state_manager is not None and not self._listener_registered:
            self._state_manager.register_listener(self._handle_state_transition)
            self._listener_registered = True

    def _handle_state_transition(
        self,
        raw_state: str,
        status_message: str,
        cam_path: Optional[str],
    ) -> None:
        """Bridge synchronous StateManager listener callbacks onto the async event loop."""
        if self._suppress_state_listener:
            return
        with self._worker_state_lock:
            current_ident = threading.get_ident()
            if current_ident in self._cancelled_worker_idents:
                return
            active = self._active_turn
            if (
                active is not None
                and active.cancel_event.is_set()
                and active.thread is not None
                and threading.current_thread() is active.thread
            ):
                return
        snapshot = self._expression_manager.update(raw_state)
        cb = self._on_state_change
        loop = self._loop
        if cb is None or loop is None or loop.is_closed():
            return

        async def _dispatch() -> None:
            try:
                await cb(snapshot.state.value, snapshot.expression.value, status_message)
            except Exception as exc:
                logger.warning("Async state callback failed: %s", exc)

        def _schedule() -> None:
            task = loop.create_task(_dispatch())
            self._pending_state_tasks.add(task)
            task.add_done_callback(self._pending_state_tasks.discard)

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None

        if running is loop:
            _schedule()
        else:
            loop.call_soon_threadsafe(_schedule)

    async def _flush_state_callbacks(self) -> None:
        """Wait for queued state_update tasks scheduled from the worker thread."""
        await asyncio.sleep(0)
        while self._pending_state_tasks:
            pending = list(self._pending_state_tasks)
            await asyncio.gather(*pending, return_exceptions=True)

    def initialize(self) -> None:
        """Initialize headless ARIS components reusing existing classes without GUI/audio hardware."""
        if self._initialized and self._orchestrator is not None:
            if self._state_manager is None:
                self._state_manager = self._orchestrator.state_manager
            self._register_state_listener()
            return

        logger.info("Initializing ARIS headless agent components from %s", self._config_path)
        self._runtime_cfg = load_aris_runtime_config(self._config_path)

        sound_mgr = SilentSoundManager()
        self._state_manager = StateManager(sound_manager=sound_mgr)
        self._register_state_listener()

        llm_opts = {**DEFAULT_OLLAMA_OPTIONS, "keep_alive": -1}
        llm_mgr = LLMManager(
            text_model=str(self._runtime_cfg.get("text_model") or "gemma3:1b"),
            vision_model=str(self._runtime_cfg.get("vision_model") or "moondream"),
            options=llm_opts,
        )
        intent_router = IntentRouter(llm_manager=llm_mgr)

        memory_store = SQLiteMemoryStore()
        memory_mgr = MemoryManager(store=memory_store)
        self._media_agent, self._media_player = _build_media_agent(self._runtime_cfg)
        self._vision_agent, self._camera = _build_vision_agent(
            self._runtime_cfg,
            vision_model_name=llm_mgr.vision_model,
            llm_opts=llm_opts,
        )
        self._owns_vision_model = self._vision_agent is not None

        self._orchestrator = Orchestrator(
            state_manager=self._state_manager,
            llm_manager=llm_mgr,
            system_prompt=self._runtime_cfg["resolved_system_prompt"],
            intent_router=intent_router,
            vision_agent=self._vision_agent,
            media_agent=self._media_agent,
            memory_manager=memory_mgr,
            chat_memory=bool(self._runtime_cfg.get("chat_memory", True)),
            stream_text_callback=None,
            tts_enqueue_callback=None,
        )
        self._state_manager.set_state(BotStates.IDLE, "ARIS backend ready.")
        self._initialized = True
        logger.info(
            "ARIS agent initialized (text_model=%s, vision_model=%s, chat_memory=%s, media_enabled=%s, vision_enabled=%s)",
            llm_mgr.text_model,
            llm_mgr.vision_model,
            self._orchestrator.chat_memory,
            self._media_agent is not None,
            self._vision_agent is not None,
        )

    def shutdown(self) -> None:
        """Signal any active worker to cancel, wait briefly, then close ARIS components."""
        with self._shutdown_lock:
            with self._worker_state_lock:
                active = self._active_turn
                if active is not None:
                    active.cancel_event.set()
                    if active.thread is not None and active.thread.ident is not None:
                        self._cancelled_worker_idents.add(active.thread.ident)
            if active is not None and not active.done_event.is_set():
                active.done_event.wait(timeout=2.0)

            active_still_running = active is not None and not active.done_event.is_set()

            if self._state_manager is not None and self._listener_registered:
                try:
                    self._state_manager.unregister_listener(self._handle_state_transition)
                except Exception:
                    pass
                self._listener_registered = False

            if self._media_player is not None:
                try:
                    if hasattr(self._media_player, "release"):
                        self._media_player.release()
                    elif hasattr(self._media_player, "stop"):
                        self._media_player.stop()
                except Exception as exc:
                    logger.warning("Error releasing media player: %s", exc)
                self._media_player = None
                self._media_agent = None
            with self._media_owner_lock:
                self._media_owner_client_id = None

            if self._owns_vision_model and self._vision_agent is not None:
                vision_model = getattr(self._vision_agent, "vision_model", None)
                if active_still_running:
                    logger.warning("Skipping vision model unload during shutdown: active worker is still running.")
                elif vision_model is not None and hasattr(vision_model, "unload"):
                    try:
                        vision_model.unload(timeout=2.0, closing=True)
                    except Exception as exc:
                        logger.warning("Error unloading vision model: %s", exc)
                self._owns_vision_model = False

            if self._camera is not None:
                try:
                    if hasattr(self._camera, "release"):
                        self._camera.release()
                except Exception as exc:
                    logger.warning("Error releasing camera: %s", exc)
                self._camera = None
                self._vision_agent = None

            if self._orchestrator is not None and hasattr(self._orchestrator, "close"):
                try:
                    self._orchestrator.close()
                    logger.info("ARIS orchestrator closed cleanly.")
                except Exception as exc:
                    logger.warning("Error closing ARIS orchestrator: %s", exc)

            self._initialized = False

    async def process_message(
        self,
        message: str,
        source: str = "web",
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
        img_path: Optional[str] = None,
        client_scopes: Optional[Iterable[str]] = None,
    ) -> BridgeResponse:
        """Forward a user message to the existing ARIS Orchestrator and return structured output."""
        if not self._initialized or self._orchestrator is None:
            raise BridgeUnavailableError("ARIS agent is not initialized.")

        clean_message = (message or "").strip()
        if not clean_message:
            raise BridgeError("Message cannot be empty.")

        clean_source = (source or "web").strip().lower() or "web"
        resolved_client_id = (client_id or "").strip() or f"{clean_source}_client"
        if resolved_client_id == "legacy":
            raise BridgeForbiddenError("Access denied: reserved 'legacy' client namespace cannot be used.")
        resolved_session_id = (session_id or "").strip() or f"{resolved_client_id}:default"
        resolved_client_type = "esp32_s3" if "esp32" in clean_source or "device" in clean_source else clean_source

        loop = asyncio.get_running_loop()
        self._loop = loop
        start = time.perf_counter()

        try:
            await asyncio.wait_for(self._lock.acquire(), timeout=min(10.0, self._request_timeout))
        except asyncio.TimeoutError as exc:
            raise BridgeTimeoutError("ARIS agent is busy processing another request.") from exc

        try:
            orch = self._orchestrator
            mem_mgr = getattr(orch, "memory_manager", None)
            if mem_mgr is not None and hasattr(mem_mgr, "get_session"):
                try:
                    authorize_session(
                        mem_mgr,
                        session_id=resolved_session_id,
                        client_id=resolved_client_id,
                        client_type=resolved_client_type,
                        allow_create=True,
                    )
                except SessionOwnershipError as exc:
                    raise BridgeForbiddenError(str(exc)) from exc
                except ValueError as exc:
                    raise BridgeError(str(exc)) from exc

            if self._media_agent is not None:
                try:
                    pre_intent = orch.intent_router.classify(clean_message)
                    wants_media = pre_intent.intent == Intent.MEDIA_REQUEST
                    if not wants_media and getattr(orch, "planner_enabled", False) and getattr(orch, "planner", None):
                        try:
                            cand = (
                                orch.planner.decompose(clean_message)
                                if hasattr(orch.planner, "decompose")
                                else None
                            )
                            if cand and any(getattr(s, "step_type", None) == "play_media" for s in cand.steps):
                                wants_media = True
                        except Exception:
                            pass
                    if wants_media:
                        with self._media_owner_lock:
                            curr_state, _ = self._read_raw_media_state()
                            owner = self._media_owner_client_id
                            if owner is not None and owner != resolved_client_id and curr_state in ("PLAYING", "PAUSED"):
                                raise BridgeForbiddenError(
                                    "Access denied: active media playback belongs to another client."
                                )
                except BridgeForbiddenError:
                    raise
                except Exception:
                    pass

            state_mgr = self._state_manager or orch.state_manager
            if self._state_manager is None:
                self._state_manager = state_mgr
                self._register_state_listener()

            with self._worker_state_lock:
                alive_abandoned = self._prune_abandoned_workers_locked()
                if self._active_turn is not None:
                    if self._active_turn.done_event.is_set():
                        self._active_turn = None
                    else:
                        raise BridgeUnavailableError(
                            "ARIS agent is still finishing a previous timed-out turn. Please retry shortly."
                        )
                if len(alive_abandoned) >= self._max_abandoned_workers:
                    raise BridgeUnavailableError(
                        "ARIS agent worker limit reached while waiting for timed-out background turns."
                    )

                self._turn_seq += 1
                turn = _TurnContext(
                    turn_id=self._turn_seq,
                    client_id=resolved_client_id,
                )
                self._active_turn = turn

            done_future: asyncio.Future[Tuple[Optional[str], Optional[BaseException]]] = loop.create_future()

            def _resolve_future(result_reply: Optional[str], result_err: Optional[BaseException]) -> None:
                if not done_future.done():
                    done_future.set_result((result_reply, result_err))

            def _mark_turn_abandoned() -> None:
                turn.cancel_event.set()
                turn.abandoned = True
                with self._worker_state_lock:
                    if turn.thread is not None:
                        if turn.thread.ident is not None:
                            self._cancelled_worker_idents.add(turn.thread.ident)
                        if turn.thread.is_alive() and turn.thread not in self._abandoned_workers:
                            self._abandoned_workers.append(turn.thread)
                    self._prune_abandoned_workers_locked()

            def _run_turn() -> None:
                accumulator = ReplyAccumulator()
                old_stream = orch.stream_text_callback
                old_tts = orch.tts_enqueue_callback
                thread_ident = threading.get_ident()

                if turn.cancel_event.is_set():
                    with self._worker_state_lock:
                        self._cancelled_worker_idents.add(thread_ident)

                def _scoped_stream_cb(chunk: str, newline: bool = False, *args: Any, **kwargs: Any) -> None:
                    if turn.cancel_event.is_set():
                        return
                    accumulator.on_text_chunk(chunk, newline=newline, *args, **kwargs)

                def _scoped_tts_cb(sentence: str) -> None:
                    if turn.cancel_event.is_set():
                        return
                    accumulator.on_tts_enqueue(sentence)

                orch.stream_text_callback = _scoped_stream_cb
                orch.tts_enqueue_callback = _scoped_tts_cb

                result_reply: Optional[str] = None
                result_err: Optional[BaseException] = None
                try:
                    req_kwargs: Dict[str, Any] = {
                        "img_path": img_path,
                        "session_id": resolved_session_id,
                        "client_id": resolved_client_id,
                        "client_type": resolved_client_type,
                    }
                    try:
                        params = inspect.signature(orch.handle_request).parameters
                        accepts_kwargs = any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                        )
                        if "client_scopes" in params or accepts_kwargs:
                            req_kwargs["client_scopes"] = (
                                frozenset(client_scopes) if client_scopes is not None else None
                            )
                        if "is_interrupted_func" in params or accepts_kwargs:
                            req_kwargs["is_interrupted_func"] = turn.cancel_event.is_set
                    except (TypeError, ValueError):
                        pass

                    if turn.cancel_event.is_set():
                        raise BridgeTimeoutError("ARIS turn was cancelled before execution.")

                    orch.handle_request(
                        clean_message,
                        **req_kwargs,
                    )
                    if not turn.cancel_event.is_set():
                        reply = accumulator.get_reply()
                        if reply.startswith("ARIS: "):
                            reply = reply[6:].strip()
                        result_reply = reply
                except BaseException as exc:
                    result_err = exc
                finally:
                    with self._worker_state_lock:
                        if orch.stream_text_callback is _scoped_stream_cb:
                            orch.stream_text_callback = old_stream
                        if orch.tts_enqueue_callback is _scoped_tts_cb:
                            orch.tts_enqueue_callback = old_tts
                        self._cancelled_worker_idents.discard(thread_ident)
                        if self._active_turn is turn:
                            self._active_turn = None
                        self._prune_abandoned_workers_locked()
                        turn.done_event.set()
                    if not loop.is_closed():
                        try:
                            loop.call_soon_threadsafe(_resolve_future, result_reply, result_err)
                        except RuntimeError:
                            pass

            worker = threading.Thread(
                target=_run_turn,
                name=f"aris-turn-{turn.turn_id}",
                daemon=True,
            )
            with self._worker_state_lock:
                turn.thread = worker
            worker.start()

            try:
                reply_text, worker_err = await asyncio.wait_for(
                    done_future,
                    timeout=self._request_timeout,
                )
            except asyncio.TimeoutError as exc:
                _mark_turn_abandoned()
                state_mgr.set_state(BotStates.ERROR, "Request timed out.")
                raise BridgeTimeoutError(
                    f"ARIS processing timed out after {self._request_timeout:.1f}s."
                ) from exc
            except asyncio.CancelledError:
                _mark_turn_abandoned()
                raise

            if worker_err is not None:
                if isinstance(worker_err, BridgeForbiddenError):
                    raise worker_err
                if isinstance(worker_err, SessionOwnershipError):
                    raise BridgeForbiddenError(str(worker_err)) from worker_err
                if isinstance(worker_err, BridgeError):
                    raise worker_err
                state_mgr.set_state(BotStates.ERROR, "Processing failed.")
                logger.exception("ARIS Orchestrator raised an error while handling message.", exc_info=worker_err)
                raise BridgeError(f"ARIS processing failed: {worker_err}") from worker_err

            reply_text = reply_text or ""

            await self._flush_state_callbacks()

            if self._media_agent is not None:
                with self._media_owner_lock:
                    after_state, after_track = self._read_raw_media_state()
                    if after_state in ("PLAYING", "PAUSED") or (after_track is not None and after_state not in ("IDLE", "STOPPED")):
                        if self._media_owner_client_id is None or self._media_owner_client_id == resolved_client_id:
                            self._media_owner_client_id = resolved_client_id
                    elif self._media_owner_client_id == resolved_client_id and after_state in ("IDLE", "STOPPED"):
                        self._media_owner_client_id = None

            raw_state, _ = state_mgr.get_state()
            final_sys_state = ExpressionManager.normalize_state(raw_state)
            had_error = final_sys_state == SystemState.ERROR

            if not had_error:
                self._suppress_state_listener = True
                try:
                    state_mgr.set_state(BotStates.IDLE, "Ready")
                finally:
                    self._suppress_state_listener = False

            snapshot = self._expression_manager.update(
                state=SystemState.IDLE if not had_error else SystemState.ERROR,
                response_text=reply_text,
                context={"error": had_error},
            )

            conversation_id = self._latest_turn_id(resolved_session_id, client_id=resolved_client_id)
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            logger.info(
                "Message processed: source=%s session_id=%s state=%s expression=%s duration_ms=%.2f",
                clean_source,
                resolved_session_id,
                snapshot.state.value,
                snapshot.expression.value,
                duration_ms,
            )

            return BridgeResponse(
                status="success" if not had_error else "error",
                user_message=clean_message,
                response=reply_text,
                state=snapshot.state.value,
                expression=snapshot.expression.value,
                session_id=resolved_session_id,
                conversation_id=conversation_id,
                duration_ms=duration_ms,
            )
        finally:
            self._lock.release()

    def _latest_turn_id(self, session_id: str, client_id: Optional[str] = None) -> Optional[int]:
        """Fetch latest persisted ConversationTurn ID from MemoryManager if supported."""
        if self._orchestrator is None:
            return None
        mem_mgr = getattr(self._orchestrator, "memory_manager", None)
        if mem_mgr is None or not hasattr(mem_mgr, "get_recent_conversation"):
            return None
        try:
            if client_id is not None:
                turns = mem_mgr.get_recent_conversation(limit=1, session_id=session_id, client_id=client_id)
            else:
                turns = mem_mgr.get_recent_conversation(limit=1, session_id=session_id)
            if turns:
                return getattr(turns[-1], "id", None)
        except Exception as exc:
            logger.debug("Could not retrieve latest turn ID: %s", exc)
        return None

    async def get_session_history(
        self,
        session_id: str,
        client_id: str,
        limit: int = 50,
    ) -> list[Dict[str, Any]]:
        """Retrieve conversation history only after verifying session ownership."""
        if not self._initialized or self._orchestrator is None:
            raise BridgeUnavailableError("ARIS agent is not initialized.")
        mem_mgr = getattr(self._orchestrator, "memory_manager", None)
        if mem_mgr is None:
            raise BridgeUnavailableError("Conversation memory storage is not available.")

        def _fetch():
            authorize_session(
                mem_mgr,
                session_id=session_id,
                client_id=client_id,
                allow_create=False,
            )
            turns = mem_mgr.get_recent_conversation(limit=limit, session_id=session_id, client_id=client_id)
            return [t.to_dict() for t in turns]

        try:
            return await asyncio.to_thread(_fetch)
        except SessionOwnershipError as exc:
            raise BridgeForbiddenError(str(exc)) from exc
        except SessionNotFoundError as exc:
            raise BridgeNotFoundError(str(exc)) from exc
        except ValueError as exc:
            raise BridgeError(str(exc)) from exc

    async def clear_session_history(self, session_id: str, client_id: str) -> int:
        """Clear conversation history only after verifying session ownership."""
        if not self._initialized or self._orchestrator is None:
            raise BridgeUnavailableError("ARIS agent is not initialized.")
        mem_mgr = getattr(self._orchestrator, "memory_manager", None)
        if mem_mgr is None:
            raise BridgeUnavailableError("Conversation memory storage is not available.")

        def _clear() -> int:
            authorize_session(
                mem_mgr,
                session_id=session_id,
                client_id=client_id,
                allow_create=False,
            )
            return int(mem_mgr.clear_conversation(session_id=session_id, client_id=client_id))

        try:
            return await asyncio.to_thread(_clear)
        except SessionOwnershipError as exc:
            raise BridgeForbiddenError(str(exc)) from exc
        except SessionNotFoundError as exc:
            raise BridgeNotFoundError(str(exc)) from exc
        except ValueError as exc:
            raise BridgeError(str(exc)) from exc

    @staticmethod
    def _probe_ollama(host: str = "127.0.0.1", port: int = 11434) -> bool:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.3)
                return sock.connect_ex((host, port)) == 0
        except Exception:
            return False

    def _read_raw_media_state(self) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Read current MediaAgent playback state and track metadata safely."""
        if self._media_agent is None:
            return "IDLE", None
        try:
            raw_state = self._media_agent.get_state()
            state_str = raw_state.value if hasattr(raw_state, "value") else str(raw_state)
        except Exception:
            state_str = "ERROR"

        track_data: Optional[Dict[str, Any]] = None
        try:
            track = self._media_agent.get_current_track()
            if track is not None:
                meta = track.metadata if isinstance(track.metadata, dict) else {}
                track_data = {
                    "title": track.title,
                    "artist_or_channel": track.artist_or_channel,
                    "duration": track.duration,
                    "thumbnail_url": track.thumbnail_url,
                    "source_type": track.source_type,
                    "webpage_url": meta.get("webpage_url"),
                }
        except Exception:
            track_data = None

        return state_str, track_data

    def get_media_owner_client_id(self) -> Optional[str]:
        """Return the client_id owning active media playback, or None when idle."""
        with self._media_owner_lock:
            state_str, track_data = self._read_raw_media_state()
            if state_str in ("IDLE", "STOPPED") and track_data is None:
                self._media_owner_client_id = None
            return self._media_owner_client_id

    def get_media_status(self, client_id: Optional[str] = None) -> Dict[str, Any]:
        """Return owner-scoped media playback state and track metadata without cross-client leaks."""
        if self._media_agent is None:
            return {"enabled": False, "state": "IDLE", "track": None}

        with self._media_owner_lock:
            state_str, track_data = self._read_raw_media_state()
            if state_str in ("IDLE", "STOPPED") and track_data is None:
                self._media_owner_client_id = None

            owner = self._media_owner_client_id
            req_cid = (client_id or "").strip() or None
            if owner is not None and (req_cid is None or req_cid != owner):
                # Do not disclose another client's active track or playback activity
                return {
                    "enabled": True,
                    "state": "IDLE",
                    "track": None,
                }

        return {
            "enabled": True,
            "state": state_str,
            "track": track_data,
        }

    async def control_media(
        self,
        action: str,
        query: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute an owner-verified media playback or transport action."""
        if self._media_agent is None:
            raise BridgeUnavailableError("Media playback is not enabled on this backend.")

        clean_cid = (client_id or "").strip() or None
        if clean_cid is None:
            raise BridgeForbiddenError("Authenticated client identity is required for media control.")

        clean_action = (action or "").strip().lower()
        clean_query = (query or "").strip()
        if clean_action not in ("play", "pause", "resume", "stop"):
            raise BridgeError(f"Unsupported media action '{clean_action}'.")

        if clean_action == "play":
            if not clean_query:
                raise BridgeError("A song title or search query is required to play music.")
            try:
                validated = validate_tool_arguments("play_media", {"query": clean_query})
                clean_query = validated["query"]
            except ToolSecurityError as exc:
                raise BridgeError(str(exc)) from exc

        with self._media_owner_lock:
            curr_state, _ = self._read_raw_media_state()
            owner = self._media_owner_client_id
            if curr_state in ("IDLE", "STOPPED") and _ is None:
                self._media_owner_client_id = None
                owner = None
            if owner is not None and owner != clean_cid and curr_state in ("PLAYING", "PAUSED"):
                raise BridgeForbiddenError(
                    "Access denied: active media playback belongs to another client."
                )

        if clean_action == "play":
            resp = await asyncio.to_thread(self._media_agent.play_query, clean_query)
            with self._media_owner_lock:
                after_state, _ = self._read_raw_media_state()
                if bool(getattr(resp, "success", False)) or after_state in ("PLAYING", "PAUSED"):
                    self._media_owner_client_id = clean_cid
        elif clean_action == "pause":
            resp = await asyncio.to_thread(self._media_agent.pause_playback)
        elif clean_action == "resume":
            resp = await asyncio.to_thread(self._media_agent.resume_playback)
        else:  # stop
            resp = await asyncio.to_thread(self._media_agent.stop_playback)
            with self._media_owner_lock:
                after_state, _ = self._read_raw_media_state()
                if after_state in ("IDLE", "STOPPED"):
                    self._media_owner_client_id = None

        return {
            "success": bool(getattr(resp, "success", False)),
            "message": str(getattr(resp, "message", "")),
            **self.get_media_status(client_id=clean_cid),
        }

    def get_agent_status(self, client_id: Optional[str] = None) -> Dict[str, Any]:
        """Return non-invasive ARIS agent status and caller-scoped media state."""
        orch = self._orchestrator
        llm_mgr = getattr(orch, "llm_manager", None) if orch else None
        mem_mgr = getattr(orch, "memory_manager", None) if orch else None
        snap = self._expression_manager.get_snapshot()
        media_status = self.get_media_status(client_id=client_id)

        return {
            "initialized": self._initialized and orch is not None,
            "busy": self.is_busy,
            "active_worker_alive": self.active_worker_alive,
            "abandoned_workers": self.abandoned_worker_count,
            "text_model": getattr(llm_mgr, "text_model", None),
            "vision_model": getattr(llm_mgr, "vision_model", None),
            "ollama_reachable": self._probe_ollama(),
            "memory_ready": mem_mgr is not None,
            "chat_memory_enabled": bool(getattr(orch, "chat_memory", False)) if orch else False,
            "media_enabled": media_status["enabled"],
            "media_state": media_status["state"],
            "vision_enabled": self._vision_agent is not None,
            "state": snap.state.value,
            "expression": snap.expression.value,
        }
