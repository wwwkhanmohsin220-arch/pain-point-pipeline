"""Rate limiter and throttling utilities for Gemini API calls.

Enforces compliance with Google AI Studio's Free Tier (15 requests per minute = 1 call per 4 seconds)
and provides automated exponential backoff on HTTP 429 ResourceExhausted errors.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Optional


class GeminiRateLimiter:
    """Thread-safe rate limiter enforcing inter-call delays and backoff."""

    def __init__(
        self,
        requests_per_minute: int = 15,
        default_delay: Optional[float] = None,
    ) -> None:
        # If env var GEMINI_RATE_LIMIT_DELAY is set, respect user override
        env_delay = os.getenv("GEMINI_RATE_LIMIT_DELAY")
        if env_delay is not None:
            try:
                self.min_interval = float(env_delay)
            except ValueError:
                self.min_interval = 4.0
        elif default_delay is not None:
            self.min_interval = float(default_delay)
        else:
            # 60 seconds / 15 RPM = 4.0 seconds per call
            self.min_interval = 60.0 / max(requests_per_minute, 1)

        self._last_call_time = 0.0
        self._lock = threading.Lock()

    def wait(self, custom_interval: Optional[float] = None) -> float:
        """Ensure at least min_interval seconds have elapsed since the last API invocation.
        
        Returns the duration slept (in seconds).
        """
        interval = self.min_interval if custom_interval is None else custom_interval
        if interval <= 0:
            return 0.0

        with self._lock:
            now = time.time()
            elapsed = now - self._last_call_time
            sleep_duration = 0.0
            if elapsed < interval:
                sleep_duration = interval - elapsed
                time.sleep(sleep_duration)
            self._last_call_time = time.time()
            return sleep_duration

    def handle_429_backoff(self, attempt: int, base_delay: float = 8.0) -> float:
        """Sleep with exponential backoff when HTTP 429 ResourceExhausted is encountered."""
        backoff = min(base_delay * (2 ** attempt), 60.0)
        print(
            f"[GeminiRateLimiter] Rate limit exceeded (429). "
            f"Backing off for {backoff:.1f}s (attempt {attempt + 1})..."
        )
        time.sleep(backoff)
        with self._lock:
            self._last_call_time = time.time()
        return backoff


# Global singleton instance shared across all AI modules
_GLOBAL_RATE_LIMITER: Optional[GeminiRateLimiter] = None
_GLOBAL_LOCK = threading.Lock()


def get_rate_limiter() -> GeminiRateLimiter:
    """Return the global shared GeminiRateLimiter instance."""
    global _GLOBAL_RATE_LIMITER
    with _GLOBAL_LOCK:
        if _GLOBAL_RATE_LIMITER is None:
            _GLOBAL_RATE_LIMITER = GeminiRateLimiter()
        return _GLOBAL_RATE_LIMITER
