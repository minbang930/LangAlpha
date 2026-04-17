"""Treasury yield curve adapter for free-compat."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from datetime import date
from typing import Any

import httpx

from .cache import AsyncTTLCache


_DEFAULT_USER_AGENT = os.getenv(
    "FREE_COMPAT_USER_AGENT",
    "LangAlpha free-compat support@example.com",
)

_TREASURY_FIELD_MAP = {
    "BC_1MONTH": "month1",
    "BC_2MONTH": "month2",
    "BC_3MONTH": "month3",
    "BC_6MONTH": "month6",
    "BC_1YEAR": "year1",
    "BC_2YEAR": "year2",
    "BC_3YEAR": "year3",
    "BC_5YEAR": "year5",
    "BC_7YEAR": "year7",
    "BC_10YEAR": "year10",
    "BC_20YEAR": "year20",
    "BC_30YEAR": "year30",
}


def parse_treasury_rates_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse the Treasury XML feed into FMP-like rate rows."""

    if not xml_text.strip():
        return []

    root = ET.fromstring(xml_text)
    namespace = {
        "atom": "http://www.w3.org/2005/Atom",
        "d": "http://schemas.microsoft.com/ado/2007/08/dataservices",
    }

    output: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", namespace):
        row: dict[str, Any] = {}
        for source_name, target_name in _TREASURY_FIELD_MAP.items():
            element = entry.find(f".//d:{source_name}", namespace)
            if element is None or element.text in (None, ""):
                continue
            row[target_name] = float(element.text)
        date_element = entry.find(".//d:NEW_DATE", namespace)
        if date_element is not None and date_element.text:
            row["date"] = date_element.text[:10]
        if row.get("date"):
            output.append(row)

    output.sort(key=lambda row: row.get("date", ""), reverse=True)
    return output


class TreasuryAdapter:
    """Treasury XML feed adapter."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache: AsyncTTLCache | None = None,
        user_agent: str | None = None,
    ) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None
        self._cache = cache or AsyncTTLCache(ttl_seconds=3600)
        self._user_agent = user_agent or _DEFAULT_USER_AGENT

    async def get_rates(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[dict[str, Any]]:
        async def _fetch() -> list[dict[str, Any]]:
            client = await self._get_client()
            rows: list[dict[str, Any]] = []
            seen_dates: set[str] = set()
            for year in _years_to_fetch(from_date, to_date):
                response = await client.get(
                    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml",
                    params={
                        "data": "daily_treasury_yield_curve",
                        "field_tdr_date_value": str(year),
                    },
                    headers={"User-Agent": self._user_agent},
                )
                response.raise_for_status()
                for row in parse_treasury_rates_xml(response.text):
                    row_date = row.get("date")
                    if not row_date or row_date in seen_dates:
                        continue
                    if from_date and row_date < from_date:
                        continue
                    if to_date and row_date > to_date:
                        continue
                    seen_dates.add(row_date)
                    rows.append(row)

            rows.sort(key=lambda row: row.get("date", ""), reverse=True)
            return rows

        cache_key = f"treasury:{from_date or 'latest'}:{to_date or 'latest'}"
        return await self._cache.get_or_set(cache_key, _fetch)

    async def close(self) -> None:
        if self._http_client is not None and self._owns_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        return self._http_client


def _years_to_fetch(from_date: str | None, to_date: str | None) -> list[int]:
    if from_date:
        start_year = int(from_date[:4])
    elif to_date:
        start_year = int(to_date[:4])
    else:
        start_year = date.today().year

    end_year = int(to_date[:4]) if to_date else start_year
    if end_year < start_year:
        start_year, end_year = end_year, start_year
    return list(range(start_year, end_year + 1))
