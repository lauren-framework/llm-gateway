"""Performance benchmarks (marked ``performance``).

Loose, non-flaky thresholds; each benchmark prints its measurements so
regressions surface in CI logs. These quantify the gateway's overhead, not
upstream latency.
"""
from __future__ import annotations

import asyncio
import time
import tracemalloc

import httpx
import pytest
from testing_utils import auth_headers

pytestmark = pytest.mark.performance


class TestLatencyOverhead:
    def test_non_streaming_overhead(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        payload = {"model": "fast-model", "messages": [{"role": "user", "content": "hi"}]}
        app = create_app(config_text=make_config())

        # direct upstream baseline
        with httpx.Client(base_url=upstream_server.base_url) as direct:
            direct_times = []
            for _ in range(20):
                t0 = time.monotonic()
                direct.post("/chat/completions", json=payload)
                direct_times.append(time.monotonic() - t0)
        baseline = sorted(direct_times)[len(direct_times) // 2]

        with TestClient(app) as client:
            gateway_times = []
            for _ in range(20):
                t0 = time.monotonic()
                response = client.post("/v1/chat/completions", json=payload, headers=auth_headers())
                assert response.status_code == 200
                gateway_times.append(time.monotonic() - t0)
        overhead = sorted(gateway_times)[len(gateway_times) // 2] - baseline

        print(f"\nnon-streaming: gateway median {sorted(gateway_times)[5] * 1000:.1f}ms, "
              f"direct median {baseline * 1000:.1f}ms, overhead {overhead * 1000:.1f}ms")
        assert overhead < 0.25, f"gateway overhead {overhead * 1000:.0f}ms exceeds 250ms"

    def test_streaming_ttft_overhead(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        payload = {"model": "fast-model", "messages": [{"role": "user", "content": "hi"}], "stream": True}
        app = create_app(config_text=make_config())

        def direct_ttft() -> float:
            with httpx.Client(base_url=upstream_server.base_url) as client:
                start = time.monotonic()
                with client.stream("POST", "/chat/completions", json=payload) as response:
                    for line in response.iter_lines():
                        if line:
                            return time.monotonic() - start
            return float("inf")

        baseline = min(direct_ttft() for _ in range(10))

        with TestClient(app) as client:
            gateway_ttfts = []
            for _ in range(10):
                start = time.monotonic()
                with client.stream("POST", "/v1/chat/completions", json=payload, headers=auth_headers()) as response:
                    for line in response.iter_lines():
                        if line:
                            gateway_ttfts.append(time.monotonic() - start)
                            break
        gateway = min(gateway_ttfts)
        print(f"\nTTFT: direct {baseline * 1000:.1f}ms, gateway {gateway * 1000:.1f}ms")
        assert gateway - baseline < 0.5, f"TTFT overhead {(gateway - baseline) * 1000:.0f}ms exceeds 500ms"


class TestThroughput:
    async def test_concurrent_throughput(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config(max_concurrent=64))
        async with AsyncTestClient(app) as client:
            start = time.monotonic()
            results = await asyncio.gather(
                *(
                    client.post(
                        "/v1/chat/completions",
                        json={"model": "fast-model", "messages": [{"role": "user", "content": f"m{i}"}]},
                        headers=auth_headers(),
                    )
                    for i in range(50)
                )
            )
            elapsed = time.monotonic() - start
        assert all(r.status_code == 200 for r in results)
        rate = len(results) / elapsed
        print(f"\nthroughput: {len(results)} requests in {elapsed:.2f}s ({rate:.0f} rps)")
        assert rate > 20, f"throughput {rate:.0f} rps below floor"

    async def test_concurrent_streams(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config(max_concurrent=16))
        async with AsyncTestClient(app) as client:
            start = time.monotonic()

            async def one(i: int) -> int:
                async with client.stream(
                    "POST",
                    "/v1/messages",
                    json={"model": "gpt-6-luna", "max_tokens": 16, "stream": True,
                          "messages": [{"role": "user", "content": f"s{i}"}]},
                    headers=auth_headers(),
                ) as response:
                    count = 0
                    async for _ in response.aiter_lines():
                        count += 1
                    return response.status_code

            statuses = await asyncio.gather(*(one(i) for i in range(10)))
        elapsed = time.monotonic() - start
        assert all(s == 200 for s in statuses)
        print(f"\n10 concurrent streams completed in {elapsed:.2f}s")
        assert elapsed < 15


class TestConfigurationAndRoutingOverhead:
    def test_config_lookup_overhead(self, make_app) -> None:
        app = make_app()
        config_manager = asyncio.run(app.container.resolve(_resolve_cm()))
        t0 = time.perf_counter()
        for _ in range(10_000):
            _ = config_manager.config.litellm_settings.request_timeout
            _ = config_manager.snapshot.version
        elapsed = time.perf_counter() - t0
        print(f"\nconfig lookup: {elapsed / 10_000 * 1e6:.2f}us per access")
        assert elapsed / 10_000 < 0.001  # < 1ms per access (realistic: <10us)

    def test_routing_overhead(self, make_app) -> None:
        app = make_app()
        router = asyncio.run(app.container.resolve(_resolve_router()))
        t0 = time.perf_counter()
        for _ in range(1_000):
            router.select_candidates("gpt-6-luna")
            router.select_candidates("fast-model")
        elapsed = time.perf_counter() - t0
        per_call = elapsed / 2_000 * 1e6
        print(f"\nrouting: {per_call:.1f}us per selection")
        assert per_call < 1_000  # microseconds, generous bound


class TestMemory:
    async def test_stream_relay_memory_is_bounded(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.openai_stream_chunks = [
            {"id": "mem", "object": "chat.completion.chunk", "model": "fast-model",
             "choices": [{"index": 0, "delta": {"content": "x" * 128}, "finish_reason": None}]}
            for _ in range(2000)
        ] + [
            {"id": "mem", "object": "chat.completion.chunk", "model": "fast-model",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            "[DONE]",
        ]
        app = create_app(config_text=make_config())
        tracemalloc.start()
        async with AsyncTestClient(app) as client:
            async with client.stream(
                "POST", "/v1/chat/completions",
                json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}], "stream": True},
                headers=auth_headers(),
            ) as response:
                received = 0
                async for _line in response.aiter_lines():
                    received += 1
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert received >= 2001
        print(f"\nstream relay peak memory: {peak / 1e6:.1f}MB for 2000 chunks")
        assert peak < 50 * 1e6, f"relay buffered the stream: peak {peak / 1e6:.0f}MB"


def _resolve_cm():
    from llm_gateway.core.configuration import ConfigurationManager

    return ConfigurationManager


def _resolve_router():
    from llm_gateway.core.router import ModelRouter

    return ModelRouter
