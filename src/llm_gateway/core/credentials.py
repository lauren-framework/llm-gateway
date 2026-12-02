"""Provider credential resolution and redaction.

Credential values in configuration may be literal strings or environment
references using the LiteLLM syntax ``os.environ/VAR_NAME``. The manager
resolves references once at startup (fail fast), and every code path that
renders configuration for humans goes through :meth:`CredentialManager.redact`
so credentials never leak into logs or API responses.
"""
from __future__ import annotations

import os

from llm_gateway.exceptions import ConfigurationError

__all__ = ["CredentialManager", "REDACTED"]

REDACTED = "**********"

_ENV_REF_PREFIXES = ("os.environ/", "env:")


class CredentialManager:
    """Resolves credential references and provides redaction helpers."""

    def resolve(self, value: str | None, *, context: str = "") -> str | None:
        """Resolve a credential value or environment reference.

        Args:
            value: The configured credential value.
            context: Optional description used in error messages.

        Returns:
            The resolved secret, or ``None`` when ``value`` is ``None``.

        Raises:
            ConfigurationError: If an environment reference points to an
                unset variable.
        """
        if value is None:
            return None
        for prefix in _ENV_REF_PREFIXES:
            if value.startswith(prefix):
                name = value[len(prefix) :].strip()
                resolved = os.environ.get(name)
                if resolved is None:
                    where = f" ({context})" if context else ""
                    raise ConfigurationError(
                        f"credential references unset environment variable '{name}'{where}"
                    )
                return resolved
        return value

    def redact(self, value: str | None) -> str | None:
        """Return a redacted placeholder for display, preserving ``None``."""
        return None if value is None else REDACTED

    def redact_mapping(self, mapping: dict[str, str] | None) -> dict[str, str]:
        """Redact every value in ``mapping`` (headers, query params, ...)."""
        if not mapping:
            return {}
        return {key: REDACTED for key in mapping}
