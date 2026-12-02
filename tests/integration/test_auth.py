"""Integration tests: authentication, key restrictions and revocation."""
from __future__ import annotations

from testing_utils import MASTER_KEY, RESTRICTED_KEY, TEAM_KEY, auth_headers


def config_kwargs() -> dict:
    return {
        "virtual_keys": [
            {"key_name": "team", "key_value": TEAM_KEY},
            {"key_name": "restricted", "key_value": RESTRICTED_KEY, "models_allowed": ["fast-model"]},
        ]
    }


class TestAuthenticationFailures:
    def test_missing_credentials_401(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
            )
            assert response.status_code == 401
            assert response.json()["error"]["type"] == "authentication_error"

    def test_invalid_token_401(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.get("/v1/models", headers=auth_headers("sk-wrong"))
            assert response.status_code == 401

    def test_x_api_key_accepted(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.get("/v1/models", headers={"x-api-key": TEAM_KEY})
            assert response.status_code == 200

    def test_revoked_key_rejected(self, make_app) -> None:
        from lauren.testing import TestClient

        keys = {"virtual_keys": [{"key_name": "dead", "key_value": "sk-dead", "disabled": True}]}
        with TestClient(make_app(**keys)) as client:
            response = client.get("/v1/models", headers=auth_headers("sk-dead"))
            assert response.status_code == 401
            assert "revoked" in response.json()["error"]["message"]

    def test_expired_key_rejected(self, make_app) -> None:
        from lauren.testing import TestClient

        keys = {"virtual_keys": [{"key_name": "old", "key_value": "sk-old", "expires_at": "2000-01-01T00:00:00Z"}]}
        with TestClient(make_app(**keys)) as client:
            response = client.get("/v1/models", headers=auth_headers("sk-old"))
            assert response.status_code == 401
            assert "expired" in response.json()["error"]["message"]

    def test_anonymous_mode_allows_chat_but_not_admin(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(master_key=None)) as client:
            ok = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
            )
            assert ok.status_code == 200
            assert client.get("/metrics").status_code == 403
            assert client.get("/config").status_code == 403


class TestKeyRestrictions:
    def test_restricted_key_allowed_model(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.post(
                "/v1/chat/completions",
                json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}]},
                headers=auth_headers(RESTRICTED_KEY),
            )
            assert response.status_code == 200

    def test_restricted_key_denied_model(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.post(
                "/v1/chat/completions",
                json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "hi"}]},
                headers=auth_headers(RESTRICTED_KEY),
            )
            assert response.status_code == 403
            assert "may not access" in response.json()["error"]["message"]

    def test_restricted_key_model_list_filtered(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.get("/v1/models", headers=auth_headers(RESTRICTED_KEY))
            ids = {entry["id"] for entry in response.json()["data"]}
            assert ids == {"fast-model"}

    def test_unrestricted_key_sees_all_models(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            response = client.get("/v1/models", headers=auth_headers(TEAM_KEY))
            ids = {entry["id"] for entry in response.json()["data"]}
            assert ids == {"fast-model", "gpt-6-luna"}


class TestAdminEndpoints:
    def test_master_key_is_admin(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            assert client.get("/config", headers=auth_headers(MASTER_KEY)).status_code == 200
            assert client.get("/metrics", headers=auth_headers(MASTER_KEY)).status_code == 200

    def test_virtual_key_without_admin_denied(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            assert client.get("/config", headers=auth_headers(TEAM_KEY)).status_code == 403
            assert client.get("/metrics", headers=auth_headers(TEAM_KEY)).status_code == 403
            assert client.post("/config/reload", headers=auth_headers(TEAM_KEY)).status_code == 403

    def test_admin_virtual_key_allowed(self, make_app) -> None:
        from lauren.testing import TestClient

        keys = {"virtual_keys": [{"key_name": "ops", "key_value": "sk-ops", "admin": True}]}
        with TestClient(make_app(**keys)) as client:
            assert client.get("/metrics", headers=auth_headers("sk-ops")).status_code == 200

    def test_reload_requires_auth(self, make_app) -> None:
        from lauren.testing import TestClient

        with TestClient(make_app(**config_kwargs())) as client:
            assert client.post("/config/reload").status_code == 401
