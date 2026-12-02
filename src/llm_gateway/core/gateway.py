"""Gateway orchestration: routing, retries, failover, concurrency.

The :class:`Gateway` is the single entry point controllers use. It:

1. gates dispatch on a dynamic concurrency limiter,
2. resolves the model alias to a healthy deployment (with strategy-aware
   ordering and failover across deployments),
3. executes attempts through the :class:`ProviderManager`, honoring the
   retry policy (never retrying once a streaming response has started),
4. records circuit-breaker outcomes, metrics and usage,
5. falls back to configured fallback models when an alias is exhausted.
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from llm_gateway.core.configuration import ConfigurationManager
from llm_gateway.core.health import HealthManager
from llm_gateway.core.metrics import MetricsManager
from llm_gateway.core.registry import Deployment, ModelRegistry
from llm_gateway.core.resilience import RetryPolicy
from llm_gateway.core.router import ModelRouter
from llm_gateway.core.store import OperationalStore, RequestRecord
from llm_gateway.core.streaming import StreamManager
from llm_gateway.exceptions import (
    ConcurrencyLimitError,
    ConfigurationError,
    GatewayError,
    NoHealthyDeploymentError,
    UpstreamUnavailableError,
)
from llm_gateway.models.canonical import CanonicalRequest, CanonicalResponse, CanonicalUsage
from llm_gateway.providers.manager import ProviderManager

__all__ = ["Gateway", "GatewayResponse", "GatewayStream"]


def _estimate_tokens(request: CanonicalRequest) -> int:
    """Rough token estimate (~4 characters per token) for non-Anthropic upstreams."""
    characters = len(request.system)
    for message in request.messages:
        characters += len(message.text)
    for tool in request.tools:
        characters += len(tool.name) + len(tool.description)
    return max(characters // 4, 1)


class DynamicConcurrencyLimiter:
    """A concurrency limiter whose limit follows configuration reloads.

    Waiting callers wake up when the limit is raised; a lowered limit only
    affects newly arriving requests.
    """

    def __init__(self, max_value: int) -> None:
        self._count = 0
        self._condition: asyncio.Condition = asyncio.Condition()
        self._max = max(1, max_value)
        self._notify_tasks: set[asyncio.Task[None]] = set()

    @property
    def active(self) -> int:
        """Number of currently admitted tasks."""
        return self._count

    @property
    def limit(self) -> int:
        """The configured maximum of concurrent requests."""
        return self._max

    def try_acquire(self) -> bool:
        """Acquire without waiting; ``False`` means the caller is rejected."""
        if self._count >= self._max:
            return False
        self._count += 1
        return True

    async def acquire(self, timeout: float = 10.0) -> bool:
        """Acquire, waiting up to ``timeout`` seconds for a slot."""
        deadline = time.monotonic() + timeout
        async with self._condition:
            while self._count >= self._max:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                try:
                    await asyncio.wait_for(self._condition.wait(), timeout=remaining)
                except TimeoutError:
                    return False
            self._count += 1
            return True

    def release(self) -> None:
        """Release a previously acquired slot and wake one waiter."""
        self._count = max(0, self._count - 1)

        async def _notify() -> None:
            async with self._condition:
                self._condition.notify()

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover - shutdown edge
            return
        task = loop.create_task(_notify())
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)


@dataclass
class GatewayResponse:
    """Non-streaming dispatch outcome.

    Attributes:
        payload: Client-facing JSON body (already transformed to the client
            protocol and with the model alias restored).
        usage: Token usage of the exchange.
        deployment: The deployment that served the request.
        headers: Upstream headers worth forwarding.
    """

    payload: dict[str, Any]
    usage: CanonicalUsage
    deployment: Deployment
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class GatewayStream:
    """Streaming dispatch outcome.

    Attributes:
        iterator: Async byte iterator of target-protocol SSE frames.
        deployment: The deployment serving the stream.
        headers: Upstream headers worth forwarding.
        model_alias: The alias to advertise in serialized frames.
    """

    iterator: AsyncIterator[bytes]
    deployment: Deployment
    headers: dict[str, str] = field(default_factory=dict)
    model_alias: str = ""


class Gateway:
    """Main orchestration service binding routing, providers and metrics."""

    def __init__(
        self,
        config_manager: ConfigurationManager,
        registry: ModelRegistry,
        router: ModelRouter,
        providers: ProviderManager,
        health: HealthManager,
        metrics: MetricsManager,
        streams: StreamManager,
        store: OperationalStore,
    ) -> None:
        self._config = config_manager
        self._registry = registry
        self._router = router
        self._providers = providers
        self._health = health
        self._metrics = metrics
        self._streams = streams
        self._store = store
        self._limiter = DynamicConcurrencyLimiter(
            config_manager.config.general_settings.max_concurrent_requests
        )

    # --- properties ---------------------------------------------------------------

    @property
    def limiter(self) -> DynamicConcurrencyLimiter:
        """The dynamic concurrency limiter (exposed for observability)."""
        return self._limiter

    # --- dispatch -------------------------------------------------------------------

    async def dispatch(
        self,
        request: CanonicalRequest,
        alias: str,
        *,
        client_protocol: str,
        response_shape: str = "chat",
    ) -> GatewayResponse | GatewayStream:
        """Dispatch a canonical request to the best available deployment.

        Args:
            request: The canonical request (``params.stream`` selects mode).
            alias: The client-facing model alias.
            client_protocol: ``"anthropic"`` or ``"openai"``.
            response_shape: ``"chat"`` or ``"completions"`` (legacy stream chunks).

        Returns:
            A :class:`GatewayResponse` for non-streaming requests or a
            :class:`GatewayStream` for streaming ones.
        """
        if not self._limiter.try_acquire():
            # Load shedding: reject promptly when the gateway is saturated.
            raise ConcurrencyLimitError()
        self._metrics.request_started()
        started = time.monotonic()
        try:
            if request.params.stream:
                # The concurrency slot stays held for the whole stream lifetime;
                # _finish_stream releases it when the last byte is sent (or the
                # client disconnects).
                return await self._dispatch_stream(request, alias, client_protocol, started, response_shape)
            return await self._dispatch_json(request, alias, client_protocol, started, response_shape)
        finally:
            if not request.params.stream:
                self._metrics.request_finished()
                self._limiter.release()

    # --- shared attempt loop ----------------------------------------------------------

    def _next_deployment(self, alias: str, tried: set[str], fallbacks: list[str]):
        """Pick the next deployment for the current attempt.

        Selection order per attempt:

        1. healthy deployments of the current alias not yet tried (failover),
        2. when everything untried is exhausted, fallback models are taken
           from ``fallbacks`` (which this method mutates as it consumes),
        3. otherwise a healthy deployment is retried (bounded by the retry
           budget),
        4. when nothing is healthy at all, ``None`` is returned and the
           caller decides whether the last provider error should surface.

        Raises:
            NoHealthyDeploymentError: when nothing is healthy and no
                fallback remains.
        """
        candidates = self._router.select_candidates(alias, breakers=self._health.breakers())
        untried = [d for d in candidates if d.id not in tried]
        if untried:
            return untried[0]
        if fallbacks:
            next_alias = fallbacks.pop(0)
            fresh = self._router.select_candidates(next_alias, breakers=self._health.breakers())
            if fresh:
                return fresh[0]
            return None
        if candidates:
            return candidates[0]
        return None

    async def _dispatch_json(
        self,
        request: CanonicalRequest,
        alias: str,
        client_protocol: str,
        started: float,
        response_shape: str = "chat",
    ) -> GatewayResponse:
        retry = self._retry_policy()
        tried: set[str] = set()
        fallbacks = self._router.fallback_aliases(alias)
        last_error: GatewayError | None = None
        attempt = 0

        while attempt < retry.attempts:
            deployment = self._next_deployment(alias, tried, fallbacks)
            if deployment is None:
                raise last_error or NoHealthyDeploymentError(
                    f"no healthy deployment available for model '{alias}'"
                )
            if not self._health.reserve_probe(deployment.id):
                tried.add(deployment.id)
                continue
            adapter, upreq = self._providers.build_request(deployment, request)
            try:
                payload = await self._providers.execute(deployment, adapter, upreq)
            except GatewayError as exc:
                last_error = self._on_failure(deployment, exc)
                tried.add(deployment.id)
                attempt += 1
                if attempt >= retry.attempts or not retry.is_retryable(exc):
                    raise
                await asyncio.sleep(retry.delay(attempt - 1))
                continue
            self._health.record_success(deployment.id)
            canonical_response = adapter.parse_chat_response(payload)
            self._record_exchange(
                model=alias,
                provider=deployment.provider_type,
                status=200,
                started=started,
                usage=canonical_response.usage,
            )
            return GatewayResponse(
                payload=self._serialize_response(canonical_response, alias, client_protocol, response_shape),
                usage=canonical_response.usage,
                deployment=deployment,
            )
        raise last_error or NoHealthyDeploymentError(f"no healthy deployment available for model '{alias}'")

    # --- streaming ---------------------------------------------------------------------

    async def _dispatch_stream(
        self,
        request: CanonicalRequest,
        alias: str,
        client_protocol: str,
        started: float,
        response_shape: str = "chat",
    ) -> GatewayStream:
        retry = self._retry_policy()
        tried: set[str] = set()
        fallbacks = self._router.fallback_aliases(alias)
        last_error: GatewayError | None = None
        attempt = 0

        while attempt < retry.attempts:
            deployment = self._next_deployment(alias, tried, fallbacks)
            if deployment is None:
                raise last_error or NoHealthyDeploymentError(
                    f"no healthy deployment available for model '{alias}'"
                )
            if not self._health.reserve_probe(deployment.id):
                tried.add(deployment.id)
                continue
            adapter, upreq = self._providers.build_request(deployment, request)
            try:
                upstream = await self._providers.open_stream(deployment, adapter, upreq)
            except GatewayError as exc:
                # Nothing has been sent to the client yet: retrying is safe.
                last_error = self._on_failure(deployment, exc)
                tried.add(deployment.id)
                attempt += 1
                if attempt >= retry.attempts or not retry.is_retryable(exc):
                    raise
                await asyncio.sleep(retry.delay(attempt - 1))
                continue

            # Point of no return: never retry after this line.
            self._health.record_success(deployment.id)
            include_usage = bool(
                (request.params.stream_options or {}).get("include_usage")
            ) and adapter.protocol == "openai"
            serializer = self._streams.make_serializer(
                client_protocol, alias, include_usage=include_usage, shape=response_shape
            )
            usage_holder: dict[str, CanonicalUsage] = {}
            provider_type = deployment.provider_type

            def _on_usage(usage: CanonicalUsage, _holder: dict = usage_holder, _alias: str = alias) -> None:
                _holder["usage"] = usage
                self._metrics.record_tokens(
                    model=_alias, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
                )

            def _on_first_token(_provider: str = provider_type, _started: float = started) -> None:
                self._metrics.record_ttft(provider=_provider, ttft_s=time.monotonic() - _started)

            headers = self._streams.passthrough_headers(upstream.headers)
            relay = self._streams.relay(
                upstream,
                source_protocol=adapter.protocol,
                target_serializer=serializer,
                model_alias=alias,
                include_usage=include_usage,
                on_usage=_on_usage,
                on_first_token=_on_first_token,
            )
            return GatewayStream(
                iterator=self._finish_stream(
                    relay,
                    alias=alias,
                    provider=deployment.provider_type,
                    started=started,
                ),
                deployment=deployment,
                headers=headers,
                model_alias=alias,
            )
        raise last_error or NoHealthyDeploymentError(f"no healthy deployment available for model '{alias}'")

    # --- embeddings and model catalog --------------------------------------------------

    async def embeddings(self, alias: str, inputs: list[str]) -> dict[str, Any]:
        """Serve an embeddings request; only OpenAI-family providers support it."""
        candidates = self._router.select_candidates(alias, breakers=self._health.breakers())
        if not candidates:
            raise NoHealthyDeploymentError(f"no healthy deployment available for model '{alias}'")
        deployment = candidates[0]
        adapter = self._providers.adapter_for(deployment.provider_type)
        if not adapter.supports_embeddings:
            from llm_gateway.exceptions import InvalidRequestError

            raise InvalidRequestError(
                f"provider '{deployment.provider_type}' does not support embeddings"
            )
        settings = self._config.config.litellm_settings
        upreq = adapter.build_embeddings_request(
            alias, inputs, deployment, timeout=settings.request_timeout
        )
        payload = await self._providers.execute_embeddings(deployment, upreq)
        from llm_gateway.protocols.openai import serialize_embeddings_response

        return serialize_embeddings_response(payload, model_alias=alias)

    def models_catalog(self, allowed_models: frozenset[str] | None = None) -> list[dict[str, Any]]:
        """The OpenAI-style model catalog, optionally filtered by API key."""
        return self._registry.catalog(allowed_models)

    # --- token counting -----------------------------------------------------------

    async def count_tokens(self, request: CanonicalRequest, alias: str) -> int:
        """Count prompt tokens for ``request`` (exact on Anthropic upstreams).

        Anthropic upstreams receive a ``/v1/messages/count_tokens`` call;
        other providers get a character-based estimate (documented
        approximation, roughly four characters per token).
        """
        candidates = self._router.select_candidates(alias, breakers=self._health.breakers())
        if not candidates:
            raise NoHealthyDeploymentError(f"no healthy deployment available for model '{alias}'")
        deployment = candidates[0]
        try:
            adapter, upreq = self._providers.build_request(deployment, request, kind="count_tokens")
        except ConfigurationError:
            # Provider has no token-count endpoint: documented heuristic estimate.
            return _estimate_tokens(request)
        try:
            payload = await self._providers.execute(deployment, adapter, upreq)
        except GatewayError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalize unexpected upstream failures
            raise UpstreamUnavailableError(f"token counting failed: {type(exc).__name__}") from exc
        value = payload.get("input_tokens") if isinstance(payload, dict) else None
        if isinstance(value, int) and value >= 0:
            return value
        return _estimate_tokens(request)

    # --- helpers ----------------------------------------------------------------------

    def _finish_stream(
        self,
        relay: AsyncIterator[bytes],
        *,
        alias: str,
        provider: str,
        started: float,
    ) -> AsyncIterator[bytes]:
        """Own the stream lifecycle: relay chunks, then release everything.

        Whether the stream completes, the client disconnects (Lauren closes
        this generator), or the upstream dies, the finally block closes the
        relay (which closes the upstream request), records latency and frees
        the concurrency slot.
        """

        async def _wrapped() -> AsyncIterator[bytes]:
            try:
                async for chunk in relay:
                    yield chunk
            finally:
                relay_aclose = getattr(relay, "aclose", None)
                if relay_aclose is not None:
                    with contextlib.suppress(Exception):
                        await relay_aclose()
                self._metrics.record_request(
                    model=alias,
                    provider=provider,
                    status=200,
                    duration_s=time.monotonic() - started,
                )
                self._store.log_request_async(
                        RequestRecord(
                            request_id=None,
                            model=alias,
                            provider=provider,
                            status=200,
                            latency_ms=round((time.monotonic() - started) * 1000, 2),
                            input_tokens=0,
                            output_tokens=0,
                            stream=True,
                        )
                    )
                self._metrics.request_finished()
                self._limiter.release()

        return _wrapped()

    def _on_failure(self, deployment: Deployment, error: GatewayError) -> GatewayError:
        self._health.record_failure(deployment.id, f"{type(error).__name__}: {error.message}")
        self._metrics.record_provider_error(
            provider=deployment.provider_type,
            code=error.error_code or type(error).__name__,
        )
        return error

    def _record_exchange(
        self,
        *,
        model: str,
        provider: str,
        status: int,
        started: float,
        usage: CanonicalUsage,
        stream: bool = False,
        request_id: str | None = None,
    ) -> None:
        duration_s = time.monotonic() - started
        self._metrics.record_request(
            model=model, provider=provider, status=status, duration_s=duration_s
        )
        self._metrics.record_tokens(
            model=model, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
        )
        self._store.log_request_async(
                RequestRecord(
                    request_id=request_id,
                    model=model,
                    provider=provider,
                    status=status,
                    latency_ms=round(duration_s * 1000, 2),
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    stream=stream,
                )
            )

    def _retry_policy(self) -> RetryPolicy:
        settings = self._config.config.router_settings
        return RetryPolicy(
            max_retries=settings.num_retries,
            backoff_base=settings.retry_backoff_base,
            backoff_max=settings.retry_backoff_max,
        )

    @staticmethod
    def _serialize_response(
        response: CanonicalResponse,
        alias: str,
        client_protocol: str,
        response_shape: str = "chat",
    ) -> dict[str, Any]:
        if client_protocol == "anthropic":
            from llm_gateway.protocols.anthropic import serialize_chat_response

            return serialize_chat_response(response, model_alias=alias)
        if response_shape == "completions":
            from llm_gateway.protocols.openai import serialize_completions_response

            return serialize_completions_response(response, model_alias=alias)
        from llm_gateway.protocols.openai import serialize_chat_response

        return serialize_chat_response(response, model_alias=alias)
