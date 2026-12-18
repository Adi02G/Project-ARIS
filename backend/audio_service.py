"""Headless audio transcription, Piper TTS synthesis, and bounded WAV caching."""

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import inspect
import logging
import secrets
import threading
import time
from typing import Optional

from agents.audio_agent import (
    AudioAgent,
    DEFAULT_PIPER_VOICE_MODEL,
    preload_piper_voice,
    resolve_piper_voice_model,
    shutdown_piper_pool,
    synthesize_wav,
    validate_piper_voice_model_input,
)


logger = logging.getLogger("aris.backend.audio")


class STTQueueFullError(RuntimeError):
    """Raised when the bounded STT transcription queue is full or shutting down."""


@dataclass(frozen=True)
class CachedAudio:
    """In-memory synthesized WAV payload bound to its originating owner and session."""

    audio_id: str
    wav_bytes: bytes
    sample_rate: int
    created_at: float
    owner_client_id: str = ""
    session_id: Optional[str] = None


class AudioCache:
    """Thread-safe bounded TTL cache for synthesized WAV files."""

    def __init__(self, max_items: int = 24, ttl_seconds: float = 300.0) -> None:
        self._max_items = max_items
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, CachedAudio]" = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, v in self._items.items() if (now - v.created_at) > self._ttl_seconds]
        for k in expired:
            self._items.pop(k, None)
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)

    def put(
        self,
        wav_bytes: bytes,
        sample_rate: int = 22050,
        owner_client_id: str = "",
        session_id: Optional[str] = None,
    ) -> CachedAudio:
        """Store WAV bytes under a cryptographically random ID bound to owner_client_id/session_id."""
        now = time.time()
        audio_id = secrets.token_urlsafe(24)
        item = CachedAudio(
            audio_id=audio_id,
            wav_bytes=wav_bytes,
            sample_rate=sample_rate,
            created_at=now,
            owner_client_id=(owner_client_id or "").strip(),
            session_id=(session_id or "").strip() or None,
        )
        with self._lock:
            self._prune_locked(now)
            self._items[audio_id] = item
        return item

    def get(self, audio_id: str) -> Optional[CachedAudio]:
        """Fetch a non-expired WAV entry by ID."""
        clean_id = audio_id.removesuffix(".wav").strip()
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            item = self._items.get(clean_id)
            if item is not None:
                self._items.move_to_end(clean_id)
            return item

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class AudioService:
    """Coordinates Faster-Whisper STT and Piper TTS headlessly via existing ARIS code."""

    def __init__(
        self,
        audio_agent: Optional[AudioAgent] = None,
        voice_model: str = DEFAULT_PIPER_VOICE_MODEL,
        cache: Optional[AudioCache] = None,
        max_queued_tts: int = 8,
        max_queued_stt: int = 8,
    ) -> None:
        self._audio_agent = audio_agent
        filename = validate_piper_voice_model_input(voice_model)
        self._voice_model = f"piper/{filename}"
        self._cache = cache or AudioCache()
        self._stt_lock = asyncio.Lock()
        self._stt_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aris-stt")
        self._stt_queue_lock = threading.Lock()
        self._stt_pending = 0
        self._stt_inflight = 0
        self._max_queued_stt = max(1, int(max_queued_stt))
        self._tts_lock = asyncio.Lock()
        self._tts_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aris-tts")
        self._tts_queue_lock = threading.Lock()
        self._tts_pending = 0
        self._max_queued_tts = max(1, int(max_queued_tts))
        self._closed = False
        self._shutdown_lock = threading.Lock()
        self._sample_rate: Optional[int] = None

    def initialize(self, preload_tts: bool = False, preload_stt: bool = False) -> None:
        resolve_piper_voice_model(self._voice_model)
        if self._audio_agent is None:
            self._audio_agent = AudioAgent(voice_model=self._voice_model)
        self._sample_rate = AudioAgent.get_voice_model_sample_rate(self._voice_model, default_rate=22050)
        if preload_tts:
            try:
                preload_piper_voice(self._voice_model)
            except Exception as exc:
                logger.warning("Persistent Piper preload skipped cleanly: %s", exc)
        if preload_stt and hasattr(self._audio_agent, "preload_whisper"):
            try:
                self._audio_agent.preload_whisper()
            except Exception as exc:
                logger.warning("Faster-Whisper preload failed; falling back to lazy init: %s", exc)
        logger.info(
            "AudioService ready (voice_model=%s, preload_tts=%s, preload_stt=%s)",
            self._voice_model,
            preload_tts,
            preload_stt,
        )

    def shutdown(self) -> None:
        """Stop accepting jobs, drain/cancel STT & TTS executors, unload Whisper, and release Piper."""
        with self._shutdown_lock:
            with self._stt_queue_lock:
                self._closed = True
            try:
                self._stt_executor.shutdown(wait=True, cancel_futures=True)
            except Exception as exc:
                logger.debug("STT executor shutdown warning: %s", exc)
            if self._audio_agent is not None and hasattr(self._audio_agent, "unload_whisper"):
                try:
                    self._audio_agent.unload_whisper(timeout=5.0, closing=True)
                except Exception as exc:
                    logger.warning("Faster-Whisper unload warning during shutdown: %s", exc)
            try:
                self._tts_executor.shutdown(wait=True, cancel_futures=True)
            except Exception as exc:
                logger.debug("TTS executor shutdown warning: %s", exc)
            shutdown_piper_pool()
            self._cache.clear()

    @property
    def cache(self) -> AudioCache:
        return self._cache

    @property
    def ready(self) -> bool:
        return self._audio_agent is not None

    @property
    def stt_pending_count(self) -> int:
        with self._stt_queue_lock:
            return self._stt_pending

    @property
    def stt_inflight_count(self) -> int:
        with self._stt_queue_lock:
            return self._stt_inflight

    @property
    def stt_max_queued(self) -> int:
        return self._max_queued_stt

    async def transcribe_file(
        self,
        file_path: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> str:
        """Transcribe a validated audio file on a dedicated bounded single-worker STT executor.

        Caller cancellation does NOT release worker/queue occupancy while native CTranslate2
        inference is still executing; queued jobs cancelled before starting are skipped safely.
        """
        if self._audio_agent is None:
            self.initialize()
        assert self._audio_agent is not None

        active_cancel = cancel_event or threading.Event()
        if active_cancel.is_set():
            return ""

        with self._stt_queue_lock:
            if self._closed or self._stt_pending >= self._max_queued_stt:
                logger.warning(
                    "STT transcription queue full/closed (%d/%d); rejecting request.",
                    self._stt_pending,
                    self._max_queued_stt,
                )
                raise STTQueueFullError("Speech transcription service is busy. Please retry shortly.")
            self._stt_pending += 1

        slot_released = threading.Event()
        entered_worker = threading.Event()

        def _release_slot() -> None:
            if slot_released.is_set():
                return
            slot_released.set()
            with self._stt_queue_lock:
                self._stt_pending = max(0, self._stt_pending - 1)
                if entered_worker.is_set():
                    self._stt_inflight = max(0, self._stt_inflight - 1)

        def _run_stt() -> str:
            with self._stt_queue_lock:
                entered_worker.set()
                self._stt_inflight += 1
            try:
                if active_cancel.is_set() or self._closed:
                    return ""
                return self._audio_agent.transcribe(file_path)
            finally:
                _release_slot()

        try:
            fut = self._stt_executor.submit(_run_stt)
        except RuntimeError as exc:
            _release_slot()
            raise STTQueueFullError("Speech transcription service is shutting down.") from exc

        fut.add_done_callback(lambda _f: _release_slot())

        loop = asyncio.get_running_loop()
        wrapped = asyncio.wrap_future(fut, loop=loop)
        try:
            return await asyncio.shield(wrapped)
        except asyncio.CancelledError:
            active_cancel.set()
            raise

    async def synthesize_to_cache(
        self,
        text: str,
        owner_client_id: str = "",
        session_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[CachedAudio]:
        """Synthesize text via persistent Piper TTS on a bounded worker and cache WAV bytes."""
        clean_text = (text or "").strip()
        if not clean_text or self._closed:
            return None

        active_cancel = cancel_event or threading.Event()
        if active_cancel.is_set():
            return None

        with self._tts_queue_lock:
            if self._closed or self._tts_pending >= self._max_queued_tts:
                logger.warning("TTS synthesis queue full/closed (%d/%d); skipping.", self._tts_pending, self._max_queued_tts)
                return None
            self._tts_pending += 1

        def _run_synth() -> bytes:
            try:
                sig = inspect.signature(synthesize_wav)
                if "cancel_event" in sig.parameters:
                    return synthesize_wav(clean_text, self._voice_model, cancel_event=active_cancel)
            except (TypeError, ValueError):
                pass
            return synthesize_wav(clean_text, self._voice_model)

        wav_bytes = b""
        try:
            loop = asyncio.get_running_loop()
            async with self._tts_lock:
                if active_cancel.is_set() or self._closed:
                    return None
                wav_bytes = await loop.run_in_executor(self._tts_executor, _run_synth)
        except asyncio.CancelledError:
            active_cancel.set()
            raise
        except RuntimeError:
            return None
        finally:
            with self._tts_queue_lock:
                self._tts_pending = max(0, self._tts_pending - 1)

        if not wav_bytes or active_cancel.is_set() or self._closed:
            return None
        sample_rate = self._sample_rate or AudioAgent.get_voice_model_sample_rate(self._voice_model, default_rate=22050)
        self._sample_rate = sample_rate
        return self._cache.put(
            wav_bytes=wav_bytes,
            sample_rate=sample_rate,
            owner_client_id=owner_client_id,
            session_id=session_id,
        )

    def get_cached_audio(self, audio_id: str) -> Optional[CachedAudio]:
        return self._cache.get(audio_id)

    @staticmethod
    def is_owner(cached: CachedAudio, client_id: Optional[str]) -> bool:
        """Return True iff the requester client_id owns this cached audio clip."""
        req_cid = (client_id or "").strip()
        if not cached.owner_client_id:
            return True
        return bool(req_cid) and req_cid == cached.owner_client_id
