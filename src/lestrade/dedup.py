"""Short in-memory dedup window over recently accepted Alert Groups (ADR-0004)."""

import threading
import time
from collections.abc import Callable

from .payload import AlertGroup

ACCEPTED = "accepted"
DUPLICATE = "duplicate"
QUEUE_FULL = "queue_full"


def dedup_key(route: str, group: AlertGroup) -> str:
    """``route | status | sorted fingerprints``."""
    return f"{route}|{group.status}|{','.join(group.fingerprints)}"


class Dedup:
    """Keys mapped to their expiry on the monotonic clock. A TTL of 0 disables dedup."""

    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_seconds
        self._clock = clock
        self._expiry: dict[str, float] = {}
        self._lock = threading.Lock()

    def admit(self, key: str, enqueue: Callable[[], bool]) -> str:
        """Run enqueue unless key is a Duplicate; record key only if enqueue succeeded.

        Check, enqueue and record happen under one lock, so two concurrent deliveries of the
        same Alert Group cannot both be accepted. enqueue must not block.
        """
        with self._lock:
            now = self._clock()
            self._prune(now)
            if self._ttl > 0 and key in self._expiry:
                return DUPLICATE
            if not enqueue():
                return QUEUE_FULL
            if self._ttl > 0:
                self._expiry[key] = now + self._ttl
            return ACCEPTED

    def __contains__(self, key: str) -> bool:
        with self._lock:
            self._prune(self._clock())
            return key in self._expiry

    def __len__(self) -> int:
        with self._lock:
            self._prune(self._clock())
            return len(self._expiry)

    def _prune(self, now: float) -> None:
        expired = [k for k, exp in self._expiry.items() if exp <= now]
        for k in expired:
            del self._expiry[k]
