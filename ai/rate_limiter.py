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
        self._circuit_broken = False
        self._circuit_reason = ""

    def trip_circuit_breaker(self, reason: str = "Daily quota exhausted") -> None:
        """Trip the session circuit breaker to immediately bypass all subsequent Gemini calls."""
        with self._lock:
            if not self._circuit_broken:
                self._circuit_broken = True
                self._circuit_reason = reason
                print(f"[GeminiRateLimiter] CIRCUIT BREAKER TRIPPED: {reason}. Switching pipeline to offline Semantic Engine.")

    def is_circuit_broken(self) -> bool:
        """Check if the session circuit breaker has been tripped."""
        with self._lock:
            return self._circuit_broken

    def reset_circuit_breaker(self) -> None:
        """Reset the circuit breaker."""
        with self._lock:
            self._circuit_broken = False
            self._circuit_reason = ""

    def should_bypass_gemini(self) -> bool:
        """Returns True if Gemini should be bypassed due to tripped circuit or disabled API."""
        return self.is_circuit_broken()

    def wait(self, custom_interval: Optional[float] = None) -> float:
        """Ensure at least min_interval seconds have elapsed since the last API invocation.
        
        Returns the duration slept (in seconds).
        """
        if self.is_circuit_broken():
            return 0.0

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

    def handle_429_backoff(self, attempt: int, base_delay: float = 8.0, error_message: str = "") -> float:
        """Sleep with exponential backoff when HTTP 429 ResourceExhausted is encountered.
        
        If error indicates daily quota exhaustion, trip the circuit breaker immediately.
        """
        err_lower = error_message.lower()
        if any(term in err_lower for term in ("limit: 20", "generaterequestsperday", "perday", "quotaexceeded", "daily limit")):
            self.trip_circuit_breaker("Daily Free Tier Quota Exhausted (limit: 20 per day)")
            return 0.0

        if self.is_circuit_broken():
            return 0.0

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
