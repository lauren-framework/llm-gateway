"""Unit tests: credentials, virtual key store, metrics, health."""
from __future__ import annotations

import pytest

from llm_gateway.core.authentication import Principal, VirtualKeyStore
from llm_gateway.core.configuration import Bootstrap, ConfigurationManager
from llm_gateway.core.credentials import REDACTED, CredentialManager
from llm_gateway.core.health import HealthManager
from llm_gateway.core.metrics import Histogram, MetricsManager
from llm_gateway.core.registry import ModelRegistry
from llm_gateway.core.resilience import CircuitState
from llm_gateway.core.store import OperationalStore, RequestRecord, hash_key
from llm_gateway.exceptions import AuthenticationError, ConfigurationError

CONFIG = """
model_list:
  - model_name: open
    litellm_params:
      model: anthropic/open
      api_base: http://a
  - model_name: locked
    litellm_params:
      model: anthropic/locked
      api_base: http://a
litellm_settings: {}
router_settings:
  cooldown_time: 0.02
general_settings:
  master_key: sk-master
  virtual_keys:
    - key_name: team
      key_value: sk-team
      models_allowed: [open]
    - key_name: admin-key
      key_value: sk-admin
      admin: true
    - key_name: revoked
      key_value: sk-dead
      disabled: true
    - key_name: old
      key_value: sk-old
      expires_at: "2000-01-01T00:00:00Z"
"""


def make_context(config_text: str = CONFIG, store: OperationalStore | None = None):
    manager = ConfigurationManager(Bootstrap(config_text=config_text))
    credentials = CredentialManager()
    registry = ModelRegistry(manager)
    keys = VirtualKeyStore(credentials, manager, store)
    health = HealthManager(registry, manager)
    return manager, keys, health, registry


class TestCredentialManager:
    def test_literal_passthrough(self) -> None:
        assert CredentialManager().resolve("abc") == "abc"

    def test_none_passthrough(self) -> None:
        assert CredentialManager().resolve(None) is None

    def test_os_environ_reference(self, monkeypatch) -> None:
        monkeypatch.setenv("GATEWAY_TEST_SECRET", "s3cr3t")
        assert CredentialManager().resolve("os.environ/GATEWAY_TEST_SECRET") == "s3cr3t"

    def test_env_colon_reference(self, monkeypatch) -> None:
        monkeypatch.setenv("GATEWAY_TEST_SECRET", "s3cr3t")
        assert CredentialManager().resolve("env:GATEWAY_TEST_SECRET") == "s3cr3t"

    def test_missing_reference_raises(self, monkeypatch) -> None:
        monkeypatch.delenv("GATEWAY_UNSET_VAR", raising=False)
        with pytest.raises(ConfigurationError, match="GATEWAY_UNSET_VAR"):
            CredentialManager().resolve("os.environ/GATEWAY_UNSET_VAR", context="master key")

    def test_redact(self) -> None:
        manager = CredentialManager()
        assert manager.redact("abc") == REDACTED
        assert manager.redact(None) is None
        assert manager.redact_mapping({"a": "1", "b": "2"}) == {"a": REDACTED, "b": REDACTED}
        assert manager.redact_mapping(None) == {}


class TestPrincipal:
    def test_can_access_model(self) -> None:
        assert Principal(name="p").can_access_model("anything")
        restricted = Principal(name="p", allowed_models=frozenset({"a"}))
        assert restricted.can_access_model("a")
        assert not restricted.can_access_model("b")


class TestVirtualKeyStore:
    def test_master_key_admin(self) -> None:
        _, keys, _, _ = make_context()
        principal = keys.authenticate("sk-master")
        assert principal.is_admin is True
        assert principal.name == "master"

    def test_virtual_key_restrictions(self) -> None:
        _, keys, _, _ = make_context()
        principal = keys.authenticate("sk-team")
        assert principal.is_admin is False
        assert principal.allowed_models == frozenset({"open"})
        assert principal.can_access_model("open")
        assert not principal.can_access_model("locked")

    def test_admin_virtual_key(self) -> None:
        _, keys, _, _ = make_context()
        assert keys.authenticate("sk-admin").is_admin is True

    def test_missing_token_raises(self) -> None:
        _, keys, _, _ = make_context()
        with pytest.raises(AuthenticationError, match="missing"):
            keys.authenticate(None)
        with pytest.raises(AuthenticationError):
            keys.authenticate("")

    def test_invalid_token_raises(self) -> None:
        _, keys, _, _ = make_context()
        with pytest.raises(AuthenticationError, match="invalid"):
            keys.authenticate("sk-wrong")

    def test_disabled_key_revoked(self) -> None:
        _, keys, _, _ = make_context()
        with pytest.raises(AuthenticationError, match="revoked"):
            keys.authenticate("sk-dead")

    def test_expired_key(self) -> None:
        _, keys, _, _ = make_context()
        with pytest.raises(AuthenticationError, match="expired"):
            keys.authenticate("sk-old")

    def test_anonymous_mode_when_no_keys(self) -> None:
        _, keys, _, _ = make_context(
            """
model_list:
  - model_name: m
    litellm_params:
      model: anthropic/m
"""
        )
        assert keys.anonymous_mode is True
        principal = keys.authenticate(None)
        assert principal.name == "anonymous"
        assert principal.is_admin is False

    def test_not_anonymous_when_virtual_key_present(self) -> None:
        _, keys, _, _ = make_context()
        assert keys.anonymous_mode is False
        assert keys.key_count == 4

    def test_database_backed_key(self, tmp_path) -> None:
        config = CONFIG + (
            "\ndatabase:\n  enabled: true\n  url: sqlite:///"
            + str(tmp_path / "ops.db").replace("\\", "/")
        )
        manager = ConfigurationManager(Bootstrap(config_text=config))
        store = OperationalStore(manager)
        store.upsert_key("sk-db-key", name="db-user", models_allowed=["open"], admin=False)
        keys = VirtualKeyStore(CredentialManager(), manager, store)
        principal = keys.authenticate("sk-db-key")
        assert principal.name == "db-user"
        with pytest.raises(AuthenticationError):
            keys.authenticate("sk-unknown")
        store.upsert_key("sk-db2", name="gone", disabled=True)
        with pytest.raises(AuthenticationError, match="revoked"):
            keys.authenticate("sk-db2")
        store.close()


class TestMetrics:
    def test_request_counter_and_latency_histogram(self) -> None:
        metrics = MetricsManager()
        metrics.record_request(model="m", provider="anthropic", status=200, duration_s=0.1)
        metrics.record_request(model="m", provider="anthropic", status=500, duration_s=0.3)
        text = metrics.render_prometheus()
        assert 'llm_gateway_requests_total{model="m",provider="anthropic",status="200"} 1' in text
        assert 'llm_gateway_requests_total{model="m",provider="anthropic",status="500"} 1' in text
        assert 'llm_gateway_request_duration_seconds_count{model="m"} 2' in text
        assert 'llm_gateway_request_duration_seconds_bucket{le="0.25",model="m"} 1' in text

    def test_ttft_histogram(self) -> None:
        metrics = MetricsManager()
        metrics.record_ttft(provider="openai", ttft_s=0.05)
        text = metrics.render_prometheus()
        assert 'llm_gateway_time_to_first_token_seconds_bucket{le="0.1",provider="openai"} 1' in text
        assert "llm_gateway_time_to_first_token_seconds_count{provider=\"openai\"} 1" in text

    def test_tokens_counter(self) -> None:
        metrics = MetricsManager()
        metrics.record_tokens(model="m", input_tokens=10, output_tokens=3)
        metrics.record_tokens(model="m", input_tokens=1, output_tokens=2)
        text = metrics.render_prometheus()
        assert 'llm_gateway_tokens_total{model="m",kind="input"} 11' in text
        assert 'llm_gateway_tokens_total{model="m",kind="output"} 5' in text
        assert 'llm_gateway_tokens_total{model="m",kind="total"} 16' in text

    def test_provider_errors(self) -> None:
        metrics = MetricsManager()
        metrics.record_provider_error(provider="anthropic", code="rate_limit_error")
        text = metrics.render_prometheus()
        assert 'llm_gateway_provider_errors_total{provider="anthropic",code="rate_limit_error"} 1' in text

    def test_gauges_and_reload_counter(self) -> None:
        metrics = MetricsManager()
        metrics.stream_started()
        metrics.stream_started()
        metrics.stream_finished()
        metrics.request_started()
        metrics.request_finished()
        metrics.record_reload(success=True)
        metrics.record_reload(success=False)
        text = metrics.render_prometheus()
        assert "llm_gateway_active_streams 1" in text
        assert "llm_gateway_concurrent_requests 0" in text
        assert 'llm_gateway_config_reloads_total{outcome="ok"} 1' in text
        assert 'llm_gateway_config_reloads_total{outcome="failed"} 1' in text

    def test_circuit_states_and_uptime(self) -> None:
        metrics = MetricsManager()
        text = metrics.render_prometheus({"dep-1": "open", "dep-2": "closed"})
        assert 'llm_gateway_circuit_state{deployment="dep-1"} 2' in text
        assert 'llm_gateway_circuit_state{deployment="dep-2"} 0' in text
        assert "llm_gateway_uptime_seconds" in text

    def test_label_escaping(self) -> None:
        metrics = MetricsManager()
        metrics.record_provider_error(provider='an"tho\nropic', code="x")
        text = metrics.render_prometheus()
        assert 'provider="an\\"tho\\nropic"' in text

    def test_snapshot(self) -> None:
        metrics = MetricsManager()
        metrics.record_request(model="m", provider="p", status=200, duration_s=0.01)
        snap = metrics.snapshot()
        assert snap["requests_total"] == {"m|p|200": 1}
        assert snap["active_streams"] == 0

    def test_histogram_render_cumulative(self) -> None:
        histogram = Histogram("h", (1.0, 2.0))
        histogram.observe(0.5)
        histogram.observe(1.5)
        histogram.observe(5.0)
        lines = histogram.render("h", "")
        buckets = {line.split("{le=")[1].split('"')[1]: int(line.rsplit(" ", 1)[1]) for line in lines if "_bucket" in line}
        assert buckets == {"1": 1, "2": 2, "+Inf": 3}
        assert any(line.startswith("h_sum") for line in lines)


class TestHealth:
    def test_readiness_with_models(self) -> None:
        _, _, health, _ = make_context()
        ready, detail = health.readiness()
        assert ready is True
        assert detail["models"] == 2

    def test_readiness_no_models(self) -> None:
        manager = ConfigurationManager(
            Bootstrap(config_text="model_list: []")
        )
        registry = ModelRegistry(manager)
        health = HealthManager(registry, manager)
        ready, detail = health.readiness()
        assert ready is False
        assert detail["reason"] == "no models configured"

    def test_all_circuits_open_unhealthy(self) -> None:
        _, _, health, _ = make_context()
        for deployment_id in health.breakers():
            health.record_failure(deployment_id, "x")
            health.record_failure(deployment_id, "x")
            health.record_failure(deployment_id, "x")
        ready, detail = health.readiness()
        assert ready is False
        assert detail["reason"] == "all deployments have open circuits"
        status, _ = health.overall()
        assert status == "unhealthy"

    def test_overall_degraded_when_one_open(self) -> None:
        _, _, health, _ = make_context()
        ids = list(health.breakers())
        health.record_failure(ids[0], "x")
        health.record_failure(ids[0], "x")
        health.record_failure(ids[0], "x")
        status, detail = health.overall()
        assert status == "degraded"
        assert detail["deployment_states"][ids[0]] == CircuitState.OPEN.value

    def test_recovery_via_success(self) -> None:
        _, _, health, _ = make_context()
        ids = list(health.breakers())
        for _ in range(3):
            health.record_failure(ids[0], "x")
        assert health.overall()[0] == "degraded"
        health.record_success(ids[0])
        assert health.overall()[0] == "healthy"

    def test_deployment_health_report(self) -> None:
        _, _, health, _ = make_context()
        first = next(iter(health.breakers()))
        health.record_failure(first, "kaboom")
        report = health.deployment_health()
        assert report[first]["last_error"] == "kaboom"
        assert report[first]["status"] == "healthy"  # one failure below threshold

    def test_rebuild_keeps_state_on_reload(self) -> None:
        manager, _keys, health, _registry = make_context()
        first = next(iter(health.breakers()))
        health.record_failure(first, "x")
        manager.reload_snapshot()
        assert health.breakers()[first].consecutive_failures == 1


class TestOperationalStore:
    def test_disabled_store_is_inert(self) -> None:
        manager = ConfigurationManager(Bootstrap(config_text=CONFIG))
        store = OperationalStore(manager)
        assert store.enabled is False
        assert store.path == ""
        store.log_request(RequestRecord(request_id="r", model="m", provider="p", status=200, latency_ms=1.0))
        assert store.recent_requests() == []
        assert store.find_key("x") is None
        assert store.list_keys() == []
        store.close()

    def test_request_log_roundtrip(self, tmp_path) -> None:
        config = CONFIG + (
            "\ndatabase:\n  enabled: true\n  url: sqlite:///" + str(tmp_path / "ops.db").replace("\\", "/")
        )
        manager = ConfigurationManager(Bootstrap(config_text=config))
        store = OperationalStore(manager)
        store.log_request(RequestRecord(request_id="r1", model="m", provider="p", status=200, latency_ms=2.5, input_tokens=3, output_tokens=4))
        rows = store.recent_requests()
        assert rows[0]["request_id"] == "r1"
        assert rows[0]["input_tokens"] == 3
        store.close()

    def test_sqlite_path_variants(self, tmp_path) -> None:
        from llm_gateway.core.store import _sqlite_path

        assert _sqlite_path("sqlite:////abs/x.db") == "/abs/x.db"
        assert _sqlite_path("./rel.db") == "./rel.db"
        with pytest.raises(ConfigurationError):
            _sqlite_path("sqlite:x")

    def test_hash_key_stable(self) -> None:
        assert hash_key("abc") == hash_key("abc")
        assert hash_key("abc") != hash_key("abd")
