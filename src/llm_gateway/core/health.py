"""Provider health tracking.

The :class:`HealthManager` keeps one circuit breaker per deployment, records
recent failures, and aggregates liveness/readiness/overall reports consumed
by the operational API. Health is derived passively from request outcomes —
no background probing traffic is generated — and half-open probes performed
by the gateway double as active recovery checks.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from llm_gateway.core.resilience import CircuitBreaker, CircuitState

if TYPE_CHECKING:
    from llm_gateway.core.configuration import ConfigSnapshot

from llm_gateway.core.configuration import ConfigurationManager
from llm_gateway.core.registry import ModelRegistry

__all__ = ["HealthManager"]


class HealthManager:
    """Tracks deployment health via circuit breakers and recent failures."""

    def __init__(self, registry: ModelRegistry, config_manager: ConfigurationManager) -> None:
        self._registry = registry
        self._config_manager = config_manager
        self._breakers: dict[str, CircuitBreaker] = {}
        self._last_error: dict[str, str] = {}
        self.rebuild(config_manager.snapshot)
        config_manager.on_reload(self._on_reload)

    def rebuild(self, snapshot: ConfigSnapshot) -> None:
        """Create breakers for all deployments of the snapshot (keeping state)."""
        settings = snapshot.config.router_settings
        for alias in registry_aliases(self._registry):
            for deployment in self._registry.deployments_for(alias):
                if deployment.id not in self._breakers:
                    self._breakers[deployment.id] = CircuitBreaker(
                        name=deployment.id,
                        failure_threshold=settings.allowed_fails,
                        reset_timeout=settings.cooldown_time,
                    )

    def _on_reload(self, snapshot: ConfigSnapshot) -> None:
        self.rebuild(snapshot)

    # --- recording -------------------------------------------------------------

    def record_success(self, deployment_id: str) -> None:
        """Record a successful attempt against a deployment."""
        breaker = self._breakers.get(deployment_id)
        if breaker is not None:
            breaker.record_success()
        self._last_error.pop(deployment_id, None)

    def record_failure(self, deployment_id: str, error: str) -> None:
        """Record a failed attempt; trips the breaker at the threshold."""
        breaker = self._breakers.get(deployment_id)
        if breaker is not None:
            breaker.record_failure()
        self._last_error[deployment_id] = error

    def reserve_probe(self, deployment_id: str) -> bool:
        """Claim the half-open probe slot for a deployment, if any."""
        breaker = self._breakers.get(deployment_id)
        if breaker is None:
            return True
        return breaker.reserve_probe()

    # --- reporting ---------------------------------------------------------------

    def breakers(self) -> dict[str, CircuitBreaker]:
        """All circuit breakers keyed by deployment id."""
        return dict(self._breakers)

    def deployment_health(self) -> dict[str, dict[str, object]]:
        """Per-deployment health entries for the health report."""
        report: dict[str, dict[str, object]] = {}
        for deployment_id, breaker in self._breakers.items():
            entry: dict[str, object] = {"state": breaker.state.value}
            if breaker.state is CircuitState.CLOSED:
                entry["status"] = "healthy"
            elif breaker.state is CircuitState.HALF_OPEN:
                entry["status"] = "recovering"
            else:
                entry["status"] = "unhealthy"
            error = self._last_error.get(deployment_id)
            if error:
                entry["last_error"] = error
            report[deployment_id] = entry
        return report

    def readiness(self) -> tuple[bool, dict[str, object]]:
        """Whether the gateway can accept traffic now, plus detail.

        Readiness fails when there are no models registered or every
        deployment's breaker is open (all upstreams tripped).
        """
        details: dict[str, object] = {
            "models": len(self._registry.aliases),
            "deployment_states": {d: b.state.value for d, b in self._breakers.items()},
        }
        if not self._registry.aliases:
            return False, {**details, "reason": "no models configured"}
        open_breakers = [d for d, b in self._breakers.items() if b.state is CircuitState.OPEN]
        if self._breakers and len(open_breakers) == len(self._breakers):
            return False, {**details, "reason": "all deployments have open circuits"}
        return True, details

    def overall(self) -> tuple[str, dict[str, object]]:
        """Aggregate status string plus per-deployment detail.

        Returns:
            ``("healthy" | "degraded" | "unhealthy", detail)``
        """
        ready, detail = self.readiness()
        states = [b.state for b in self._breakers.values()]
        if not self._registry.aliases:
            return "unhealthy", detail
        if states and all(s is CircuitState.OPEN for s in states):
            return "unhealthy", detail
        if any(s is not CircuitState.CLOSED for s in states) or not ready:
            return "degraded", detail
        return "healthy", detail


def registry_aliases(registry: ModelRegistry) -> tuple[str, ...]:
    """All aliases of ``registry`` (small helper to avoid importing elsewhere)."""
    return registry.aliases
