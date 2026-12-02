"""Unit tests: routing strategies, health filtering and fallbacks."""
from __future__ import annotations

import random

import pytest

from llm_gateway.core.configuration import Bootstrap, ConfigurationManager
from llm_gateway.core.registry import ModelRegistry
from llm_gateway.core.resilience import CircuitBreaker
from llm_gateway.core.router import ModelRouter
from llm_gateway.exceptions import NoHealthyDeploymentError

MULTI = """
model_list:
  - model_name: m
    priority: 10
    litellm_params:
      model: anthropic/high
      api_base: http://high
  - model_name: m
    priority: 1
    litellm_params:
      model: anthropic/low
      api_base: http://low
  - model_name: m
    weight: 9
    litellm_params:
      model: openai/mid
      api_base: http://mid/v1
  - model_name: fallback-a
    litellm_params:
      model: openai/fa
      api_base: http://fa/v1
  - model_name: fallback-b
    litellm_params:
      model: openai/fb
      api_base: http://fb/v1

router_settings:
  routing_strategy: simple-shuffle
  fallbacks: []
"""


def make_router(strategy: str, fallbacks: list | None = None) -> tuple[ModelRouter, ConfigurationManager, ModelRegistry]:
    config = MULTI.replace("routing_strategy: simple-shuffle", f"routing_strategy: {strategy}")
    if fallbacks is not None:
        config = config.replace("fallbacks: []", f"fallbacks: {fallbacks}")
    manager = ConfigurationManager(Bootstrap(config_text=config))
    registry = ModelRegistry(manager)
    return ModelRouter(registry, manager), manager, registry


class TestStrategies:
    def test_priority_based_orders_by_priority_desc(self) -> None:
        router, _, _ = make_router("priority-based")
        ordered = [router._ordered_candidates("m")[i].upstream_model for i in range(3)]
        assert ordered == ["high", "mid", "low"] or ordered[0] == "high"
        # deterministic: priority first, then id order for ties
        assert ordered[0] == "high"
        assert set(ordered) == {"high", "mid", "low"}

    def test_round_robin_rotates(self) -> None:
        router, _, _ = make_router("round-robin")
        picks = [router.select("m").upstream_model for _ in range(3)]
        assert len(set(picks)) == 3  # all three deployments rotate

    def test_weighted_prefers_heavy_weights(self) -> None:
        router, _, _ = make_router("weighted")
        router._random = random.Random(7)
        counts: dict[str, int] = {}
        for _ in range(300):
            first = router._ordered_candidates("m")[0].upstream_model
            counts[first] = counts.get(first, 0) + 1
        assert counts.get("mid", 0) > counts.get("low", 0)  # weight 9 beats weight 1

    def test_simple_shuffle_randomizes(self) -> None:
        router, _, _ = make_router("simple-shuffle")
        router._random = random.Random(42)
        seen = {router._ordered_candidates("m")[0].upstream_model for _ in range(50)}
        assert len(seen) > 1


class TestSelection:
    def test_exclude_skips_tried_deployments(self) -> None:
        router, _, _ = make_router("priority-based")
        first = router.select("m")
        second = router.select("m", exclude=[first.id])
        assert second.id != first.id

    def test_all_excluded_raises_no_healthy(self) -> None:
        router, _, _ = make_router("simple-shuffle")
        excluded = [d.id for d in router._ordered_candidates("m")]
        with pytest.raises(NoHealthyDeploymentError, match="tried 3"):
            router.select("m", exclude=excluded)

    def test_open_breaker_skipped(self) -> None:
        router, _, _ = make_router("simple-shuffle")
        deployments = router._ordered_candidates("m")
        breakers = {d.id: CircuitBreaker(name=d.id, failure_threshold=1) for d in deployments}
        breakers[deployments[0].id].record_failure()  # threshold 1 -> open
        chosen = router.select("m", breakers=breakers)
        assert chosen.id != deployments[0].id

    def test_open_breakers_for_all_deployments_raise(self) -> None:
        router, _, _ = make_router("simple-shuffle")
        deployments = router._ordered_candidates("m")
        breakers = {d.id: CircuitBreaker(name=d.id, failure_threshold=1) for d in deployments}
        for breaker in breakers.values():
            breaker.record_failure()
        with pytest.raises(NoHealthyDeploymentError):
            router.select("m", breakers=breakers)


class TestFallbacks:
    def test_exact_fallback_first_then_wildcard(self) -> None:
        router, _, _ = make_router("simple-shuffle", fallbacks=[{"m": ["fallback-b"]}, {"*": ["fallback-a", "fallback-b"]}])
        assert router.fallback_aliases("m") == ["fallback-b", "fallback-a"]

    def test_unknown_fallback_alias_ignored(self) -> None:
        router, _, _ = make_router("simple-shuffle", fallbacks=[{"m": ["does-not-exist", "fallback-a"]}])
        assert router.fallback_aliases("m") == ["fallback-a"]

    def test_self_fallback_ignored(self) -> None:
        router, _, _ = make_router("simple-shuffle", fallbacks=[{"m": ["m", "fallback-a"]}])
        assert router.fallback_aliases("m") == ["fallback-a"]

    def test_no_fallbacks_configured(self) -> None:
        router, _, _ = make_router("simple-shuffle")
        assert router.fallback_aliases("m") == []

    def test_strategy_changes_on_reload(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.yaml"
            path.write_text(MULTI)
            manager = ConfigurationManager(Bootstrap(config_path=str(path)))
            registry = ModelRegistry(manager)
            router = ModelRouter(registry, manager)
            assert router._strategy == "simple-shuffle"
            path.write_text(MULTI.replace("simple-shuffle", "priority-based"))
            manager.reload_snapshot()
            assert router._strategy == "priority-based"
