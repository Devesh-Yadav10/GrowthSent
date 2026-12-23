"""Small security primitives for the single-process RelayDesk MVP."""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable


def make_token() -> str:
    """Generate a secret capability; return the plaintext to its holder only."""
    return secrets.token_urlsafe(32)


def token_hash(raw: str) -> str:
    """Database lookup digest for random capabilities; not password hashing."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def secure_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


_BEARER = re.compile(r"Bearer +([A-Za-z0-9._~+/\-]+=*)", re.IGNORECASE | re.ASCII)


def bearer_value(authorization: str | None) -> str | None:
    """Accept one RFC 6750-style bearer credential, never a combined header."""
    if not isinstance(authorization, str) or len(authorization) > 2048:
        return None
    match = _BEARER.fullmatch(authorization)
    return match.group(1) if match else None


class RateLimiter:
    """Thread-safe, process-local sliding window. Not shared across workers.

    At capacity, deny new keys rather than evict active histories. Use trusted
    server-observed identities as keys, not caller-supplied forwarding headers.
    """

    def __init__(
        self, limit: int, window: float, max_keys: int = 4096, *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
        if type(max_keys) is not int or max_keys < 1:
            raise ValueError("max_keys must be a positive integer")
        if not math.isfinite(window) or window <= 0:
            raise ValueError("window must be positive and finite")
        self._limit = limit
        self._window = window
        self._max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str) -> bool:
        if not isinstance(key, str) or not key or len(key) > 512:
            return False
        with self._lock:
            now = self._clock()
            cutoff = now - self._window
            # Histories are ordered by last *admitted* request. If the oldest
            # history still contains an active event, every later one does too.
            while self._events and next(iter(self._events.values()))[-1] <= cutoff:
                self._events.popitem(last=False)
            events = self._events.get(key)
            if events is None:
                if len(self._events) >= self._max_keys:
                    return False
                events = self._events[key] = deque()
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self._limit:
                return False
            events.append(now)
            self._events.move_to_end(key)
            return True
