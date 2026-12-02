"""Authentication guards built on Lauren's guard protocol.

:class:`ApiKeyGuard` authenticates every guarded request (Bearer token or
``x-api-key`` header), validates it against the master key and virtual keys,
and stores the resulting :class:`~llm_gateway.core.authentication.Principal`
in request state for controllers to enforce model restrictions.
:class:`AdminGuard` restricts routes to administrative principals. Routes
marked with ``PUBLIC_METADATA_KEY`` bypass authentication.
"""
from __future__ import annotations

from typing import ClassVar

from lauren import PUBLIC_METADATA_KEY, ExecutionContext, HTTPError, StateKey, UnauthorizedError
from lauren.types import Request

from llm_gateway.core.authentication import Principal, VirtualKeyStore

__all__ = ["ApiKeyGuard", "AdminGuard", "CURRENT_PRINCIPAL", "principal_from_request"]

CURRENT_PRINCIPAL: StateKey[Principal] = StateKey[Principal]("gateway.principal")


def _extract_token(ctx: ExecutionContext) -> str | None:
    """Extract the API token from ``Authorization`` or ``x-api-key`` headers."""
    authorization = ctx.request.headers.get("authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    api_key = ctx.request.headers.get("x-api-key")
    if api_key and api_key.strip():
        return api_key.strip()
    return None


class ApiKeyGuard:
    """Authenticates the request and attaches the principal to request state."""

    deny_error: ClassVar[type[HTTPError]] = UnauthorizedError

    def __init__(self, key_store: VirtualKeyStore) -> None:
        self._keys = key_store

    async def can_activate(self, ctx: ExecutionContext) -> bool:
        if ctx.get_metadata(PUBLIC_METADATA_KEY, False):
            return True
        principal = self._keys.authenticate(_extract_token(ctx))
        ctx.request.state.set(CURRENT_PRINCIPAL, principal)
        return True


class AdminGuard:
    """Requires an administrative principal (must run after :class:`ApiKeyGuard`)."""

    async def can_activate(self, ctx: ExecutionContext) -> bool:
        principal = ctx.request.state.get(CURRENT_PRINCIPAL)
        return principal is not None and principal.is_admin


def principal_from_request(request: Request) -> Principal | None:
    """Read the authenticated principal from request state (``None`` if absent)."""
    return request.state.get(CURRENT_PRINCIPAL)
