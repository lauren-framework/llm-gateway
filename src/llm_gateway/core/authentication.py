"""Virtual API key store and principals.

Authentication supports:

* a configurable gateway **master key** (admin access to every model and to
  operational endpoints),
* multiple **virtual keys** with model restrictions, admin permission,
  expiration and revocation,
* an explicit anonymous mode when no keys are configured at all (development).

Principals are stored in request state by the auth guard and consulted by
controllers to enforce model restrictions. Key material never leaves this
module except for constant-time comparison.
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from llm_gateway.core.configuration import ConfigSnapshot, ConfigurationManager, VirtualKeyDef
from llm_gateway.core.credentials import CredentialManager
from llm_gateway.core.store import OperationalStore
from llm_gateway.exceptions import AuthenticationError, ConfigurationError

__all__ = ["Principal", "VirtualKeyStore"]


@dataclass(frozen=True)
class Principal:
    """The authenticated caller attached to the request.

    Attributes:
        name: Display name (key name or ``"anonymous"``/``"master"``).
        is_admin: Whether administrative endpoints may be accessed.
        allowed_models: Frozen set of permitted model aliases; ``None`` allows
            every model.
    """

    name: str
    is_admin: bool = False
    allowed_models: frozenset[str] | None = None
    permissions: dict[str, Any] = field(default_factory=dict)

    def can_access_model(self, alias: str) -> bool:
        """Whether this principal may call the model alias."""
        return self.allowed_models is None or alias in self.allowed_models


def _parse_expires_at(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ConfigurationError(f"invalid expires_at '{value}' (use ISO-8601)") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


@dataclass(frozen=True)
class _VirtualKey:
    name: str
    value: str
    admin: bool
    allowed_models: frozenset[str] | None
    expires_at: datetime | None
    disabled: bool


class VirtualKeyStore:
    """Validates bearer tokens against the master key and virtual keys.

    Keys may be declared in YAML or persisted in the optional SQLite store;
    both sources are consulted, YAML first.
    """

    def __init__(
        self,
        credentials: CredentialManager,
        config_manager: ConfigurationManager,
        store: OperationalStore | None = None,
    ) -> None:
        self._credentials = credentials
        self._store = store
        self._master_key: str | None = None
        self._keys: tuple[_VirtualKey, ...] = ()
        self._anonymous_mode = True
        self.rebuild(config_manager.snapshot)
        config_manager.on_reload(self.rebuild)

    def rebuild(self, snapshot: ConfigSnapshot) -> None:
        """Rebuild the key table from a configuration snapshot."""
        general = snapshot.config.general_settings
        master = self._credentials.resolve(general.master_key, context="general_settings.master_key")
        keys: list[_VirtualKey] = []
        for definition in general.virtual_keys:
            keys.append(self._build_key(definition))
        self._master_key = master
        self._keys = tuple(keys)
        self._anonymous_mode = master is None and not keys

    def _build_key(self, definition: VirtualKeyDef) -> _VirtualKey:
        value = self._credentials.resolve(definition.key_value, context=f"virtual key '{definition.key_name}'")
        if value is None:  # pragma: no cover - schema forbids missing values
            raise ConfigurationError(f"virtual key '{definition.key_name}' has no value")
        expires = _parse_expires_at(definition.expires_at) if definition.expires_at else None
        allowed = frozenset(definition.models_allowed) if definition.models_allowed else None
        return _VirtualKey(
            name=definition.key_name,
            value=value,
            admin=definition.admin,
            allowed_models=allowed,
            expires_at=expires,
            disabled=definition.disabled,
        )

    @property
    def anonymous_mode(self) -> bool:
        """Whether the gateway runs without any configured credential."""
        return self._anonymous_mode

    @property
    def key_count(self) -> int:
        """Number of configured virtual keys."""
        return len(self._keys)

    def authenticate(self, token: str | None) -> Principal:
        """Authenticate a bearer token.

        Args:
            token: The raw token, or ``None`` when the request carried none.

        Returns:
            The authenticated :class:`Principal`.

        Raises:
            AuthenticationError: If the token is missing or invalid, a virtual
                key is disabled, or it has expired.
        """
        if self._anonymous_mode:
            return Principal(name="anonymous")
        if not token:
            raise AuthenticationError("missing API key")
        if self._master_key and hmac.compare_digest(token, self._master_key):
            return Principal(name="master", is_admin=True)
        for key in self._keys:
            if hmac.compare_digest(token, key.value):
                if key.disabled:
                    raise AuthenticationError(f"API key '{key.name}' has been revoked")
                if key.expires_at is not None and datetime.now(UTC) >= key.expires_at:
                    raise AuthenticationError(f"API key '{key.name}' has expired")
                return Principal(
                    name=key.name,
                    is_admin=key.admin,
                    allowed_models=key.allowed_models,
                )
        if self._store is not None:
            stored = self._store.find_key(token)
            if stored is not None:
                if stored.disabled:
                    raise AuthenticationError(f"API key '{stored.name}' has been revoked")
                if stored.expires_at is not None and datetime.now(UTC) >= _parse_expires_at(
                    stored.expires_at
                ):
                    raise AuthenticationError(f"API key '{stored.name}' has expired")
                return Principal(
                    name=stored.name,
                    is_admin=stored.admin,
                    allowed_models=stored.allowed_models,
                )
        raise AuthenticationError("invalid API key")
