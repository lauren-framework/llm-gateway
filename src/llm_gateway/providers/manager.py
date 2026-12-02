"""Provider instance management and upstream HTTP communication.

The :class:`ProviderManager` owns one connection-pooled ``httpx.AsyncClient``
per deployment (created lazily, closed on shutdown), applies per-deployment
timeouts and TLS settings, executes non-streaming and streaming requests, and
normalizes every transport- or provider-level failure into the gateway error
taxonomy.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

from llm_gateway.core.configuration import Bootstrap, ConfigurationManager
from llm_gateway.core.registry import Deployment, ProviderRegistry
from llm_gateway.exceptions import (
    ProviderError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from llm_gateway.models.canonical import CanonicalRequest
from llm_gateway.providers.anthropic import AnthropicProvider
from llm_gateway.providers.base import ProviderAdapter, UpstreamRequest
from llm_gateway.providers.openai import OpenAIProvider
from llm_gateway.providers.openai_compatible import OpenAICompatibleProvider

__all__ = ["ProviderManager"]

CONNECT_TIMEOUT = 10.0
WRITE_TIMEOUT = 120.0
POOL_TIMEOUT = 10.0


class ProviderManager:
    """Executes upstream requests on behalf of the gateway."""

    def __init__(self, config_manager: ConfigurationManager, bootstrap: Bootstrap) -> None:
        self._config_manager = config_manager
        self._bootstrap = bootstrap
        self._clients: dict[str, httpx.AsyncClient] = {}
        self._registry = ProviderRegistry()
        self._registry.register("anthropic", AnthropicProvider)
        self._registry.register("openai", OpenAIProvider)
        self._registry.register("openai_compatible", OpenAICompatibleProvider)

    # --- adapters ----------------------------------------------------------------

    def adapter_for(self, provider_type: str) -> ProviderAdapter:
        """Return the adapter instance for ``provider_type``.

        Raises:
            ConfigurationError: If the provider type has no registered adapter.
        """
        return self._registry.adapter_for(provider_type)

    # --- clients --------------------------------------------------------------------

    def _timeout_for(self, deployment: Deployment) -> httpx.Timeout:
        request_timeout = self._config_manager.config.litellm_settings.request_timeout
        read = deployment.params.timeout or request_timeout
        return httpx.Timeout(connect=CONNECT_TIMEOUT, read=read, write=WRITE_TIMEOUT, pool=POOL_TIMEOUT)

    def _client_for(self, deployment: Deployment) -> httpx.AsyncClient:
        client = self._clients.get(deployment.id)
        if client is None:
            factory: Callable[[], Any] | None = self._bootstrap.transport_factory
            transport = factory(deployment) if factory else None
            client = httpx.AsyncClient(
                timeout=self._timeout_for(deployment),
                verify=deployment.params.verify,
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
                transport=transport,
            )
            self._clients[deployment.id] = client
        return client

    def close_deployment(self, deployment_id: str) -> None:
        """Close and forget the pooled client for ``deployment_id`` (if any)."""
        client = self._clients.pop(deployment_id, None)
        if client is not None:
            import asyncio

            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return
            asyncio.create_task(client.aclose())

    async def aclose(self) -> None:
        """Close every pooled upstream client (graceful shutdown)."""
        clients = list(self._clients.values())
        self._clients.clear()
        for client in clients:
            await client.aclose()

    # --- request building ---------------------------------------------------------------

    def _resolve_timeout(self, deployment: Deployment, upreq: UpstreamRequest) -> float:
        return upreq.timeout

    def build_request(
        self,
        deployment: Deployment,
        request: CanonicalRequest,
        *,
        kind: str = "chat",
    ) -> tuple[ProviderAdapter, UpstreamRequest]:
        """Build the upstream request for ``deployment``.

        Args:
            deployment: The selected deployment.
            request: The canonical request.
            kind: ``"chat"`` or ``"count_tokens"``.
        """
        adapter = self.adapter_for(deployment.provider_type)
        settings = self._config_manager.config.litellm_settings
        if kind == "count_tokens":
            upreq = adapter.build_count_tokens_request(request, deployment, timeout=settings.request_timeout)
        else:
            upreq = adapter.build_chat_request(
                request,
                deployment,
                timeout=deployment.params.timeout or settings.request_timeout,
                drop_params=settings.drop_params,
            )
        return adapter, upreq

    # --- execution --------------------------------------------------------------------

    async def execute(
        self,
        deployment: Deployment,
        adapter: ProviderAdapter,
        upreq: UpstreamRequest,
    ) -> dict[str, Any]:
        """Perform a non-streaming upstream call and return decoded JSON.

        Raises:
            UpstreamTimeoutError: On read/connect timeout.
            UpstreamUnavailableError: On connection failures.
            ProviderError: On non-2xx upstream responses or undecodable bodies.
        """
        client = self._client_for(deployment)
        try:
            response = await client.post(
                upreq.url,
                json=upreq.payload,
                headers=upreq.headers,
                timeout=upreq.timeout,
            )
        except (httpx.TimeoutException, httpx.PoolTimeout) as exc:
            raise UpstreamTimeoutError(
                f"upstream request to '{deployment.alias}' timed out: {type(exc).__name__}"
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamUnavailableError(
                f"upstream request to '{deployment.alias}' failed: {type(exc).__name__}"
            ) from exc

        body = response.content
        try:
            payload = json.loads(body) if body else None
        except ValueError:
            payload = None

        if response.status_code >= 400:
            raise adapter.normalize_error(
                response.status_code, payload, response.headers, provider=adapter.name
            )
        if payload is None:
            raise ProviderError(
                f"upstream returned an undecodable response body for '{deployment.alias}'",
                upstream_status=502,
                provider=adapter.name,
            )
        return payload

    async def open_stream(
        self,
        deployment: Deployment,
        adapter: ProviderAdapter,
        upreq: UpstreamRequest,
    ) -> httpx.Response:
        """Open a streaming upstream response (caller must ``aclose()`` it).

        Uses ``httpx`` streaming mode so the response body is never buffered:
        bytes flow through this manager as the provider produces them.

        Raises:
            UpstreamTimeoutError: On connect/read timeout before the headers
                arrived.
            UpstreamUnavailableError: On connection failures.
            ProviderError: On non-2xx upstream responses.
        """
        client = self._client_for(deployment)
        request = client.build_request(
            "POST",
            upreq.url,
            json=upreq.payload,
            headers=upreq.headers,
            timeout=upreq.timeout,
        )
        try:
            response = await client.send(request, stream=True)
        except (httpx.TimeoutException, httpx.PoolTimeout) as exc:
            raise UpstreamTimeoutError(
                f"upstream stream to '{deployment.alias}' timed out: {type(exc).__name__}"
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamUnavailableError(
                f"upstream stream to '{deployment.alias}' failed: {type(exc).__name__}"
            ) from exc
        if response.status_code >= 400:
            try:
                await response.aread()
                try:
                    payload = json.loads(response.content) if response.content else None
                except ValueError:
                    payload = None
            finally:
                await response.aclose()
            raise adapter.normalize_error(
                response.status_code, payload, response.headers, provider=adapter.name
            )
        return response

    async def execute_embeddings(
        self,
        deployment: Deployment,
        upreq: UpstreamRequest,
    ) -> dict[str, Any]:
        """Perform an embeddings upstream call and return decoded JSON."""
        client = self._client_for(deployment)
        try:
            response = await client.post(
                upreq.url,
                json=upreq.payload,
                headers=upreq.headers,
                timeout=upreq.timeout,
            )
        except (httpx.TimeoutException, httpx.PoolTimeout) as exc:
            raise UpstreamTimeoutError(
                f"embeddings request to '{deployment.alias}' timed out"
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamUnavailableError(
                f"embeddings request to '{deployment.alias}' failed: {type(exc).__name__}"
            ) from exc
        try:
            payload = json.loads(response.content) if response.content else None
        except ValueError:
            payload = None
        if response.status_code >= 400:
            adapter = self.adapter_for(deployment.provider_type)
            raise adapter.normalize_error(
                response.status_code, payload, response.headers, provider=adapter.name
            )
        if payload is None:
            raise ProviderError(
                f"upstream returned an undecodable embeddings response for '{deployment.alias}'",
                upstream_status=502,
            )
        return payload
