"""Damodaran market risk premium adapter for free-compat."""

from __future__ import annotations

import csv
import io
import os
from typing import Any

import httpx

from .cache import AsyncTTLCache


_DEFAULT_USER_AGENT = os.getenv(
    "FREE_COMPAT_USER_AGENT",
    "LangAlpha free-compat support@example.com",
)


def parse_country_risk_premium_csv(text: str) -> list[dict[str, Any]]:
    """Parse country risk premium CSV into a stable list of records."""

    reader = csv.DictReader(io.StringIO(text))
    output: list[dict[str, Any]] = []

    for row in reader:
        country = (row.get("Country") or "").strip()
        if not country:
            continue
        try:
            country_risk = float(row.get("Country Risk Premium") or 0)
            total_erp = float(row.get("Total ERP") or 0)
        except (TypeError, ValueError):
            continue

        output.append(
            {
                "country": country,
                "countryRiskPremium": country_risk,
                "totalEquityRiskPremium": total_erp,
            }
        )

    output.sort(key=lambda row: row["country"])
    return output


class DamodaranAdapter:
    """Damodaran risk premium adapter."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache: AsyncTTLCache | None = None,
        user_agent: str | None = None,
    ) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None
        self._cache = cache or AsyncTTLCache(ttl_seconds=86400)
        self._user_agent = user_agent or _DEFAULT_USER_AGENT

    async def get_market_risk_premium(self) -> list[dict[str, Any]]:
        async def _fetch() -> list[dict[str, Any]]:
            client = await self._get_client()
            response = await client.get(
                "https://www.stern.nyu.edu/~adamodar/pc/datasets/ctryprem.csv",
                headers={"User-Agent": self._user_agent},
            )
            response.raise_for_status()
            return parse_country_risk_premium_csv(response.text)

        return await self._cache.get_or_set("damodaran:country-risk-premium", _fetch)

    async def close(self) -> None:
        if self._http_client is not None and self._owns_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        return self._http_client
