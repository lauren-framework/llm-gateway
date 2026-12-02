"""LLM Gateway — a LiteLLM-compatible LLM gateway built on the Lauren framework.

The gateway exposes OpenAI-compatible and Anthropic-compatible HTTP APIs,
routes requests to pluggable upstream providers, and streams responses
transparently between client and provider.
"""

__version__ = "1.0.0"

__all__ = ["__version__"]
