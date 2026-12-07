"""Shared retry policy for AI provider calls: exponential backoff with jitter,
only for errors that can succeed on retry (rate limits, timeouts, 5xx)."""
import random
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


class AIProviderError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def with_retries(fn: Callable[[], T], *, max_retries: int, base_delay: float = 1.0, max_delay: float = 20.0,
                 sleep: Callable[[float], None] = time.sleep) -> T:
    attempt = 0
    while True:
        try:
            return fn()
        except AIProviderError as e:
            if not e.retryable or attempt >= max_retries:
                raise
            delay = min(max_delay, base_delay * 2 ** attempt) * (0.5 + random.random() / 2)
            sleep(delay)
            attempt += 1
