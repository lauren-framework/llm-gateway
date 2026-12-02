"""Shared constants and helpers for gateway tests."""
from __future__ import annotations

import json

MASTER_KEY = "sk-master-123"
TEAM_KEY = "sk-team-abc"
RESTRICTED_KEY = "sk-restricted"


def auth_headers(token: str = MASTER_KEY) -> dict[str, str]:
    return {"authorization": f"Bearer {token}"}


def build_config(
    base_url: str,
    *,
    master_key: str | None = MASTER_KEY,
    virtual_keys: list[dict] | None = None,
    router_strategy: str = "simple-shuffle",
    num_retries: int = 0,
    fallbacks: list | None = None,
    max_concurrent: int = 64,
    extra_models: str = "",
    database: dict | None = None,
    allowed_fails: int = 3,
    cooldown_time: float = 5.0,
) -> str:
    """Build an in-memory gateway configuration bound to a mock upstream."""
    general = ""
    if master_key is not None:
        general += f"  master_key: {master_key}\n"
    if virtual_keys:
        general += f"  virtual_keys: {json.dumps(virtual_keys)}\n"
    general += f"  max_concurrent_requests: {max_concurrent}\n"
    fallbacks_yaml = "[]" if not fallbacks else repr(fallbacks).replace("'", '"')
    return f"""
model_list:
  - model_name: gpt-6-luna
    litellm_params:
      model: anthropic/gpt-6-luna
      api_base: {base_url}
      api_key: unused

  - model_name: fast-model
    litellm_params:
      model: openai/fast-model
      api_base: {base_url}/v1
      api_key: unused
{extra_models}
litellm_settings:
  drop_params: true
  request_timeout: 30
  num_retries: {num_retries}

router_settings:
  routing_strategy: {router_strategy}
  num_retries: {num_retries}
  fallbacks: {fallbacks_yaml}
  allowed_fails: {allowed_fails}
  cooldown_time: {cooldown_time}
  retry_backoff_base: 0.01
  retry_backoff_max: 0.05

general_settings:
{general}database:
  enabled: {'true' if database else 'false'}
  url: {database['url'] if database else 'sqlite:///./gateway.db'}
"""
