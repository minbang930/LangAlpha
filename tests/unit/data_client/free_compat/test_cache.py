from __future__ import annotations

import asyncio

import pytest

from src.data_client.free_compat.cache import AsyncTTLCache


@pytest.mark.asyncio
async def test_async_ttl_cache_single_flight():
    cache = AsyncTTLCache(ttl_seconds=60)
    started = asyncio.Event()
    release = asyncio.Event()
    call_count = 0

    async def factory() -> dict[str, int]:
        nonlocal call_count
        call_count += 1
        started.set()
        await release.wait()
        return {"value": 42}

    first = asyncio.create_task(cache.get_or_set("alpha", factory))
    await started.wait()
    second = asyncio.create_task(cache.get_or_set("alpha", factory))
    release.set()

    assert await first == {"value": 42}
    assert await second == {"value": 42}
    assert call_count == 1
