"""Tests for the shared token-bucket RateLimiter."""

from typing import List

from research_connectors.rate_limiter import RateLimiter


class FakeClock:
    """A controllable clock whose time only advances when it sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleep_calls: List[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleep_calls.append(seconds)
        self.now += seconds


def test_acquires_within_limit_do_not_sleep() -> None:
    clock = FakeClock()
    limiter = RateLimiter(3, time_func=clock.time, sleep_func=clock.sleep)

    for _ in range(3):
        limiter.acquire()

    assert clock.sleep_calls == []


def test_acquire_past_the_limit_sleeps() -> None:
    clock = FakeClock()
    limiter = RateLimiter(3, time_func=clock.time, sleep_func=clock.sleep)

    for _ in range(3):
        limiter.acquire()
    assert clock.sleep_calls == []

    # The 4th acquire has no token left and must block once for a refill.
    limiter.acquire()
    assert len(clock.sleep_calls) == 1
    assert clock.sleep_calls[0] > 0


def test_default_for_returns_documented_limit_per_source() -> None:
    expected = {
        "zenodo": 60,
        "harvard_dataverse": 60,
        "re3data": 30,
        "world_bank": 60,
        "eurostat": 30,
    }

    for source_name, limit in expected.items():
        assert RateLimiter.default_for(source_name).max_requests_per_minute == limit


def test_default_for_unknown_source_falls_back_to_30() -> None:
    limiter = RateLimiter.default_for("some_unregistered_source")

    assert limiter.max_requests_per_minute == 30
