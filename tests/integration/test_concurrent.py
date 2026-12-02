"""Integration tests: concurrent request handling."""
from __future__ import annotations

import asyncio

from testing_utils import auth_headers


async def _run_concurrent_non_streaming(app, n: int) -> list[int]:
    from lauren.testing import AsyncTestClient

    async with AsyncTestClient(app) as client:

        async def one(i: int):
            response = await client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 16, "messages": [{"role": "user", "content": f"msg {i}"}]},
                headers=auth_headers(),
            )
            return response.status_code

        return await asyncio.gather(*(one(i) for i in range(n)))


async def _run_concurrent_streaming(app, n: int) -> list[int]:
    from lauren.testing import AsyncTestClient

    async with AsyncTestClient(app) as client:

        async def one(i: int):
            async with client.stream(
                "POST",
                "/v1/chat/completions",
                json={
                    "model": "fast-model",
                    "messages": [{"role": "user", "content": f"msg {i}"}],
                    "stream": True,
                },
                headers=auth_headers(),
            ) as response:
                chunks = [line async for line in response.aiter_lines() if line]
            assert chunks[-1] == "data: [DONE]"
            return response.status_code

        return await asyncio.gather(*(one(i) for i in range(n)))


class TestConcurrentRequests:
    async def test_concurrent_non_streaming(self, make_app) -> None:
        app = make_app()
        statuses = await _run_concurrent_non_streaming(app, 16)
        assert all(status == 200 for status in statuses)

    async def test_concurrent_streaming(self, make_app) -> None:
        app = make_app()
        statuses = await _run_concurrent_streaming(app, 8)
        assert all(status == 200 for status in statuses)

    async def test_mixed_concurrent_traffic(self, make_app) -> None:
        from lauren.testing import AsyncTestClient

        app = make_app()
        async with AsyncTestClient(app) as client:

            async def message(i: int):
                response = await client.post(
                    "/v1/messages",
                    json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                    headers=auth_headers(),
                )
                return response.status_code

            async def chat(i: int):
                response = await client.post(
                    "/v1/chat/completions",
                    json={"model": "fast-model", "messages": [{"role": "user", "content": "x"}]},
                    headers=auth_headers(),
                )
                return response.status_code

            async def models(i: int):
                response = await client.get("/v1/models", headers=auth_headers())
                return response.status_code

            tasks = []
            for i in range(6):
                tasks.append(message(i))
                tasks.append(chat(i))
                tasks.append(models(i))
            statuses = await asyncio.gather(*tasks)
        assert all(status == 200 for status in statuses)
