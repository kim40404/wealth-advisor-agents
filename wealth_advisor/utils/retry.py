"""Retry with exponential backoff + jitter, and a run-scoped circuit breaker."""
from __future__ import annotations

import random
import time
from collections import Counter
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def backoff_delay(attempt: int, base_s: float, cap_s: float = 5.0) -> float:
    """Exponential backoff with 'equal jitter': half of the delay is fixed, half random,
    so concurrent callers do not retry in lockstep."""
    ceiling = min(cap_s, base_s * 2 ** (attempt - 1))
    return ceiling / 2 + random.uniform(0, ceiling / 2)


def retry_call(
    fn: Callable[[], T],
    *,
    max_attempts: int,
    should_retry: Callable[[Exception], bool],
    base_delay_s: float,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, Exception, float], None] | None = None,
) -> T:
    """Call fn until it succeeds, raises a non-retryable error, or attempts run out (then re-raise)."""
    attempt = 1
    while True:
        try:
            return fn()
        except Exception as exc:
            if attempt >= max_attempts or not should_retry(exc):
                raise
            delay = backoff_delay(attempt, base_delay_s)
            if on_retry:
                on_retry(attempt, exc, delay)
            sleep(delay)
            attempt += 1


class CircuitBreaker:
    """Circuit-breaker-lite: after `threshold` consecutive failed calls a key is skipped for the
    rest of the run. No half-open state: a run is short and the next run starts closed."""

    def __init__(self, threshold: int) -> None:
        self.threshold = threshold
        self._failures: Counter[str] = Counter()

    def is_open(self, key: str) -> bool:
        return self._failures[key] >= self.threshold

    def record_success(self, key: str) -> None:
        self._failures[key] = 0

    def record_failure(self, key: str) -> bool:
        """Count a failure; return True when this failure is the one that opens the circuit."""
        self._failures[key] += 1
        return self._failures[key] == self.threshold
