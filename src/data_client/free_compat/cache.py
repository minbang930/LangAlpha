"""Small async cache with TTL + single-flight de-duplication."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable


class AsyncTTLCache:
    """In-memory cache with optional JSON disk persistence."""

    def __init__(
        self,
        ttl_seconds: int = 300,
        cache_dir: str | None = None,
    ) -> None:
        env_cache_dir = os.getenv("FREE_COMPAT_CACHE_DIR")
        self._ttl_seconds = ttl_seconds
        self._memory: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._locks_guard = asyncio.Lock()
        resolved_dir = cache_dir or env_cache_dir
        self._cache_dir = Path(resolved_dir) if resolved_dir else None
        if self._cache_dir:
            self._cache_dir.mkdir(parents=True, exist_ok=True)

    async def get(self, key: str) -> Any | None:
        now = time.time()
        cached = self._memory.get(key)
        if cached and cached[0] > now:
            return cached[1]
        if cached:
            self._memory.pop(key, None)

        if not self._cache_dir:
            return None

        path = self._path_for_key(key)
        if not path.exists():
            return None

        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        expires_at = float(payload.get("expires_at", 0))
        if expires_at <= now:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        value = payload.get("value")
        self._memory[key] = (expires_at, value)
        return value

    async def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> Any:
        ttl = ttl_seconds or self._ttl_seconds
        expires_at = time.time() + ttl
        self._memory[key] = (expires_at, value)

        if self._cache_dir:
            path = self._path_for_key(key)
            try:
                path.write_text(
                    json.dumps({"expires_at": expires_at, "value": value}),
                    encoding="utf-8",
                )
            except (OSError, TypeError, ValueError):
                # Disk persistence is best-effort only.
                pass

        return value

    async def get_or_set(
        self,
        key: str,
        factory: Callable[[], Awaitable[Any]],
        ttl_seconds: int | None = None,
    ) -> Any:
        cached = await self.get(key)
        if cached is not None:
            return cached

        async with self._locks_guard:
            lock = self._locks.setdefault(key, asyncio.Lock())

        async with lock:
            cached = await self.get(key)
            if cached is not None:
                return cached
            value = await factory()
            return await self.set(key, value, ttl_seconds=ttl_seconds)

    def _path_for_key(self, key: str) -> Path:
        safe_name = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in key)
        return self._cache_dir / f"{safe_name}.json"  # type: ignore[operator]
