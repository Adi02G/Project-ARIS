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
    ) -> None:
        self._audio_agent = audio_agent
        filename = validate_piper_voice_model_input(voice_model)
        self._voice_model = f"piper/{filename}"
        self._cache = cache or AudioCache()
        self._stt_lock = asyncio.Lock()
        self._tts_lock = asyncio.Lock()
        self._tts_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aris-tts")
        self._tts_queue_lock = threading.Lock()
        self._tts_pending = 0
        self._max_queued_tts = max(1, int(max_queued_tts))
        self._closed = False
        self._sample_rate: Optional[int] = None

    def initialize(self, preload_tts: bool = False) -> None:
        resolve_piper_voice_model(self._voice_model)
        if self._audio_agent is None:
            self._audio_agent = AudioAgent(voice_model=self._voice_model)
        self._sample_rate = AudioAgent.get_voice_model_sample_rate(self._voice_model, default_rate=22050)
        if preload_tts:
            try:
                preload_piper_voice(self._voice_model)
            except Exception as exc:
                logger.warning("Persistent Piper preload skipped cleanly: %s", exc)
        logger.info("AudioService ready (voice_model=%s, preload_tts=%s)", self._voice_model, preload_tts)

    def shutdown(self) -> None:
        """Cleanly shut down bounded TTS worker and release persistent voice instances."""
        self._closed = True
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

    async def transcribe_file(self, file_path: str) -> str:
        """Transcribe a validated audio file using existing AudioAgent (Faster-Whisper)."""
        if self._audio_agent is None:
            self.initialize()
        assert self._audio_agent is not None
        async with self._stt_lock:
            return await asyncio.to_thread(self._audio_agent.transcribe, file_path)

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
