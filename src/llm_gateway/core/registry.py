"""Model and provider registries.

The :class:`ModelRegistry` is the derived view of the configuration snapshot:
it turns the flat ``model_list`` into alias -> deployments lookups used by
routing and model listing. The :class:`ProviderRegistry` maps provider types
to adapter classes and is populated at application construction time.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from llm_gateway.core.configuration import ConfigSnapshot, ConfigurationManager, LiteLLMParams, ModelEntry
from llm_gateway.exceptions import ConfigurationError, ModelNotFoundError

__all__ = ["Deployment", "ModelRegistry", "ProviderRegistry"]


@dataclass(frozen=True)
class Deployment:
    """One concrete upstream deployment of a model alias.

    Attributes:
        id: Stable identifier (alias, upstream model and base URL).
        alias: The client-facing model name.
        upstream_model: The model identifier sent to the provider.
        provider_type: ``"anthropic"``, ``"openai"`` or ``"openai_compatible"``.
        params: The deployment's upstream parameters.
        priority: Routing priority (higher wins under priority-based routing).
        weight: Routing weight (weighted routing).
        info: Extra model metadata from configuration.
    """

    id: str
    alias: str
    upstream_model: str
    provider_type: str
    params: LiteLLMParams
    priority: int = 0
    weight: int = 1
    info: dict[str, Any] | None = None


class ModelRegistry:
    """Alias-to-deployment lookup rebuilt atomically on configuration reloads."""

    def __init__(self, config_manager: ConfigurationManager) -> None:
        self._config_manager = config_manager
        self._deployments: dict[str, tuple[Deployment, ...]] = {}
        self._aliases: tuple[str, ...] = ()
        self.rebuild(config_manager.snapshot)
        config_manager.on_reload(self.rebuild)

    def rebuild(self, snapshot: ConfigSnapshot) -> None:
        """Rebuild internal tables from ``snapshot`` (called on every reload)."""
        table: dict[str, list[Deployment]] = {}
        for entry in snapshot.config.model_list:
            deployment = self._build_deployment(entry)
            table.setdefault(entry.model_name, []).append(deployment)
        self._deployments = {alias: tuple(items) for alias, items in table.items()}
        self._aliases = tuple(sorted(self._deployments))

    @staticmethod
    def _build_deployment(entry: ModelEntry) -> Deployment:
        params = entry.litellm_params
        provider_type = params.provider_type
        base = params.api_base or "default"
        return Deployment(
            id=f"{entry.model_name}:{params.upstream_model}@{base}",
            alias=entry.model_name,
            upstream_model=params.upstream_model,
            provider_type=provider_type,
            params=params,
            priority=entry.priority,
            weight=entry.weight,
            info=dict(entry.model_info) or None,
        )

    # --- lookups ---------------------------------------------------------------

    @property
    def aliases(self) -> tuple[str, ...]:
        """All registered model aliases, sorted."""
        return self._aliases

    def deployments_for(self, alias: str) -> tuple[Deployment, ...]:
        """Return all deployments registered under ``alias``.

        Raises:
            ModelNotFoundError: If the alias is unknown.
        """
        found = self._deployments.get(alias)
        if not found:
            raise ModelNotFoundError(
                f"model '{alias}' is not registered; available models: {', '.join(self._aliases) or '(none)'}"
            )
        return found

    def has_alias(self, alias: str) -> bool:
        """Whether ``alias`` is registered."""
        return alias in self._deployments

    def deployment_by_id(self, deployment_id: str) -> Deployment | None:
        """Return the deployment with ``deployment_id`` if present."""
        for deployments in self._deployments.values():
            for deployment in deployments:
                if deployment.id == deployment_id:
                    return deployment
        return None

    def catalog(self, allowed_models: frozenset[str] | None = None) -> list[dict[str, Any]]:
        """OpenAI-style catalog entries for ``GET /v1/models``.

        Args:
            allowed_models: When given, restrict the catalog to these aliases.
        """
        entries = []
        for alias in self._aliases:
            if allowed_models is not None and alias not in allowed_models:
                continue
            deployments = self._deployments[alias]
            info = deployments[0].info or {}
            entries.append(
                {
                    "id": alias,
                    "object": "model",
                    "created": 0,
                    "owned_by": "llm-gateway",
                    "deployments": len(deployments),
                    "mode": info.get("mode", "chat"),
                }
            )
        return entries


T = TypeVar("T")


class ProviderRegistry:
    """Maps provider type names to adapter factories."""

    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], Any]] = {}

    def register(self, provider_type: str, factory: Callable[[], T]) -> None:
        """Register ``factory`` as the adapter factory for ``provider_type``."""
        self._factories[provider_type] = factory

    def adapter_for(self, provider_type: str) -> Any:
        """Return the adapter registered for ``provider_type``.

        Raises:
            ConfigurationError: If the provider type is unknown.
        """
        factory = self._factories.get(provider_type)
        if factory is None:
            raise ConfigurationError(f"no provider adapter registered for type '{provider_type}'")
        return factory()

    def __contains__(self, provider_type: object) -> bool:
        return provider_type in self._factories
