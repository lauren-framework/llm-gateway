"""Integration tests: operational endpoints, config reload, persistence."""
from __future__ import annotations

import time

from testing_utils import MASTER_KEY, auth_headers


class TestPublicOperational:
    def test_root_banner(self, client) -> None:
        response = client.get("/")
        assert response.status_code == 200
        body = response.json()
        assert body["service"] == "llm-gateway"
        assert body["config_version"] >= 1
        assert body["models"] == 2

    def test_health_report(self, client) -> None:
        response = client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "healthy"
        assert body["models"] == 2
        assert len(body["deployments"]) == 2

    def test_liveliness(self, client) -> None:
        response = client.get("/health/liveliness")
        assert response.status_code == 200
        assert response.json() == {"status": "alive"}

    def test_readiness(self, client) -> None:
        response = client.get("/health/readiness")
        assert response.status_code == 200
        assert response.json()["status"] == "ready"

    def test_openapi_schema(self, client) -> None:
        response = client.get("/openapi.json")
        assert response.status_code == 200
        schema = response.json()
        assert "/v1/messages" in schema["paths"]
        assert "/v1/chat/completions" in schema["paths"]


class TestAdminOperational:
    def test_metrics_exposition(self, client) -> None:
        client.post(
            "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
            headers=auth_headers(),
        )
        response = client.get("/metrics", headers=auth_headers())
        assert response.status_code == 200
        assert response.headers.get("content-type", "").startswith("text/plain")
        text = response.text
        assert "llm_gateway_requests_total" in text
        assert "llm_gateway_uptime_seconds" in text
        assert "llm_gateway_circuit_state" in text

    def test_config_endpoint_redacted(self, client, upstream) -> None:
        response = client.get("/config", headers=auth_headers())
        assert response.status_code == 200
        text = response.text
        assert "unused" not in text
        assert MASTER_KEY not in text
        body = response.json()
        assert body["model_list"][0]["api_key"] == "**********"
        assert body["version"] >= 1

    def test_config_reload_endpoint(self, tmp_path, upstream, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        path = tmp_path / "cfg.yaml"
        path.write_text(make_config())
        app = create_app(config_path=str(path))
        with TestClient(app) as client:
            assert client.get("/v1/models", headers=auth_headers()).json()["data"]
            # write a new model into the config file and reload
            path.write_text(
                make_config(
                    extra_models=(
                        "  - model_name: added-later\n"
                        "    litellm_params:\n"
                        "      model: openai/added\n"
                        "      api_base: http://127.0.0.1:1/v1\n"
                        "      api_key: unused\n"
                    )
                )
            )
            response = client.post("/config/reload", headers=auth_headers())
            assert response.status_code == 200
            assert response.json()["status"] == "reloaded"
            ids = {entry["id"] for entry in client.get("/v1/models", headers=auth_headers()).json()["data"]}
            assert "added-later" in ids

    def test_failed_reload_keeps_serving(self, tmp_path, upstream, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        path = tmp_path / "cfg.yaml"
        path.write_text(make_config())
        app = create_app(config_path=str(path))
        with TestClient(app) as client:
            path.write_text("model_list: [oops")
            response = client.post("/config/reload", headers=auth_headers())
            assert response.status_code == 500
            # the previous snapshot still serves traffic
            ok = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                headers=auth_headers(),
            )
            assert ok.status_code == 200

    def test_requests_endpoint_without_persistence(self, client) -> None:
        response = client.get("/requests", headers=auth_headers())
        assert response.status_code == 200
        assert response.json()["persistent"] is False


class TestPersistence:
    def test_request_log_and_db_keys(self, tmp_path, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        db_path = tmp_path / "ops" / "gateway.db"
        config = make_config(database={"enabled": True, "url": f"sqlite:///{db_path}"})
        app = create_app(config_text=config)
        with TestClient(app) as client:
            ok = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                headers=auth_headers(),
            )
            assert ok.status_code == 200
            rows = []
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                response = client.get("/requests", headers=auth_headers())
                assert response.json()["persistent"] is True
                rows = response.json()["data"]
                if rows:
                    break
                time.sleep(0.1)
            assert rows and rows[0]["model"] == "gpt-6-luna"
            assert rows[0]["input_tokens"] == 11
            # no prompts or credentials in the log
            assert "Hello" not in str(rows)
            assert db_path.exists()
