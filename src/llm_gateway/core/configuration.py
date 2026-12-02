"""Configuration management for the gateway.

Configuration follows the LiteLLM YAML dialect (``model_list`` with
``litellm_params``) extended with gateway-specific sections
(``general_settings``, ``database``). The pipeline is:

1. Read the YAML file (or raw text).
2. Interpolate ``${VAR}`` / ``${VAR:-default}`` environment references.
3. Apply dotted-path overrides.
4. Validate into a frozen, immutable :class:`GatewayConfig` (Pydantic).
5. Atomically publish a :class:`ConfigSnapshot` and notify listeners.

Reloading never mutates the active snapshot in place: a new validated
snapshot is constructed and swapped atomically, so every request observes a
consistent configuration. Credentials never appear in snapshots rendered for
clients; use :class:`~llm_gateway.core.credentials.CredentialManager`
redaction helpers when exposing configuration.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from llm_gateway.exceptions import ConfigurationError

__all__ = [
    "Bootstrap",
    "ConfigSnapshot",
    "ConfigurationManager",
    "DatabaseSettings",
    "GatewayConfig",
    "GeneralSettings",
    "LiteLLMParams",
    "LiteLLMSettings",
    "ModelEntry",
    "RouterSettings",
    "VirtualKeyDef",
]

ENV_INTERPOLATION_RE = re.compile(r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-(?P<default>[^}]*))?\}")

KNOWN_PROVIDER_PREFIXES = ("anthropic", "openai")

VALID_ROUTING_STRATEGIES = (
    "simple-shuffle",
    "priority-based",
    "round-robin",
    "weighted",
)


def interpolate_env(text: str, environ: dict[str, str] | None = None) -> str:
    """Interpolate ``${VAR}`` and ``${VAR:-default}`` references in ``text``.

    Args:
        text: Raw configuration text.
        environ: Environment mapping (defaults to ``os.environ``); used by tests.

    Raises:
        ConfigurationError: If a referenced variable is undefined and no
            default is provided.
    """
    import os

    source = environ if environ is not None else dict(os.environ)

    def _replace(match: re.Match[str]) -> str:
        name = match.group("name")
        default = match.group("default")
        if name in source:
            return source[name]
        if default is not None:
            return default
        raise ConfigurationError(f"environment variable '{name}' is not set and no default was given")

    return ENV_INTERPOLATION_RE.sub(_replace, text)


def _apply_overrides(data: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Apply ``{"dotted.path": value}`` overrides onto a parsed config mapping."""
    result = {**data}
    for dotted, value in overrides.items():
        parts = dotted.split(".")
        cursor: dict[str, Any] = result
        for part in parts[:-1]:
            nxt = cursor.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cursor[part] = nxt
            cursor = nxt
        cursor[parts[-1]] = value
    return result


class _FrozenModel(BaseModel):
    """Base for all configuration models: frozen and strict."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)


class LiteLLMParams(_FrozenModel):
    """Per-deployment upstream parameters (LiteLLM dialect).

    Attributes:
        model: Upstream model string, ``<provider>/<model_id>``.
        api_base: Base URL of the upstream endpoint.
        api_key: Credential value or ``os.environ/NAME`` reference.
        custom_llm_provider: Explicit provider type overriding the prefix.
        timeout: Per-deployment timeout in seconds overriding the global one.
        verify: TLS certificate verification for this deployment.
        headers: Extra headers sent with every upstream request.
    """

    model: str
    api_base: str | None = None
    api_key: str | None = None
    custom_llm_provider: str | None = None
    timeout: float | None = Field(default=None, gt=0)
    verify: bool = True
    headers: dict[str, str] = Field(default_factory=dict)

    @property
    def provider_type(self) -> str:
        """The provider type for this deployment (``anthropic`` or ``openai``)."""
        if self.custom_llm_provider:
            provider = self.custom_llm_provider.strip().lower()
            if provider not in KNOWN_PROVIDER_PREFIXES:
                raise ConfigurationError(
                    f"unsupported custom_llm_provider '{provider}' "
                    f"(known providers: {', '.join(KNOWN_PROVIDER_PREFIXES)})"
                )
            return provider
        prefix = self.model.split("/", 1)[0].strip().lower()
        if prefix not in KNOWN_PROVIDER_PREFIXES or "/" not in self.model:
            raise ConfigurationError(
                f"model '{self.model}' must use a provider prefix "
                f"(anthropic/... or openai/...) or set custom_llm_provider"
            )
        return prefix

    @property
    def upstream_model(self) -> str:
        """The upstream model identifier without the provider prefix."""
        if self.custom_llm_provider and "/" not in self.model:
            return self.model
        return self.model.split("/", 1)[1]


class ModelEntry(_FrozenModel):
    """One deployment entry of ``model_list``.

    Multiple entries may share ``model_name``: they become multiple
    deployments of one alias and participate in routing and load balancing.
    """

    model_name: str = Field(min_length=1)
    litellm_params: LiteLLMParams
    model_info: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=0, ge=0)
    weight: int = Field(default=1, ge=1)

    @field_validator("model_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("model_name must not be blank")
        return value

    @model_validator(mode="after")
    def _validate_provider(self) -> ModelEntry:
        # Force provider resolution at validation time so bad provider
        # prefixes / custom providers fail during configuration load.
        self.litellm_params.provider_type  # noqa: B018 - validation by access
        return self


class VirtualKeyDef(_FrozenModel):
    """A virtual API key declared in configuration.

    Attributes:
        key_name: Human-readable identifier.
        key_value: The token value or an ``os.environ/NAME`` reference.
        models_allowed: Model aliases this key may call; empty means all.
        admin: Whether the key may access administrative endpoints.
        expires_at: ISO-8601 expiration instant; ``None`` never expires.
        disabled: Revocation flag; disabled keys are rejected.
    """

    key_name: str
    key_value: str = Field(min_length=1)
    models_allowed: list[str] = Field(default_factory=list)
    admin: bool = False
    expires_at: str | None = None
    disabled: bool = False


class GeneralSettings(_FrozenModel):
    """Gateway-wide operational settings."""

    master_key: str | None = None
    virtual_keys: list[VirtualKeyDef] = Field(default_factory=list)
    max_concurrent_requests: int = Field(default=100, ge=1)
    default_max_tokens: int = Field(default=4096, ge=1)
    request_id_header: str = "x-request-id"
    allow_anonymous: bool | None = None


class LiteLLMSettings(_FrozenModel):
    """Global LiteLLM-compatibility settings."""

    drop_params: bool = True
    request_timeout: float = Field(default=600.0, gt=0)
    num_retries: int = Field(default=0, ge=0, le=10)


class RouterSettings(_FrozenModel):
    """Routing and load-balancing settings."""

    routing_strategy: str = "simple-shuffle"
    num_retries: int = Field(default=0, ge=0, le=10)
    fallbacks: list[dict[str, Any]] = Field(default_factory=list)
    cooldown_time: float = Field(default=5.0, gt=0)
    allowed_fails: int = Field(default=3, ge=1)
    retry_backoff_base: float = Field(default=0.5, gt=0)
    retry_backoff_max: float = Field(default=8.0, gt=0)

    @field_validator("routing_strategy")
    @classmethod
    def _known_strategy(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in VALID_ROUTING_STRATEGIES:
            raise ValueError(
                f"unknown routing_strategy '{value}' (valid: {', '.join(VALID_ROUTING_STRATEGIES)})"
            )
        return value


class DatabaseSettings(_FrozenModel):
    """Optional persistent operational storage (SQLite)."""

    enabled: bool = False
    url: str = "sqlite:///./gateway.db"


class GatewayConfig(_FrozenModel):
    """Root validated configuration document."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    model_list: list[ModelEntry] = Field(default_factory=list)
    litellm_settings: LiteLLMSettings = Field(default_factory=LiteLLMSettings)
    router_settings: RouterSettings = Field(default_factory=RouterSettings)
    general_settings: GeneralSettings = Field(default_factory=GeneralSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)

    @model_validator(mode="after")
    def _validate_deployment_table(self) -> GatewayConfig:
        seen: dict[tuple[str, str, str], str] = {}
        for entry in self.model_list:
            params = entry.litellm_params
            base = params.api_base or ""
            key = (entry.model_name, params.model, base)
            if key in seen:
                raise ValueError(
                    f"duplicate deployment for alias '{entry.model_name}': "
                    f"'{params.model}' at '{base or '(default)'}' is declared more than once"
                )
            seen[key] = entry.model_name
        return self


class ConfigSnapshot(BaseModel):
    """An immutable, validated configuration version.

    Attributes:
        version: Monotonically increasing snapshot number.
        loaded_at: Unix timestamp of the load.
        source: Human-readable origin (path or ``"<memory>"``).
        config: The validated configuration.
    """

    version: int
    loaded_at: float
    source: str
    config: GatewayConfig

    model_config = ConfigDict(frozen=True)


class Bootstrap:
    """Startup-time wiring values passed from :func:`llm_gateway.main.create_app`.

    Attributes:
        config_path: Filesystem path of the YAML configuration.
        config_text: Raw YAML text (takes precedence when ``config_path`` is unset).
        overrides: Dotted-path configuration overrides.
        transport_factory: Optional factory returning an ``httpx`` transport;
            used by tests to substitute mock upstreams.
    """

    def __init__(
        self,
        config_path: str | None = None,
        config_text: str | None = None,
        overrides: dict[str, Any] | None = None,
        transport_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.config_path = config_path
        self.config_text = config_text
        self.overrides = dict(overrides or {})
        self.transport_factory = transport_factory


class ConfigurationManager:
    """Loads, validates and atomically swaps configuration snapshots.

    The manager is injected wherever configuration is needed; consumers read
    ``manager.snapshot`` at request time, so reloads take effect immediately
    without restarting the application.
    """

    def __init__(self, bootstrap: Bootstrap) -> None:
        self._bootstrap = bootstrap
        self._listeners: list[Callable[[ConfigSnapshot], None]] = []
        self._version = 0
        self._snapshot: ConfigSnapshot | None = None
        self.reload_snapshot()

    # --- lifecycle ------------------------------------------------------------

    @property
    def snapshot(self) -> ConfigSnapshot:
        """The currently active, immutable configuration snapshot."""
        if self._snapshot is None:  # pragma: no cover - defensive
            raise ConfigurationError("configuration has not been loaded")
        return self._snapshot

    @property
    def config(self) -> GatewayConfig:
        """The validated configuration of the active snapshot."""
        return self.snapshot.config

    def on_reload(self, listener: Callable[[ConfigSnapshot], None]) -> None:
        """Subscribe ``listener`` to snapshot swaps (called after each reload)."""
        self._listeners.append(listener)

    def reload_snapshot(self) -> ConfigSnapshot:
        """Load from the bootstrap source, validate and publish a new snapshot.

        Returns:
            The newly published snapshot.

        Raises:
            ConfigurationError: If reading, parsing or validation fails; the
                previously active snapshot remains active.
        """
        new_snapshot = self._load()
        previous = self._snapshot
        self._snapshot = new_snapshot
        for listener in list(self._listeners):
            try:
                listener(new_snapshot)
            except ConfigurationError:
                self._snapshot = previous
                raise
            except Exception as exc:
                self._snapshot = previous
                raise ConfigurationError(f"configuration reload listener failed: {exc}") from exc
        return new_snapshot

    def reload(self) -> ConfigSnapshot:
        """Public reload hook used by the operational API (alias)."""
        return self.reload_snapshot()

    # --- loading ----------------------------------------------------------------

    def _load(self) -> ConfigSnapshot:
        bootstrap = self._bootstrap
        path = bootstrap.config_path
        if path:
            source = str(path)
            try:
                raw = Path(path).read_text(encoding="utf-8")
            except OSError as exc:
                raise ConfigurationError(f"cannot read configuration file '{path}': {exc}") from exc
        elif bootstrap.config_text is not None:
            source = "<memory>"
            raw = bootstrap.config_text
        else:
            raise ConfigurationError(
                "no configuration source: set GATEWAY_CONFIG or pass config_path/config_text"
            )
        data = self._parse(raw, source)
        if bootstrap.overrides:
            data = _apply_overrides(data, bootstrap.overrides)
        try:
            config = GatewayConfig.model_validate(data)
        except Exception as exc:
            raise ConfigurationError(f"invalid configuration ({source}): {exc}") from exc
        self._version += 1
        return ConfigSnapshot(
            version=self._version,
            loaded_at=time.time(),
            source=source,
            config=config,
        )

    @staticmethod
    def _parse(raw: str, source: str) -> dict[str, Any]:
        try:
            interpolated = interpolate_env(raw)
        except ConfigurationError as exc:
            raise ConfigurationError(f"{exc} (while loading {source})") from exc
        try:
            data = yaml.safe_load(interpolated)
        except yaml.YAMLError as exc:
            raise ConfigurationError(f"malformed YAML in {source}: {exc}") from exc
        if data is None:
            raise ConfigurationError(f"configuration file {source} is empty")
        if not isinstance(data, dict):
            raise ConfigurationError(
                f"configuration root in {source} must be a mapping, got {type(data).__name__}"
            )
        return data

    # --- inspection ---------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        """Return a redacted, JSON-serializable summary of the active snapshot."""
        config = self.config
        models: list[dict[str, Any]] = []
        for entry in config.model_list:
            models.append(
                {
                    "model_name": entry.model_name,
                    "upstream_model": entry.litellm_params.upstream_model,
                    "provider": entry.litellm_params.provider_type,
                    "api_base": entry.litellm_params.api_base,
                    "api_key": "**********" if entry.litellm_params.api_key else None,
                    "priority": entry.priority,
                    "weight": entry.weight,
                }
            )
        general = config.general_settings
        return {
            "version": self.snapshot.version,
            "source": self.snapshot.source,
            "model_list": models,
            "litellm_settings": config.litellm_settings.model_dump(),
            "router_settings": config.router_settings.model_dump(),
            "general_settings": {
                "master_key": "**********" if general.master_key else None,
                "virtual_keys": [
                    {
                        "key_name": vk.key_name,
                        "key_value": "**********",
                        "models_allowed": vk.models_allowed,
                        "admin": vk.admin,
                        "expires_at": vk.expires_at,
                        "disabled": vk.disabled,
                    }
                    for vk in general.virtual_keys
                ],
                "max_concurrent_requests": general.max_concurrent_requests,
                "default_max_tokens": general.default_max_tokens,
                "allow_anonymous": general.allow_anonymous,
            },
            "database": config.database.model_dump(),
        }
