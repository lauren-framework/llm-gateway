"""Reliability primitives: retry policies and circuit breakers.

The retry policy classifies errors, computes exponential backoff with jitter,
and is the single authority on whether a failed attempt may be repeated.
Circuit breakers track per-deployment failure streaks and gate new attempts;
half-open probes let healthy-again deployments recover without a successful
request having happened first.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from enum import StrEnum

import httpx

from llm_gateway.exceptions import GatewayError

__all__ = ["CircuitBreaker", "CircuitState", "RetryPolicy"]


class RetryPolicy:
    """Exponential backoff retry policy derived from router settings.

    Attributes:
        max_retries: Number of retries after the initial attempt.
        backoff_base: Base delay in seconds for the first retry.
        backoff_max: Upper bound for a single computed delay.
        jitter: Whether random jitter is applied to delays.
    """

    def __init__(
        self,
        max_retries: int = 0,
        backoff_base: float = 0.5,
        backoff_max: float = 8.0,
        jitter: bool = True,
        random_source: random.Random | None = None,
    ) -> None:
        self.max_retries = max(0, max_retries)
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.jitter = jitter
        self._random = random_source or random.Random()

    @property
    def attempts(self) -> int:
        """Total number of attempts allowed (initial plus retries)."""
        return self.max_retries + 1

    def delay(self, attempt: int) -> float:
        """Backoff delay in seconds before retry number ``attempt`` (0-based).

        The delay grows exponentially with the attempt number and is capped at
        ``backoff_max``; jitter halves the delay uniformly at random.
        """
        delay = min(self.backoff_base * (2**attempt), self.backoff_max)
        if self.jitter:
            delay *= 0.5 + self._random.random() * 0.5
        return delay

    def is_retryable(self, error: Exception) -> bool:
        """Whether ``error`` may be resolved by retrying the attempt.

        Retryable: gateway errors marked retryable (timeouts, rate limits,
        provider 5xx, unavailability) and transport-level failures (connection
        resets, DNS, truncated bodies). Non-retryable: client errors (400/401/
        403/404/413/422) and anything the gateway produced itself.
        """
        if isinstance(error, GatewayError):
            return error.retryable
        return bool(isinstance(error, (httpx.TransportError, httpx.StreamError)))


class CircuitState(StrEnum):
    """Circuit breaker states."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class CircuitBreaker:
    """Per-deployment circuit breaker.

    After ``failure_threshold`` consecutive failures the breaker opens and
    blocks attempts for ``reset_timeout`` seconds. The next attempt after
    that window runs in half-open state; success closes the breaker, failure
    reopens it immediately.

    Attributes:
        name: Deployment identifier this breaker guards.
        failure_threshold: Consecutive failures that trip the breaker.
        reset_timeout: Seconds an open breaker waits before probing.
    """

    name: str
    failure_threshold: int = 3
    reset_timeout: float = 5.0
    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _consecutive_failures: int = field(default=0, init=False)
    _opened_at: float | None = field(default=None, init=False)
    _probe_in_flight: bool = field(default=False, init=False)

    @property
    def state(self) -> CircuitState:
        """Current breaker state, applying the half-open transition lazily."""
        if (
            self._state is CircuitState.OPEN
            and self._opened_at is not None
            and (time.monotonic() - self._opened_at) >= self.reset_timeout
        ):
            self._state = CircuitState.HALF_OPEN
            self._probe_in_flight = False
        return self._state

    @property
    def consecutive_failures(self) -> int:
        """Current consecutive failure count."""
        return self._consecutive_failures

    def is_available(self) -> bool:
        """Whether a new attempt through this deployment may start now."""
        state = self.state
        if state is CircuitState.CLOSED:
            return True
        return state is CircuitState.HALF_OPEN and not self._probe_in_flight

    def reserve_probe(self) -> bool:
        """Claim the single half-open probe slot.

        Closed circuits always admit attempts. Returns ``False`` only when a
        half-open probe is already in flight (single-flight recovery).

        Returns:
            ``True`` if the caller may run the attempt.
        """
        state = self.state
        if state is CircuitState.CLOSED:
            return True
        if state is CircuitState.HALF_OPEN and not self._probe_in_flight:
            self._probe_in_flight = True
            return True
        return False

    def record_success(self) -> None:
        """Record a successful attempt: closes the breaker."""
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at = None
        self._probe_in_flight = False

    def record_failure(self) -> None:
        """Record a failed attempt: trips or reopens the breaker."""
        self._consecutive_failures += 1
        self._probe_in_flight = False
        if self._state is CircuitState.HALF_OPEN or self._consecutive_failures >= self.failure_threshold:
            self._state = CircuitState.OPEN
            self._opened_at = time.monotonic()

    def snapshot(self) -> dict[str, object]:
        """JSON-serializable breaker state for health reporting."""
        return {
            "state": self.state.value,
            "consecutive_failures": self._consecutive_failures,
        }
