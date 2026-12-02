"""Unit tests: model registry and provider registry."""
from __future__ import annotations

import pytest

from llm_gateway.core.configuration import Bootstrap, ConfigurationManager
from llm_gateway.core.registry import ModelRegistry, ProviderRegistry
from llm_gateway.exceptions import ConfigurationError, ModelNotFoundError

CONFIG = """
model_list:
  - model_name: gpt-6-luna
    priority: 5
    weight: 2
    model_info: {mode: chat}
    litellm_params:
      model: anthropic/gpt-6-luna
      api_base: http://a
  - model_name: gpt-6-luna
    litellm_params:
      model: openai/gpt-6-luna
      api_base: http://b/v1
  - model_name: fast
    litellm_params:
      model: openai/fast
      api_base: http://b/v1
"""


def make_registry() -> tuple[ModelRegistry, ConfigurationManager]:
    manager = ConfigurationManager(Bootstrap(config_text=CONFIG))
    return ModelRegistry(manager), manager


class TestModelRegistry:
    def test_aliases_sorted(self) -> None:
        registry, _ = make_registry()
        assert registry.aliases == ("fast", "gpt-6-luna")

    def test_deployments_for_alias(self) -> None:
        registry, _ = make_registry()
        deployments = registry.deployments_for("gpt-6-luna")
        assert len(deployments) == 2
        assert {d.provider_type for d in deployments} == {"anthropic", "openai"}

    def test_unknown_alias_raises_model_not_found(self) -> None:
        registry, _ = make_registry()
        with pytest.raises(ModelNotFoundError, match="not registered"):
            registry.deployments_for("nope")

    def test_has_alias(self) -> None:
        registry, _ = make_registry()
        assert registry.has_alias("fast")
        assert not registry.has_alias("slow")

    def test_deployment_by_id(self) -> None:
        registry, _ = make_registry()
        deployment = registry.deployments_for("gpt-6-luna")[0]
        found = registry.deployment_by_id(deployment.id)
        assert found is deployment
        assert registry.deployment_by_id("bogus") is None

    def test_deployment_metadata_carried(self) -> None:
        registry, _ = make_registry()
        deployment = registry.deployments_for("gpt-6-luna")[0]
        assert deployment.weight == 2
        assert deployment.info == {"mode": "chat"}

    def test_catalog_lists_aliases(self) -> None:
        registry, _ = make_registry()
        catalog = registry.catalog()
        assert [entry["id"] for entry in catalog] == ["fast", "gpt-6-luna"]
        assert catalog[1]["deployments"] == 2

    def test_catalog_respects_allowed_models(self) -> None:
        registry, _ = make_registry()
        catalog = registry.catalog(frozenset(["fast"]))
        assert [entry["id"] for entry in catalog] == ["fast"]

    def test_rebuild_on_config_reload(self) -> None:
        registry, manager = make_registry()
        manager.reload_snapshot()  # same config, rebuild keeps entries
        assert registry.has_alias("fast")


class TestProviderRegistry:
    def test_register_and_adapter_for(self) -> None:
        registry = ProviderRegistry()
        registry.register("fake", lambda: object())
        assert "fake" in registry
        assert isinstance(registry.adapter_for("fake"), object)

    def test_unknown_provider_type(self) -> None:
        registry = ProviderRegistry()
        assert "nope" not in registry
        with pytest.raises(ConfigurationError, match="no provider adapter"):
            registry.adapter_for("nope")
