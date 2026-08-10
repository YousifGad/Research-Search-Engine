"""The single rate limiter shared by every connector.

Connectors never throttle themselves. They call :meth:`RateLimiter.acquire`
before each outbound request and this token bucket blocks when a source's
per-minute budget is spent, so all throttling policy lives in one place.
"""

import time
from typing import Callable, Dict


class RateLimiter:
    """A token bucket capping requests to ``max_requests_per_minute``.

    The bucket starts full with ``max_requests_per_minute`` tokens and refills
    continuously at that same rate per minute. :meth:`acquire` consumes one
    token, blocking until a token is available when the budget is exhausted.

    ``time_func`` and ``sleep_func`` are injectable so tests can drive a fake
    clock and never wait in real time; they default to :func:`time.monotonic`
    and :func:`time.sleep`.
    """

    _DEFAULT_LIMITS: Dict[str, int] = {
        "zenodo": 60,
        "harvard_dataverse": 60,
        "re3data": 30,
        "world_bank": 60,
        "eurostat": 30,
        "data_gov": 60,
        "cdc": 30,
        "nasa_earthdata": 30,
        "physionet": 20,
        "openml": 60,
    }
    _FALLBACK_LIMIT = 30

    def __init__(
        self,
        max_requests_per_minute: int,
        *,
        time_func: Callable[[], float] = time.monotonic,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> None:
        self.max_requests_per_minute = max_requests_per_minute
        self._capacity = float(max_requests_per_minute)
        self._refill_rate = max_requests_per_minute / 60.0
        self._tokens = self._capacity
        self._time = time_func
        self._sleep = sleep_func
        self._updated_at = self._time()

    @classmethod
    def default_for(cls, source_name: str) -> "RateLimiter":
        """Build a limiter using the documented budget for ``source_name``.

        Unknown sources fall back to :attr:`_FALLBACK_LIMIT` requests per
        minute rather than raising, so a new source is always throttled.
        """
        limit = cls._DEFAULT_LIMITS.get(source_name, cls._FALLBACK_LIMIT)
        return cls(limit)

    def acquire(self) -> None:
        """Consume one token, blocking until one is available."""
        while True:
            self._refill()
            if self._tokens >= 1:
                self._tokens -= 1
                return
            deficit = 1 - self._tokens
            self._sleep(deficit / self._refill_rate)

    def _refill(self) -> None:
        now = self._time()
        elapsed = now - self._updated_at
        if elapsed > 0:
            self._tokens = min(
                self._capacity, self._tokens + elapsed * self._refill_rate
            )
            self._updated_at = now
