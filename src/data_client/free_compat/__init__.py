"""Singleton accessors for the free-compat data path."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from .client import FreeCompatClient
from .macro_client import FreeCompatMacroClient

__all__ = [
    "FreeCompatClient",
    "FreeCompatMacroClient",
    "close_free_compat_client",
    "close_free_compat_macro_client",
    "free_compat_lifespan",
    "get_free_compat_client",
    "get_free_compat_macro_client",
]

_free_compat_client: FreeCompatClient | None = None
_free_compat_macro_client: FreeCompatMacroClient | None = None
_client_lock = asyncio.Lock()
_macro_lock = asyncio.Lock()


async def get_free_compat_client() -> FreeCompatClient:
    global _free_compat_client
    async with _client_lock:
        if _free_compat_client is None:
            _free_compat_client = FreeCompatClient()
        return _free_compat_client


async def close_free_compat_client() -> None:
    global _free_compat_client
    async with _client_lock:
        if _free_compat_client is not None:
            await _free_compat_client.close()
            _free_compat_client = None


async def get_free_compat_macro_client() -> FreeCompatMacroClient:
    global _free_compat_macro_client
    async with _macro_lock:
        if _free_compat_macro_client is None:
            _free_compat_macro_client = FreeCompatMacroClient()
        return _free_compat_macro_client


async def close_free_compat_macro_client() -> None:
    global _free_compat_macro_client
    async with _macro_lock:
        if _free_compat_macro_client is not None:
            await _free_compat_macro_client.close()
            _free_compat_macro_client = None


@asynccontextmanager
async def free_compat_lifespan(app):
    yield
    await close_free_compat_client()
    await close_free_compat_macro_client()
