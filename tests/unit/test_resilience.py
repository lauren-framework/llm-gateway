"""Unit tests: retry policy and circuit breakers."""
from __future__ import annotations

import random

import httpx
import pytest

from llm_gateway.core.resilience import CircuitBreaker, CircuitState, RetryPolicy
from llm_gateway.exceptions import (
    InvalidRequestError,
    ProviderError,
    RateLimitError,
    UpstreamTimeoutError,
)


class TestRetryPolicy:
    def test_attempts_counts_initial_plus_retries(self) -> None:
        assert RetryPolicy(max_retries=0).attempts == 1
        assert RetryPolicy(max_retries=3).attempts == 4

    def test_delay_grows_exponentially_and_caps(self) -> None:
        policy = RetryPolicy(max_retries=10, backoff_base=0.5, backoff_max=4.0, jitter=False)
        assert policy.delay(0) == pytest.approx(0.5)
        assert policy.delay(1) == pytest.approx(1.0)
        assert policy.delay(2) == pytest.approx(2.0)
        assert policy.delay(3) == pytest.approx(4.0)
        assert policy.delay(10) == pytest.approx(4.0)

    def test_delay_jitter_bounds(self) -> None:
        policy = RetryPolicy(backoff_base=1.0, backoff_max=8.0, jitter=True, random_source=random.Random(1))
        for attempt in range(5):
            raw = min(2**attempt, 8.0)
            assert 0.5 * raw <= policy.delay(attempt) <= raw

    def test_retryable_classification(self) -> None:
        policy = RetryPolicy()
        assert policy.is_retryable(RateLimitError("429"))
        assert policy.is_retryable(UpstreamTimeoutError("timeout"))
        assert policy.is_retryable(ProviderError("boom", upstream_status=500))
        assert policy.is_retryable(httpx.ConnectError("refused"))
        assert policy.is_retryable(httpx.ReadTimeout("timeout"))
        assert not policy.is_retryable(InvalidRequestError("bad request"))
        assert not policy.is_retryable(ProviderError("bad", upstream_status=400))
        assert not policy.is_retryable(ValueError("unrelated"))


class TestCircuitBreaker:
    def test_starts_closed_and_available(self) -> None:
        breaker = CircuitBreaker(name="d")
        assert breaker.state is CircuitState.CLOSED
        assert breaker.is_available()
        assert breaker.reserve_probe() is True

    def test_opens_after_threshold(self) -> None:
        breaker = CircuitBreaker(name="d", failure_threshold=3)
        breaker.record_failure()
        breaker.record_failure()
        assert breaker.state is CircuitState.CLOSED
        breaker.record_failure()
        assert breaker.state is CircuitState.OPEN
        assert not breaker.is_available()

    def test_success_resets_failure_streak(self) -> None:
        breaker = CircuitBreaker(name="d", failure_threshold=2)
        breaker.record_failure()
        breaker.record_success()
        assert breaker.consecutive_failures == 0
        breaker.record_failure()
        assert breaker.state is CircuitState.CLOSED

    def test_half_open_after_reset_timeout(self) -> None:
        breaker = CircuitBreaker(name="d", failure_threshold=1, reset_timeout=0.01)
        breaker.record_failure()
        assert not breaker.is_available()
        import time

        time.sleep(0.02)
        assert breaker.state is CircuitState.HALF_OPEN
        assert breaker.is_available()

    def test_half_open_probe_single_flight(self) -> None:
        breaker = CircuitBreaker(name="d", failure_threshold=1, reset_timeout=0.01)
        breaker.record_failure()
        import time

        time.sleep(0.02)
        assert breaker.reserve_probe() is True
        assert breaker.reserve_probe() is False
        breaker.record_failure()  # probe failed -> reopen
        assert breaker.state is CircuitState.OPEN

    def test_success_in_half_open_closes(self) -> None:
        breaker = CircuitBreaker(name="d", failure_threshold=1, reset_timeout=0.01)
        breaker.record_failure()
        import time

        time.sleep(0.02)
        assert breaker.reserve_probe() is True
        breaker.record_success()
        assert breaker.state is CircuitState.CLOSED
        assert breaker.is_available()

    def test_snapshot_shape(self) -> None:
        breaker = CircuitBreaker(name="d", failure_threshold=1)
        breaker.record_failure()
        snap = breaker.snapshot()
        assert snap["state"] == "open"
        assert snap["consecutive_failures"] == 1
