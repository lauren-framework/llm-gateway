"""Application entry points: ``create_app`` builds the Lauren application and
``run`` serves it with uvicorn.

Environment variables:

* ``GATEWAY_CONFIG`` — path of the YAML configuration (default ``litellm.yaml``).
* ``GATEWAY_HOST`` — bind address (default ``0.0.0.0``).
* ``GATEWAY_PORT`` — bind port (default ``4000``).
"""
from __future__ import annotations

import os
from typing import Any

from lauren import LaurenFactory, use_value

from llm_gateway.application.middleware.error_handlers import FrameworkErrorHandler, GatewayErrorHandler
from llm_gateway.application.middleware.observability import AccessLogMiddleware, RequestContextMiddleware
from llm_gateway.application.modules import AppModule
from llm_gateway.core.configuration import Bootstrap

__all__ = ["create_app", "run"]


def create_app(
    config_path: str | None = None,
    *,
    config_text: str | None = None,
    overrides: dict[str, Any] | None = None,
    transport_factory: Any = None,
    **factory_kwargs: Any,
) -> Any:
    """Build the gateway application.

    Args:
        config_path: YAML configuration file path. Defaults to ``GATEWAY_CONFIG``
            or ``litellm.yaml`` in the working directory.
        config_text: Raw YAML text (overrides ``config_path`` when given; used
            primarily by tests).
        overrides: ``{"dotted.path": value}`` configuration overrides.
        transport_factory: Optional ``httpx`` transport factory for tests.
        **factory_kwargs: Extra arguments forwarded to ``LaurenFactory.create``.

    Returns:
        The compiled Lauren application (an ASGI callable).
    """
    if config_path is None and config_text is None:
        config_path = os.environ.get("GATEWAY_CONFIG", "litellm.yaml")
    bootstrap = Bootstrap(
        config_path=config_path,
        config_text=config_text,
        overrides=overrides,
        transport_factory=transport_factory,
    )
    kwargs: dict[str, Any] = {
        "global_providers": [use_value(provide=Bootstrap, value=bootstrap)],
        "global_exception_handlers": [GatewayErrorHandler, FrameworkErrorHandler],
        "global_middlewares": [RequestContextMiddleware, AccessLogMiddleware],
        "max_body_size": factory_kwargs.pop("max_body_size", 16 * 1024 * 1024),
        "openapi_url": factory_kwargs.pop("openapi_url", "/openapi.json"),
        "docs_url": factory_kwargs.pop("docs_url", None),
    }
    kwargs.update(factory_kwargs)
    lauren_app = LaurenFactory.create(AppModule, **kwargs)
    _register_shutdown_cleanup(lauren_app)
    return lauren_app


def _register_shutdown_cleanup(lauren_app: Any) -> None:
    """Close pooled upstream clients and the operational store on shutdown."""

    async def _close_resources() -> None:
        from llm_gateway.core.store import OperationalStore
        from llm_gateway.providers.manager import ProviderManager

        try:
            manager = await lauren_app.container.resolve(ProviderManager)
        except Exception:  # noqa: BLE001 - shutdown must never raise
            return
        await manager.aclose()
        try:
            store = await lauren_app.container.resolve(OperationalStore)
            store.close()
        except Exception:  # noqa: BLE001
            pass

    lauren_app.on_shutdown(_close_resources)


def run() -> None:
    """Serve the gateway with uvicorn (the ``llm-gateway`` console script)."""
    import uvicorn

    config_path = os.environ.get("GATEWAY_CONFIG", "litellm.yaml")
    host = os.environ.get("GATEWAY_HOST", "0.0.0.0")
    port = int(os.environ.get("GATEWAY_PORT", "4000"))
    app = create_app(config_path=config_path)
    uvicorn.run(app, host=host, port=port, log_level="info")


def __getattr__(name: str) -> Any:
    """Lazily expose ``app`` for ``uvicorn llm_gateway.main:app``.

    The application is built on first attribute access so importing the
    module never requires a configuration file.
    """
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":  # pragma: no cover
    run()
