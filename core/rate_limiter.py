"""
Rate Limiter — token bucket algorithm for API rate limiting.

Presets for exchanges, Claude API, and Telegram.
"""

import asyncio
import time
from dataclasses import dataclass, field

from core.utils import get_logger

logger = get_logger(__name__)


@dataclass
class RateLimiter:
    """Token bucket rate limiter.

    Allows up to `max_requests` requests within `time_window` seconds.
    Requests that would exceed the limit are delayed until tokens refill.
    """

    name: str = "default"
    max_requests: int = 60
    time_window: float = 60.0  # seconds

    _tokens: float = field(default=0.0, init=False, repr=False)
    _last_refill: float = field(default=0.0, init=False, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    def __post_init__(self):
        self._tokens = float(self.max_requests)
        self._last_refill = time.time()

    def _refill(self) -> None:
        """Refill tokens based on elapsed time."""
        now = time.time()
        elapsed = now - self._last_refill
        refill_rate = self.max_requests / self.time_window
        new_tokens = elapsed * refill_rate
        self._tokens = min(self.max_requests, self._tokens + new_tokens)
        self._last_refill = now

    async def acquire(self, tokens: int = 1) -> float:
        """Acquire tokens, waiting if necessary.

        Args:
            tokens: Number of tokens to acquire.

        Returns:
            Wait time in seconds (0 if no wait needed).
        """
        async with self._lock:
            self._refill()

            if self._tokens >= tokens:
                self._tokens -= tokens
                return 0.0

            # Calculate wait time
            deficit = tokens - self._tokens
            refill_rate = self.max_requests / self.time_window
            wait_time = deficit / refill_rate

            logger.debug(
                "Rate limiter %s: waiting %.2fs (%d tokens needed, %.1f available)",
                self.name, wait_time, tokens, self._tokens,
            )

            await asyncio.sleep(wait_time)

            self._refill()
            self._tokens -= tokens
            return wait_time

    def get_usage(self) -> dict:
        """Get current rate limiter usage.

        Returns:
            {used, remaining, max, reset_in_seconds}
        """
        self._refill()
        remaining = max(0, int(self._tokens))
        used = self.max_requests - remaining

        refill_rate = self.max_requests / self.time_window
        reset_in = (self.max_requests - self._tokens) / refill_rate if refill_rate > 0 else 0

        return {
            "name": self.name,
            "used": used,
            "remaining": remaining,
            "max": self.max_requests,
            "reset_in_seconds": round(reset_in, 1),
        }

    def is_available(self, tokens: int = 1) -> bool:
        """Check if tokens are available without acquiring."""
        self._refill()
        return self._tokens >= tokens


class RateLimiterGroup:
    """Manages multiple rate limiters for different services."""

    def __init__(self):
        self._limiters: dict[str, RateLimiter] = {}

    def add(self, limiter: RateLimiter) -> None:
        self._limiters[limiter.name] = limiter

    def get(self, name: str) -> RateLimiter:
        if name not in self._limiters:
            raise KeyError(f"Rate limiter '{name}' not registered")
        return self._limiters[name]

    async def acquire(self, name: str, tokens: int = 1) -> float:
        return await self.get(name).acquire(tokens)

    def get_all_usage(self) -> dict[str, dict]:
        return {name: limiter.get_usage() for name, limiter in self._limiters.items()}


# ═══════════════════════════════════════════════
# Presets
# ═══════════════════════════════════════════════

def create_exchange_limiter(exchange_id: str) -> RateLimiter:
    """Create a rate limiter preset for an exchange."""
    presets = {
        "binance": RateLimiter(name="binance", max_requests=1200, time_window=60),
        "bybit": RateLimiter(name="bybit", max_requests=120, time_window=60),
        "bitget": RateLimiter(name="bitget", max_requests=20, time_window=1),
        "okx": RateLimiter(name="okx", max_requests=60, time_window=2),
    }
    return presets.get(exchange_id, RateLimiter(name=exchange_id, max_requests=60, time_window=60))


def create_default_group() -> RateLimiterGroup:
    """Create a RateLimiterGroup with default presets."""
    group = RateLimiterGroup()
    group.add(RateLimiter(name="claude", max_requests=50, time_window=60))
    group.add(RateLimiter(name="telegram", max_requests=30, time_window=1))
    group.add(create_exchange_limiter("binance"))
    return group
