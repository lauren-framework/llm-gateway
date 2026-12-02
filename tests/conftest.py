"""Shared fixtures: mock upstream servers and gateway app factory."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "helpers"))

from mock_upstream import MockUpstream, MockUpstreamServer  # noqa: E402
from testing_utils import build_config  # noqa: E402,F401


@pytest.fixture()
def upstream() -> MockUpstream:
    return MockUpstream()


@pytest.fixture()
def upstream_server(upstream: MockUpstream):
    with MockUpstreamServer(upstream) as server:
        yield server


@pytest.fixture()
def make_config(upstream_server):
    """Factory for in-memory gateway configs bound to the mock upstream."""

    def _make(**kwargs) -> str:
        return build_config(upstream_server.base_url, **kwargs)

    return _make


@pytest.fixture()
def make_app(make_config):
    """Factory building a compiled gateway app (not started)."""
    from llm_gateway.main import create_app

    def _make(**kwargs):
        allowed = set(build_config.__code__.co_varnames)
        config_kwargs = {k: v for k, v in kwargs.items() if k in allowed}
        config_text = kwargs.pop("config_text", None) or make_config(**config_kwargs)
        return create_app(config_text=config_text)

    return _make


@pytest.fixture()
def app(make_app):
    return make_app()


@pytest.fixture()
def client(app):
    from lauren.testing import TestClient

    with TestClient(app) as test_client:
        yield test_client
