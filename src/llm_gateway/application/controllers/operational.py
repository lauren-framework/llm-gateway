"""Operational API surface.

Public endpoints (no authentication): ``/``, ``/health``,
``/health/liveliness``, ``/health/readiness``. Administrative endpoints
(master key or admin virtual key): ``/metrics``, ``/config``,
``POST /config/reload``.

``/config`` renders a fully redacted configuration snapshot — API keys never
appear, in any form.
"""
from __future__ import annotations

from lauren import Response, controller, get, post, use_guards

from llm_gateway.application.guards.auth import AdminGuard, ApiKeyGuard
from llm_gateway.core.configuration import ConfigurationManager
from llm_gateway.core.gateway import Gateway
from llm_gateway.core.health import HealthManager
from llm_gateway.core.metrics import MetricsManager
from llm_gateway.core.store import OperationalStore
from llm_gateway.exceptions import ConfigurationError, GatewayError

__all__ = ["PublicOpsController", "AdminOpsController"]


@controller("", tags=["operational"])
class PublicOpsController:
    """Public operational endpoints (no authentication)."""

    def __init__(
        self,
        gateway: Gateway,
        health: HealthManager,
        config_manager: ConfigurationManager,
    ) -> None:
        self._gateway = gateway
        self._health = health
        self._config = config_manager

    @get("/")
    async def root(self) -> Response:
        """Service banner with gateway and configuration versions."""
        return Response.json(
            {
                "service": "llm-gateway",
                "status": "running",
                "config_version": self._config.snapshot.version,
                "models": len(self._gateway.models_catalog()),
            }
        )

    @get("/health")
    async def health(self) -> Response:
        """Aggregate health report with per-deployment detail."""
        status, detail = self._health.overall()
        status_code = 200 if status != "unhealthy" else 503
        return Response.json(
            {"status": status, "deployments": self._health.deployment_health(), **detail},
            status=status_code,
        )

    @get("/health/liveliness")
    async def liveliness(self) -> Response:
        """Liveness probe: the process is up and handling requests."""
        return Response.json({"status": "alive"})

    @get("/health/readiness")
    async def readiness(self) -> Response:
        """Readiness probe: configuration loaded and deployments usable."""
        ready, detail = self._health.readiness()
        return Response.json(
            {"status": "ready" if ready else "not_ready", **detail},
            status=200 if ready else 503,
        )


@controller("", tags=["operational"])
@use_guards(ApiKeyGuard, AdminGuard)
class AdminOpsController:
    """Administrative operational endpoints (authentication required)."""

    def __init__(
        self,
        metrics: MetricsManager,
        health: HealthManager,
        config_manager: ConfigurationManager,
        store: OperationalStore,
        gateway: Gateway,
    ) -> None:
        self._metrics = metrics
        self._health = health
        self._config = config_manager
        self._store = store
        self._gateway = gateway

    @get("/metrics")
    async def metrics(self) -> Response:
        """Prometheus-compatible metrics exposition."""
        body = self._metrics.render_prometheus(
            circuit_states={d: b.state.value for d, b in self._health.breakers().items()}
        )
        return Response.text(
            body,
            headers=_headers((("content-type", "text/plain; version=0.0.4; charset=utf-8"),)),
        )

    @get("/config")
    async def config(self) -> Response:
        """Redacted configuration snapshot (credentials masked)."""
        return Response.json(self._config.describe())

    @post("/config/reload")
    async def reload_config(self) -> Response:
        """Reload configuration from disk without restarting the gateway."""
        try:
            snapshot = self._config.reload()
            self._metrics.record_reload(success=True)
        except ConfigurationError as exc:
            self._metrics.record_reload(success=False)
            raise GatewayError(f"configuration reload failed: {exc.message}") from exc
        return Response.json(
            {
                "status": "reloaded",
                "version": snapshot.version,
                "models": len(self._gateway.models_catalog()),
            }
        )

    @get("/requests")
    async def requests(self) -> Response:
        """Recent request records (operational metadata only, when persistence is on)."""
        if not self._store.enabled:
            return Response.json({"object": "list", "data": [], "persistent": False})
        return Response.json(
            {"object": "list", "data": self._store.recent_requests(), "persistent": True}
        )


def _headers(items):
    from lauren.types import Headers

    return Headers(list(items))
