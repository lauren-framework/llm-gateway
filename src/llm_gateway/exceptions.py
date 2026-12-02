"""Gateway exception taxonomy and protocol-aware error normalization.

Every error the gateway can produce is represented by a :class:`GatewayError`
subclass. Errors carry enough context (HTTP status, machine readable code,
protocol-specific error type, retryability) to be rendered into the exact
error envelope of whichever API surface the client called — Anthropic or
OpenAI — without leaking credentials or upstream internals.
"""
from __future__ import annotations

from typing import Any

ANTHROPIC_ERROR_TYPES: dict[int, str] = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    408: "request_timeout",
    413: "request_too_large",
    422: "invalid_request_error",
    429: "rate_limit_error",
    500: "api_error",
    502: "api_error",
    503: "api_error",
    504: "request_timeout",
    529: "overloaded_error",
}

OPENAI_ERROR_TYPES: dict[int, str] = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    408: "request_timeout_error",
    413: "request_too_large",
    422: "invalid_request_error",
    429: "rate_limit_error",
    500: "server_error",
    502: "server_error",
    503: "server_error",
    504: "request_timeout_error",
}


class GatewayError(Exception):
    """Base class for all gateway errors.

    Attributes:
        status_code: HTTP status the error maps to.
        error_code: Stable machine-readable code used by operational surfaces.
        headers: Extra HTTP headers to attach to the rendered error response.
        provider: Name of the provider that produced the error, when known.
        retryable: Whether the error may be resolved by retrying the request.
    """

    status_code: int = 500
    error_code: str = "internal_error"
    headers: dict[str, str] = {}
    provider: str | None = None
    retryable: bool = False

    def __init__(self, message: str, *, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        if headers:
            self.headers = {**self.headers, **headers}

    @property
    def anthropic_error_type(self) -> str:
        return ANTHROPIC_ERROR_TYPES.get(self.status_code, "api_error")

    @property
    def openai_error_type(self) -> str:
        return OPENAI_ERROR_TYPES.get(self.status_code, "server_error")

    def payload(self, protocol: str) -> dict[str, Any]:
        """Render the error in the wire format of ``protocol``.

        Args:
            protocol: ``"anthropic"`` or ``"openai"``.

        Returns:
            A JSON-serializable error envelope matching the target protocol.
        """
        if protocol == "anthropic":
            return {
                "type": "error",
                "error": {"type": self.anthropic_error_type, "message": self.message},
            }
        envelope: dict[str, Any] = {
            "error": {
                "message": self.message,
                "type": self.openai_error_type,
            }
        }
        if self.error_code and self.error_code not in ("internal_error",):
            envelope["error"]["code"] = self.error_code
        return envelope


class ConfigurationError(GatewayError):
    """Raised when gateway configuration is missing, malformed or invalid."""

    status_code = 500
    error_code = "configuration_error"


class InvalidRequestError(GatewayError):
    """The client request is malformed or unsupported (HTTP 400)."""

    status_code = 400
    error_code = "invalid_request"


class UnsupportedParameterError(InvalidRequestError):
    """A request parameter is not supported by the resolved provider."""

    error_code = "unsupported_parameter"


class AuthenticationError(GatewayError):
    """Missing, invalid or expired credentials (HTTP 401)."""

    status_code = 401
    error_code = "authentication_error"

    def __init__(self, message: str = "invalid API key") -> None:
        super().__init__(message, headers={"WWW-Authenticate": "Bearer"})


class AuthorizationError(GatewayError):
    """The credentials are valid but lack permission (HTTP 403)."""

    status_code = 403
    error_code = "permission_error"


class ModelNotFoundError(GatewayError):
    """The requested model alias is not registered (HTTP 404)."""

    status_code = 404
    error_code = "model_not_found"


class RequestTooLargeError(GatewayError):
    """The request body exceeds the configured limit (HTTP 413)."""

    status_code = 413
    error_code = "request_too_large"


class ConcurrencyLimitError(GatewayError):
    """The gateway is serving its maximum number of concurrent requests."""

    status_code = 429
    error_code = "concurrency_limit"
    retryable = True

    def __init__(self, message: str = "gateway concurrency limit reached") -> None:
        super().__init__(message, headers={"Retry-After": "1"})


class RateLimitError(GatewayError):
    """The upstream provider rate limited the request (HTTP 429)."""

    status_code = 429
    error_code = "rate_limit_error"
    retryable = True


class NoHealthyDeploymentError(GatewayError):
    """No deployment for the model alias is currently healthy (HTTP 503)."""

    status_code = 503
    error_code = "no_healthy_deployment"
    retryable = True


class UpstreamUnavailableError(GatewayError):
    """The upstream provider could not be reached (HTTP 503)."""

    status_code = 503
    error_code = "provider_unavailable"
    retryable = True


class UpstreamTimeoutError(GatewayError):
    """The upstream provider did not answer in time (HTTP 504)."""

    status_code = 504
    error_code = "request_timeout"
    retryable = True


class ProviderError(GatewayError):
    """A normalized error response returned by the upstream provider.

    Attributes:
        upstream_status: The HTTP status code returned by the provider.
        upstream_code: The provider's own error code, when available.
    """

    retryable = True

    def __init__(
        self,
        message: str,
        *,
        upstream_status: int = 500,
        upstream_code: str | None = None,
        provider: str | None = None,
        retryable: bool | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.upstream_status = upstream_status
        self.upstream_code = upstream_code
        self.provider = provider
        self.status_code = upstream_status if 400 <= upstream_status <= 599 else 500
        if retryable is not None:
            self.retryable = retryable
        elif self.status_code in (408, 429) or self.status_code >= 500:
            self.retryable = True
        else:
            self.retryable = False
        self.error_code = upstream_code or f"provider_error_{self.status_code}"
        super().__init__(message, headers=headers)


def protocol_name_for_path(path: str) -> str:
    """Return the client-facing protocol for a request path.

    Args:
        path: The request path (e.g. ``/v1/messages``).

    Returns:
        ``"anthropic"`` for Anthropic-surface paths, otherwise ``"openai"``.
    """
    if path.startswith("/v1/messages"):
        return "anthropic"
    return "openai"
