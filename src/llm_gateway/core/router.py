"""Model routing: alias resolution, load balancing, failover, fallbacks.

The router distinguishes between:

* **aliases** exposed to clients (``model_name``),
* **deployments** (individual ``model_list`` entries with provider, upstream
  model id and endpoint),
* **strategies** that order deployments per request (priority, round-robin,
  weighted, simple-shuffle).

Every strategy yields an ordered candidate list filtered by circuit-breaker
health; on retry, already-failed deployments are excluded, which yields
automatic failover across deployments. When every deployment of an alias is
exhausted, configured fallback models are attempted next.
"""
from __future__ import annotations

import random
from typing import TYPE_CHECKING

from llm_gateway.core.configuration import ConfigurationManager
from llm_gateway.core.registry import Deployment, ModelRegistry
from llm_gateway.exceptions import ConfigurationError, NoHealthyDeploymentError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from llm_gateway.core.configuration import ConfigSnapshot
    from llm_gateway.core.registry import ModelRegistry
    from llm_gateway.core.resilience import CircuitBreaker

__all__ = ["ModelRouter"]


class ModelRouter:
    """Selects deployments for a model alias according to the routing strategy."""

    def __init__(
        self,
        registry: ModelRegistry,
        config_manager: ConfigurationManager,
        random_source: random.Random | None = None,
    ) -> None:
        self._registry = registry
        self._config_manager = config_manager
        self._random = random_source or random.Random()
        self._strategy = self._config_manager.config.router_settings.routing_strategy
        self._round_robin_counters: dict[str, int] = {}
        self._config_manager.on_reload(self._on_reload)

    def _on_reload(self, snapshot: ConfigSnapshot) -> None:
        self._strategy = snapshot.config.router_settings.routing_strategy

    # --- candidate ordering ----------------------------------------------------

    def _ordered_candidates(self, alias: str) -> list[Deployment]:
        deployments = list(self._registry.deployments_for(alias))
        if self._strategy == "priority-based":
            deployments.sort(key=lambda d: (-d.priority, d.id))
        elif self._strategy == "round-robin":
            counter = self._round_robin_counters.get(alias, 0)
            self._round_robin_counters[alias] = counter + 1
            offset = counter % len(deployments)
            deployments = deployments[offset:] + deployments[:offset]
        elif self._strategy == "weighted":
            deployments = self._weighted_order(deployments)
        else:  # simple-shuffle
            self._random.shuffle(deployments)
        return deployments

    def _weighted_order(self, deployments: list[Deployment]) -> list[Deployment]:
        remaining = list(deployments)
        ordered: list[Deployment] = []
        pool = {d.id: d.weight for d in remaining}
        while remaining:
            total = sum(pool[d.id] for d in remaining)
            pick = self._random.uniform(0, total)
            upto = 0.0
            for deployment in remaining:
                upto += pool[deployment.id]
                if upto >= pick:
                    ordered.append(deployment)
                    remaining.remove(deployment)
                    break
            else:  # pragma: no cover - float rounding safety net
                ordered.append(remaining.pop())
        return ordered

    # --- selection ---------------------------------------------------------------

    def select_candidates(
        self,
        alias: str,
        *,
        breakers: dict[str, CircuitBreaker] | None = None,
    ) -> list[Deployment]:
        """Strategy-ordered deployments of ``alias`` filtered by health.

        Deployments whose circuit breaker is open are skipped; when every
        breaker is open the result is empty.
        """
        candidates = self._ordered_candidates(alias)
        breakers = breakers or {}
        usable = []
        for deployment in candidates:
            breaker = breakers.get(deployment.id)
            if breaker is not None and not breaker.is_available():
                continue
            usable.append(deployment)
        return usable

    def select(
        self,
        alias: str,
        *,
        exclude: Sequence[str] = (),
        breakers: dict[str, CircuitBreaker] | None = None,
    ) -> Deployment:
        """Pick the next healthy deployment for ``alias``.

        Args:
            alias: The client-facing model alias.
            exclude: Deployment ids already tried and failed for this request.
            breakers: Circuit breakers keyed by deployment id; deployments
                whose breaker is not available are skipped.

        Returns:
            The selected deployment.

        Raises:
            ModelNotFoundError: If the alias is unknown.
            NoHealthyDeploymentError: If no deployment is currently usable.
        """
        excluded = set(exclude)
        usable = [d for d in self.select_candidates(alias, breakers=breakers) if d.id not in excluded]
        if not usable:
            raise NoHealthyDeploymentError(
                f"no healthy deployment available for model '{alias}'"
                + (f" (tried {len(excluded)})" if excluded else "")
            )
        return usable[0]

    # --- fallbacks -----------------------------------------------------------------

    def fallback_aliases(self, alias: str) -> list[str]:
        """Configured fallback model aliases for ``alias`` (exact, then wildcard)."""
        fallbacks_config = self._config_manager.config.router_settings.fallbacks
        exact: list[str] = []
        wildcard: list[str] = []
        for item in fallbacks_config:
            if not isinstance(item, dict):
                raise ConfigurationError("router_settings.fallbacks entries must be mappings")
            for key, values in item.items():
                targets = [v for v in values if isinstance(v, str)] if isinstance(values, list) else []
                if key == alias:
                    exact.extend(targets)
                elif key == "*":
                    wildcard.extend(targets)
        seen: set[str] = set()
        result: list[str] = []
        for candidate in [*exact, *wildcard]:
            if candidate != alias and candidate not in seen and self._registry.has_alias(candidate):
                seen.add(candidate)
                result.append(candidate)
        return result
