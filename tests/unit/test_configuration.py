"""Unit tests: configuration parsing, validation, overrides and reload."""
from __future__ import annotations

import pytest

from llm_gateway.core.configuration import (
    Bootstrap,
    ConfigurationManager,
    interpolate_env,
)
from llm_gateway.exceptions import ConfigurationError

VALID = """
model_list:
  - model_name: gpt-6-luna
    litellm_params:
      model: anthropic/gpt-6-luna
      api_base: http://127.0.0.1:18765
      api_key: unused

  - model_name: gpt-6-luna-fast
    litellm_params:
      model: openai/gpt-6-luna-fast
      api_base: http://127.0.0.1:18766/v1
      api_key: os.environ/FAST_KEY

litellm_settings:
  drop_params: true
  request_timeout: 300
  num_retries: 2

router_settings:
  routing_strategy: simple-shuffle
  fallbacks: []
"""


def make_manager(config: str, overrides: dict | None = None, environ: dict | None = None) -> ConfigurationManager:
    return ConfigurationManager(Bootstrap(config_text=config, overrides=overrides))


class TestParsing:
    def test_valid_config_loads(self) -> None:
        manager = make_manager(VALID)
        config = manager.config
        assert len(config.model_list) == 2
        assert config.litellm_settings.drop_params is True
        assert config.litellm_settings.request_timeout == 300
        assert config.litellm_settings.num_retries == 2
        assert config.router_settings.routing_strategy == "simple-shuffle"

    def test_snapshot_version_increments_on_reload(self) -> None:
        manager = make_manager(VALID)
        assert manager.snapshot.version == 1
        manager.reload_snapshot()
        assert manager.snapshot.version == 2

    def test_empty_file_raises(self) -> None:
        with pytest.raises(ConfigurationError, match="empty"):
            make_manager("")

    def test_malformed_yaml_raises(self) -> None:
        with pytest.raises(ConfigurationError, match="malformed YAML"):
            make_manager("model_list: [unclosed")

    def test_non_mapping_root_raises(self) -> None:
        with pytest.raises(ConfigurationError, match="must be a mapping"):
            make_manager("- just\n- a\n- list\n")

    def test_unknown_section_rejected(self) -> None:
        with pytest.raises(ConfigurationError, match="unknown_section"):
            make_manager(VALID + "\nunknown_section:\n  foo: bar\n")

    def test_unknown_field_in_entry_rejected(self) -> None:
        bad = """
model_list:
  - model_name: m
    bogus_field: true
    litellm_params:
      model: anthropic/m
"""
        with pytest.raises(ConfigurationError, match="bogus_field"):
            make_manager(bad)

    def test_missing_config_source(self) -> None:
        with pytest.raises(ConfigurationError, match="no configuration source"):
            ConfigurationManager(Bootstrap())

    def test_missing_file_raises(self, tmp_path) -> None:
        with pytest.raises(ConfigurationError, match="cannot read"):
            ConfigurationManager(Bootstrap(config_path=str(tmp_path / "nope.yaml")))

    def test_directory_as_file_raises(self, tmp_path) -> None:
        path = tmp_path / "dir.yaml"
        path.mkdir()
        with pytest.raises(ConfigurationError, match="cannot read"):
            ConfigurationManager(Bootstrap(config_path=str(path)))


class TestEnvInterpolation:
    def test_interpolate_var(self) -> None:
        assert interpolate_env("key: ${NAME}", environ={"NAME": "v"}) == "key: v"

    def test_interpolate_default(self) -> None:
        assert interpolate_env("key: ${MISSING:-fallback}", environ={}) == "key: fallback"

    def test_missing_without_default_raises(self) -> None:
        with pytest.raises(ConfigurationError, match="MISSING"):
            interpolate_env("key: ${MISSING}", environ={})

    def test_env_reference_resolved_via_interpolation(self, monkeypatch) -> None:
        monkeypatch.setenv("GATEWAY_TEST_KEY", "secret-value")
        manager = make_manager(
            """
model_list:
  - model_name: m
    litellm_params:
      model: anthropic/m
      api_key: ${GATEWAY_TEST_KEY}
"""
        )
        assert manager.config.model_list[0].litellm_params.api_key == "secret-value"


class TestOverrides:
    def test_dotted_override_applies(self) -> None:
        manager = make_manager(VALID, overrides={"litellm_settings.request_timeout": 42})
        assert manager.config.litellm_settings.request_timeout == 42

    def test_override_creates_nested_section(self) -> None:
        manager = make_manager(VALID, overrides={"database.enabled": True})
        assert manager.config.database.enabled is True


class TestValidation:
    def test_duplicate_exact_deployments_rejected(self) -> None:
        bad = """
model_list:
  - model_name: m
    litellm_params:
      model: anthropic/m
      api_base: http://a
  - model_name: m
    litellm_params:
      model: anthropic/m
      api_base: http://a
"""
        with pytest.raises(ConfigurationError, match="duplicate deployment"):
            make_manager(bad)

    def test_same_alias_different_deployments_allowed(self) -> None:
        good = """
model_list:
  - model_name: m
    litellm_params:
      model: anthropic/m
      api_base: http://a
  - model_name: m
    litellm_params:
      model: openai/m
      api_base: http://b/v1
"""
        manager = make_manager(good)
        assert len(manager.config.model_list) == 2

    def test_unknown_strategy_rejected(self) -> None:
        bad = VALID + "\n  routing_strategy: fastest\n"
        # routing_strategy is inside router_settings; craft properly:
        bad = VALID.replace("routing_strategy: simple-shuffle", "routing_strategy: fastest")
        with pytest.raises(ConfigurationError, match="unknown routing_strategy"):
            make_manager(bad)

    def test_negative_weight_rejected(self) -> None:
        bad = """
model_list:
  - model_name: m
    weight: -2
    litellm_params:
      model: anthropic/m
"""
        with pytest.raises(ConfigurationError):
            make_manager(bad)

    def test_model_without_provider_prefix_rejected(self) -> None:
        bad = """
model_list:
  - model_name: m
    litellm_params:
      model: bare-model
"""
        with pytest.raises(ConfigurationError, match="provider prefix"):
            make_manager(bad)

    def test_unknown_custom_provider_rejected(self) -> None:
        bad = """
model_list:
  - model_name: m
    litellm_params:
      model: something/m
      custom_llm_provider: mistral
"""
        with pytest.raises(ConfigurationError, match="custom_llm_provider"):
            make_manager(bad)

    def test_provider_types_and_upstream_models(self) -> None:
        manager = make_manager(VALID)
        entry = manager.config.model_list[0]
        assert entry.litellm_params.provider_type == "anthropic"
        assert entry.litellm_params.upstream_model == "gpt-6-luna"
        openai_entry = manager.config.model_list[1]
        assert openai_entry.litellm_params.provider_type == "openai"
        assert openai_entry.litellm_params.upstream_model == "gpt-6-luna-fast"

    def test_custom_llm_provider_overrides_prefix(self) -> None:
        manager = make_manager(
            """
model_list:
  - model_name: m
    litellm_params:
      model: llama-3
      custom_llm_provider: openai
"""
        )
        params = manager.config.model_list[0].litellm_params
        assert params.provider_type == "openai"
        assert params.upstream_model == "llama-3"


class TestReload:
    def test_reload_picks_up_new_configuration(self, tmp_path) -> None:
        path = tmp_path / "cfg.yaml"
        path.write_text(VALID)
        manager = ConfigurationManager(Bootstrap(config_path=str(path)))
        assert len(manager.config.model_list) == 2

        path.write_text(
            """
model_list:
  - model_name: third-model
    litellm_params:
      model: openai/third
"""
        )
        manager.reload_snapshot()
        assert [e.model_name for e in manager.config.model_list] == ["third-model"]

    def test_invalid_reload_keeps_previous_snapshot(self, tmp_path) -> None:
        path = tmp_path / "cfg.yaml"
        path.write_text(VALID)
        manager = ConfigurationManager(Bootstrap(config_path=str(path)))
        before = manager.snapshot

        path.write_text("model_list: [broken")
        with pytest.raises(ConfigurationError):
            manager.reload_snapshot()

        assert manager.snapshot is before
        assert manager.config.litellm_settings.request_timeout == 300

    def test_listener_failure_rolls_back(self, tmp_path) -> None:
        path = tmp_path / "cfg.yaml"
        path.write_text(VALID)
        manager = ConfigurationManager(Bootstrap(config_path=str(path)))
        before = manager.snapshot
        seen = []

        def listener(snapshot):
            seen.append(snapshot.version)
            if snapshot.version > 1:
                raise RuntimeError("boom")

        manager.on_reload(listener)
        with pytest.raises(ConfigurationError, match="listener failed"):
            manager.reload_snapshot()
        assert manager.snapshot is before

    def test_reload_method_is_public_alias(self) -> None:
        manager = make_manager(VALID)
        assert manager.reload().version == 2

    def test_describe_redacts_credentials(self) -> None:
        manager = make_manager(VALID, environ={"FAST_KEY": "supersecret"})
        described = manager.describe()
        text = str(described)
        assert "supersecret" not in text
        assert "unused" not in text
        assert described["model_list"][0]["api_key"] == "**********"
        assert described["general_settings"]["master_key"] is None

    def test_describe_redacts_master_key_and_virtual_keys(self) -> None:
        manager = make_manager(
            VALID
            + """
general_settings:
  master_key: sk-top-secret
  virtual_keys:
    - key_name: team
      key_value: sk-team-secret
      models_allowed: [gpt-6-luna]
"""
        )
        described = manager.describe()
        assert described["general_settings"]["master_key"] == "**********"
        assert described["general_settings"]["virtual_keys"][0]["key_value"] == "**********"
        assert described["general_settings"]["virtual_keys"][0]["models_allowed"] == ["gpt-6-luna"]


class TestVirtualKeys:
    def test_virtual_key_defaults(self) -> None:
        manager = make_manager(
            VALID
            + """
general_settings:
  virtual_keys:
    - key_name: team
      key_value: sk-team
"""
        )
        vk = manager.config.general_settings.virtual_keys[0]
        assert vk.admin is False
        assert vk.disabled is False
        assert vk.expires_at is None
        assert vk.models_allowed == []
