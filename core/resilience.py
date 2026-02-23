"""
Resilience Module — retry, circuit breaker, and connection monitoring.

Provides:
- @retry decorator with exponential backoff + jitter
- CircuitBreaker (CLOSED → OPEN → HALF_OPEN)
- ConnectionMonitor for auto-reconnect
- Graceful degradation strategies
"""

import asyncio
import functools
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from core.utils import get_logger

logger = get_logger(__name__)


# ═══════════════════════════════════════════════
# Retry Decorator
# ═══════════════════════════════════════════════


def retry(
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    exceptions: tuple = (Exception,),
    on_retry=None,
):
    """Retry decorator with exponential backoff + jitter.

    Args:
        max_retries: Maximum number of retry attempts
        base_delay: Initial delay in seconds
        max_delay: Maximum delay cap
        exceptions: Tuple of exception types to catch
        on_retry: Optional callback(attempt, exception, delay)
    """
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            last_exception = None

            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e

                    if attempt == max_retries:
                        logger.error(
                            "Retry exhausted for %s after %d attempts: %s",
                            func.__name__, max_retries + 1, e,
                        )
                        raise

                    # Exponential backoff with jitter
                    delay = min(base_delay * (2 ** attempt), max_delay)
                    jitter = random.uniform(0, delay * 0.1)
                    actual_delay = delay + jitter

                    logger.warning(
                        "Retry %d/%d for %s in %.1fs: %s",
                        attempt + 1, max_retries, func.__name__, actual_delay, e,
                    )

                    if on_retry:
                        on_retry(attempt + 1, e, actual_delay)

                    await asyncio.sleep(actual_delay)

            raise last_exception

        return wrapper
    return decorator


# ═══════════════════════════════════════════════
# Circuit Breaker
# ═══════════════════════════════════════════════


class CircuitState(Enum):
    CLOSED = "closed"  # Normal operation
    OPEN = "open"  # Rejecting calls
    HALF_OPEN = "half_open"  # Testing recovery


@dataclass
class CircuitBreaker:
    """Circuit breaker pattern for service protection.

    States:
        CLOSED: Normal operation, tracking failures
        OPEN: Service down, rejecting all calls
        HALF_OPEN: Testing if service recovered
    """

    name: str = "default"
    failure_threshold: int = 5
    recovery_timeout: float = 300.0  # seconds
    half_open_max_calls: int = 1

    _state: CircuitState = field(default=CircuitState.CLOSED, repr=False)
    _failure_count: int = field(default=0, repr=False)
    _last_failure_time: float = field(default=0.0, repr=False)
    _half_open_calls: int = field(default=0, repr=False)

    @property
    def state(self) -> CircuitState:
        """Get current state, auto-transitioning if needed."""
        if self._state == CircuitState.OPEN:
            elapsed = time.time() - self._last_failure_time
            if elapsed >= self.recovery_timeout:
                self._state = CircuitState.HALF_OPEN
                self._half_open_calls = 0
                logger.info("Circuit %s: OPEN → HALF_OPEN", self.name)

        return self._state

    def can_execute(self) -> bool:
        """Check if a call can proceed."""
        state = self.state  # Triggers auto-transition

        if state == CircuitState.CLOSED:
            return True
        elif state == CircuitState.HALF_OPEN:
            return self._half_open_calls < self.half_open_max_calls
        else:
            return False

    def record_success(self) -> None:
        """Record a successful call."""
        if self._state == CircuitState.HALF_OPEN:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            logger.info("Circuit %s: HALF_OPEN → CLOSED (recovered)", self.name)
        elif self._state == CircuitState.CLOSED:
            self._failure_count = 0

    def record_failure(self) -> None:
        """Record a failed call."""
        self._failure_count += 1
        self._last_failure_time = time.time()

        if self._state == CircuitState.HALF_OPEN:
            self._state = CircuitState.OPEN
            logger.warning("Circuit %s: HALF_OPEN → OPEN (still failing)", self.name)
        elif self._failure_count >= self.failure_threshold:
            self._state = CircuitState.OPEN
            logger.warning(
                "Circuit %s: CLOSED → OPEN (failures=%d >= %d)",
                self.name, self._failure_count, self.failure_threshold,
            )

    def reset(self) -> None:
        """Force reset to CLOSED state."""
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        logger.info("Circuit %s: force reset to CLOSED", self.name)


class CircuitBreakerError(Exception):
    """Raised when circuit breaker is open."""
    pass


def with_circuit_breaker(breaker: CircuitBreaker):
    """Decorator that wraps an async function with a circuit breaker."""
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            if not breaker.can_execute():
                raise CircuitBreakerError(
                    f"Circuit breaker '{breaker.name}' is {breaker.state.value}"
                )

            try:
                result = await func(*args, **kwargs)
                breaker.record_success()
                return result
            except Exception as e:
                breaker.record_failure()
                raise

        return wrapper
    return decorator


# ═══════════════════════════════════════════════
# Connection Monitor
# ═══════════════════════════════════════════════


class ConnectionMonitor:
    """Monitors service connections and auto-reconnects.

    Services: exchange, telegram, ai
    """

    def __init__(self):
        self._services: dict[str, dict] = {}
        self._running = False

    def register(
        self,
        name: str,
        health_check,
        reconnect,
        breaker: Optional[CircuitBreaker] = None,
    ) -> None:
        """Register a service for monitoring.

        Args:
            name: Service name
            health_check: Async callable → bool
            reconnect: Async callable → bool
            breaker: Optional circuit breaker
        """
        self._services[name] = {
            "health_check": health_check,
            "reconnect": reconnect,
            "breaker": breaker or CircuitBreaker(name=name),
            "healthy": True,
            "last_check": 0.0,
        }

    async def check_all(self) -> dict[str, bool]:
        """Check health of all registered services.

        Returns:
            {service_name: is_healthy}
        """
        results = {}

        for name, svc in self._services.items():
            try:
                healthy = await svc["health_check"]()
                svc["healthy"] = healthy
                svc["last_check"] = time.time()

                if healthy:
                    svc["breaker"].record_success()
                else:
                    svc["breaker"].record_failure()

                results[name] = healthy

            except Exception as e:
                svc["healthy"] = False
                svc["breaker"].record_failure()
                results[name] = False
                logger.error("Health check failed for %s: %s", name, e)

        return results

    async def auto_reconnect(self, name: str) -> bool:
        """Attempt to reconnect a specific service.

        Returns:
            True if reconnected successfully.
        """
        svc = self._services.get(name)
        if not svc:
            return False

        try:
            success = await svc["reconnect"]()
            if success:
                svc["healthy"] = True
                svc["breaker"].reset()
                logger.info("Service %s reconnected", name)
            return success
        except Exception as e:
            logger.error("Reconnect failed for %s: %s", name, e)
            return False

    async def monitor_loop(self, interval: float = 30.0) -> None:
        """Run continuous health monitoring.

        Args:
            interval: Seconds between health checks.
        """
        self._running = True
        logger.info("Connection monitor started (interval=%.0fs)", interval)

        while self._running:
            results = await self.check_all()

            # Auto-reconnect unhealthy services
            for name, healthy in results.items():
                if not healthy:
                    breaker = self._services[name]["breaker"]
                    if breaker.can_execute():
                        logger.info("Attempting reconnect for %s", name)
                        await self.auto_reconnect(name)

            await asyncio.sleep(interval)

    def stop(self) -> None:
        """Stop the monitor loop."""
        self._running = False

    def get_status(self) -> dict[str, dict]:
        """Get status of all services."""
        return {
            name: {
                "healthy": svc["healthy"],
                "circuit_state": svc["breaker"].state.value,
                "failure_count": svc["breaker"]._failure_count,
            }
            for name, svc in self._services.items()
        }


# ═══════════════════════════════════════════════
# Pre-configured breakers
# ═══════════════════════════════════════════════

exchange_breaker = CircuitBreaker(name="exchange", failure_threshold=5, recovery_timeout=300)
telegram_breaker = CircuitBreaker(name="telegram", failure_threshold=10, recovery_timeout=60)
ai_breaker = CircuitBreaker(name="ai", failure_threshold=3, recovery_timeout=600)
