"""Application module wiring (metadata-first composition root).

Core services live in ``llm_gateway.core`` and ``llm_gateway.providers``
and are deliberately framework-independent: they are plain classes
constructed through DI via ``use_class`` bindings, so the core layer never
imports Lauren. The application layer (controllers, guards, middleware)
uses Lauren decorators. The dependency graph is resolved once at
application construction — misconfiguration fails at startup.
"""
from __future__ import annotations

from lauren import module, use_class

from llm_gateway.application.controllers.anthropic import AnthropicController
from llm_gateway.application.controllers.openai import OpenAIController
from llm_gateway.application.controllers.operational import AdminOpsController, PublicOpsController
from llm_gateway.core.authentication import VirtualKeyStore
from llm_gateway.core.configuration import ConfigurationManager
from llm_gateway.core.credentials import CredentialManager
from llm_gateway.core.gateway import Gateway
from llm_gateway.core.health import HealthManager
from llm_gateway.core.logging import GatewayLogger
from llm_gateway.core.metrics import MetricsManager
from llm_gateway.core.registry import ModelRegistry
from llm_gateway.core.router import ModelRouter
from llm_gateway.core.store import OperationalStore
from llm_gateway.core.streaming import StreamManager
from llm_gateway.providers.manager import ProviderManager

__all__ = ["AppModule"]


@module(
    controllers=[
        AnthropicController,
        OpenAIController,
        PublicOpsController,
        AdminOpsController,
    ],
    providers=[
        # Core services (framework-independent classes, built via DI).
        use_class(provide=ConfigurationManager, use=ConfigurationManager),
        use_class(provide=CredentialManager, use=CredentialManager),
        use_class(provide=VirtualKeyStore, use=VirtualKeyStore),
        use_class(provide=OperationalStore, use=OperationalStore),
        use_class(provide=ModelRegistry, use=ModelRegistry),
        use_class(provide=ModelRouter, use=ModelRouter),
        use_class(provide=HealthManager, use=HealthManager),
        use_class(provide=MetricsManager, use=MetricsManager),
        use_class(provide=StreamManager, use=StreamManager),
        use_class(provide=ProviderManager, use=ProviderManager),
        use_class(provide=Gateway, use=Gateway),
        use_class(provide=GatewayLogger, use=GatewayLogger),
    ],
)
class AppModule:
    """Root module: every service and controller of the gateway."""
