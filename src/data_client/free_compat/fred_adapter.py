"""FRED-backed macro adapter for free-compat."""

from __future__ import annotations

import csv
import io
import os
from typing import Any

import httpx

from .cache import AsyncTTLCache


DEFAULT_FRED_SERIES_MAP: dict[str, str] = {
    "GDP": "GDP",
    "CPI": "CPIAUCSL",
    "gdp": "GDP",
    "cpi": "CPIAUCSL",
    "unemployment": "UNRATE",
    "unemploymentRate": "UNRATE",
    "federalFundsRate": "FEDFUNDS",
    "inflationRate": "FPCPITOTLZGUSA",
    "retailSales": "RSAFS",
    "industrialProductionTotalIndex": "INDPRO",
    "housingStarts": "HOUST",
    "consumerSentiment": "UMCSENT",
    "nonFarmPayrolls": "PAYEMS",
}


def parse_fred_series_observations(
    payload: dict[str, Any],
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Normalize FRED JSON observations into FMP-like rows."""

    observations = payload.get("observations", [])
    output: list[dict[str, Any]] = []
    for observation in observations:
        value = observation.get("value")
        if value in (None, ".", ""):
            continue
        try:
            normalized = float(value)
        except (TypeError, ValueError):
            continue
        output.append({"date": observation.get("date"), "value": normalized})

    output.sort(key=lambda row: row.get("date", ""), reverse=True)
    return output[:limit]


def parse_fred_series_csv(text: str, limit: int = 50) -> list[dict[str, Any]]:
    """Parse public FRED CSV data when an API key is not configured."""

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    if not fieldnames:
        return []

    date_key = next(
        (name for name in fieldnames if name and name.strip().lower() in {"date", "observation_date"}),
        fieldnames[0],
    )
    value_key = next((name for name in fieldnames if name != date_key), None)
    if value_key is None:
        return []

    rows = []
    for row in reader:
        value = row.get(value_key)
        if value in (None, ".", ""):
            continue
        try:
            normalized = float(value)
        except (TypeError, ValueError):
            continue
        rows.append({"date": row.get(date_key), "value": normalized})

    rows.sort(key=lambda item: item.get("date", ""), reverse=True)
    return rows[:limit]


class FREDAdapter:
    """Small FRED adapter with optional API-key usage."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache: AsyncTTLCache | None = None,
        api_key: str | None = None,
        series_map: dict[str, str] | None = None,
    ) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None
        self._cache = cache or AsyncTTLCache(ttl_seconds=3600)
        self._api_key = api_key or os.getenv("FRED_API_KEY")
        self._series_map = series_map or DEFAULT_FRED_SERIES_MAP

    async def get_indicator(self, name: str, limit: int = 50) -> list[dict[str, Any]]:
        series_id = self._resolve_series_id(name)

        async def _fetch() -> list[dict[str, Any]]:
            client = await self._get_client()
            if self._api_key:
                response = await client.get(
                    "https://api.stlouisfed.org/fred/series/observations",
                    params={
                        "series_id": series_id,
                        "api_key": self._api_key,
                        "file_type": "json",
                        "sort_order": "desc",
                        "limit": limit,
                    },
                )
                response.raise_for_status()
                return parse_fred_series_observations(response.json(), limit=limit)

            response = await client.get(
                "https://fred.stlouisfed.org/graph/fredgraph.csv",
                params={"id": series_id},
            )
            response.raise_for_status()
            return parse_fred_series_csv(response.text, limit=limit)

        return await self._cache.get_or_set(f"fred:{series_id}:{limit}", _fetch)

    async def close(self) -> None:
        if self._http_client is not None and self._owns_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0)
        return self._http_client

    def _resolve_series_id(self, name: str) -> str:
        if name in self._series_map:
            return self._series_map[name]

        lowered = name.lower()
        for alias, series_id in self._series_map.items():
            if alias.lower() == lowered:
                return series_id

        return name
