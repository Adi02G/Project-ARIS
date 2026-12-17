"""Thread-safe sliding-window rate limiter and client IP extraction helpers."""

from collections import OrderedDict, deque
import threading
import time
from typing import Deque, Optional, Tuple


def extract_client_ip(conn: object) -> str:
    """Extract peer IP address safely without trusting spoofable forwarding headers by default."""
    client = getattr(conn, "client", None)
    host = getattr(client, "host", None) if client is not None else None
    clean = str(host or "").strip()
    return clean or "unknown"


class SlidingWindowRateLimiter:
    """Bounded-memory sliding-window rate limiter keyed by authenticated identity or peer IP."""

    def __init__(self, max_buckets: int = 4096) -> None:
        self._max_buckets = max(64, int(max_buckets))
        self._lock = threading.Lock()
        self._buckets: "OrderedDict[str, Deque[float]]" = OrderedDict()

    def _prune_bucket_locked(self, dq: Deque[float], cutoff: float) -> None:
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def _get_or_create_locked(self, key: str) -> Deque[float]:
        dq = self._buckets.get(key)
        if dq is None:
            while len(self._buckets) >= self._max_buckets:
                self._buckets.popitem(last=False)
            dq = deque()
            self._buckets[key] = dq
        else:
            self._buckets.move_to_end(key)
        return dq

    def check_and_record(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: float,
    ) -> Tuple[bool, float]:
        """Return (allowed, retry_after_seconds); records event iff allowed."""
        if limit <= 0 or window_seconds <= 0:
            return True, 0.0
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            dq = self._get_or_create_locked(key)
            self._prune_bucket_locked(dq, cutoff)
            if len(dq) >= limit:
                retry_after = max(0.1, (dq[0] + float(window_seconds)) - now)
                return False, retry_after
            dq.append(now)
            return True, 0.0

    def record_event(self, key: str, *, window_seconds: float, max_keep: int = 512) -> int:
        """Record an event (such as an auth failure) and return current count within window."""
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            dq = self._get_or_create_locked(key)
            self._prune_bucket_locked(dq, cutoff)
            dq.append(now)
            while len(dq) > max_keep:
                dq.popleft()
            return len(dq)

    def is_limited(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: float,
    ) -> Tuple[bool, float]:
        """Check whether key has already reached/exceeded limit without adding an event."""
        if limit <= 0 or window_seconds <= 0:
            return False, 0.0
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                return False, 0.0
            self._prune_bucket_locked(dq, cutoff)
            if not dq:
                self._buckets.pop(key, None)
                return False, 0.0
            self._buckets.move_to_end(key)
            if len(dq) >= limit:
                retry_after = max(0.1, (dq[0] + float(window_seconds)) - now)
                return True, retry_after
            return False, 0.0

    def reset_key(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)
