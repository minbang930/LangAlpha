"""Macro orchestration for the free-compat path."""

from __future__ import annotations

import asyncio
import os
import re
from datetime import date, datetime, timedelta
from html import unescape
from typing import Any

import httpx

from .cache import AsyncTTLCache
from .damodaran_adapter import DamodaranAdapter
from .financial_source import YahooCompatGateway
from .fred_adapter import FREDAdapter
from .schemas import CompatResult, ensure_warnings
from .treasury_adapter import TreasuryAdapter


_DEFAULT_USER_AGENT = os.getenv(
    "FREE_COMPAT_USER_AGENT",
    "LangAlpha free-compat support@example.com",
)
_DATE_PATTERN = re.compile(
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}",
    re.IGNORECASE,
)


def _parse_iso_date(value: str | None, *, default: date) -> date:
    if not value:
        return default
    return date.fromisoformat(value)


def _format_event_datetime(value: date, time_str: str = "08:30 AM") -> str:
    parsed_time = datetime.strptime(time_str, "%I:%M %p").time()
    return datetime.combine(value, parsed_time).strftime("%Y-%m-%d %H:%M:%S")


def _parse_month_day(value: str, year: int) -> date:
    return datetime.strptime(f"{value} {year}", "%B %d %Y").date()


def _normalize_text(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())


class OfficialUSEconomicCalendarAdapter:
    """Best-effort US-centric economic calendar backed by official release pages."""

    _BLS_CPI_URL = "https://www.bls.gov/schedule/news_release/cpi.htm"
    _BLS_EMPLOYMENT_URL = "https://www.bls.gov/schedule/news_release/empsit.htm"
    _BEA_SCHEDULE_URL = "https://www.bea.gov/news/schedule"

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache: AsyncTTLCache | None = None,
        user_agent: str | None = None,
    ) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None
        self._cache = cache or AsyncTTLCache(ttl_seconds=21600)
        self._user_agent = user_agent or _DEFAULT_USER_AGENT

    async def get_calendar(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        today = date.today()
        start = _parse_iso_date(from_date, default=today)
        end = _parse_iso_date(to_date, default=start + timedelta(days=7))
        cache_key = f"economic-calendar:{start.isoformat()}:{end.isoformat()}"
        return await self._cache.get_or_set(
            cache_key,
            lambda: self._build_payload(start, end),
        )

    async def _build_payload(self, start: date, end: date) -> dict[str, Any]:
        provider_breakdown: dict[str, str] = {"calendar": "official-us-schedules"}
        warnings: list[str] = [
            "Economic calendar is best-effort and US-centric in free-compat mode.",
        ]

        bea_task = self._fetch_bea_schedule(start, end)
        cpi_task = self._fetch_bls_next_release(
            self._BLS_CPI_URL,
            event_name="Consumer Price Index",
            start=start,
            end=end,
        )
        employment_task = self._fetch_bls_next_release(
            self._BLS_EMPLOYMENT_URL,
            event_name="Employment Situation",
            start=start,
            end=end,
        )
        bea_result, cpi_result, employment_result = await asyncio.gather(
            bea_task,
            cpi_task,
            employment_task,
            return_exceptions=True,
        )

        events: list[dict[str, Any]] = []

        if isinstance(bea_result, Exception):  # pragma: no cover - exercised via route/client
            warnings.append(
                f"BEA economic schedule fetch failed in free-compat mode: {bea_result.__class__.__name__}."
            )
        else:
            events.extend(bea_result)
            if bea_result:
                provider_breakdown["gdp"] = "bea-schedule"

        if isinstance(cpi_result, Exception):  # pragma: no cover - exercised via route/client
            warnings.append(
                f"BLS CPI schedule fetch failed in free-compat mode: {cpi_result.__class__.__name__}."
            )
        else:
            events.extend(cpi_result)
            if cpi_result:
                provider_breakdown["cpi"] = "bls-cpi"

        if isinstance(employment_result, Exception):  # pragma: no cover - exercised via route/client
            warnings.append(
                "BLS Employment Situation schedule fetch failed in free-compat mode: "
                f"{employment_result.__class__.__name__}."
            )
        else:
            events.extend(employment_result)
            if employment_result:
                provider_breakdown["employment"] = "bls-employment"

        deduped: dict[tuple[str, str], dict[str, Any]] = {}
        for item in events:
            deduped[(item["date"], item["event"])] = item

        ordered = sorted(deduped.values(), key=lambda item: (item["date"], item["event"]))
        if ordered:
            warnings = [
                warning for warning in warnings if "best-effort" in warning
            ]

        return {
            "data": ordered,
            "provider_breakdown": provider_breakdown,
            "warnings": ensure_warnings(warnings),
        }

    async def _fetch_bls_next_release(
        self,
        url: str,
        *,
        event_name: str,
        start: date,
        end: date,
    ) -> list[dict[str, Any]]:
        text = await self._get_text(url)
        candidates = [
            datetime.strptime(match, "%B %d, %Y").date()
            for match in _DATE_PATTERN.findall(text)
        ]
        if not candidates:
            return []

        release_date = max(candidates)
        if release_date < start or release_date > end:
            return []

        return [
            {
                "date": _format_event_datetime(release_date),
                "country": "US",
                "event": event_name,
                "currency": "USD",
                "impact": "High",
            }
        ]

    async def _fetch_bea_schedule(self, start: date, end: date) -> list[dict[str, Any]]:
        text = await self._get_text(self._BEA_SCHEDULE_URL)
        pattern = re.compile(
            r'<tr class="scheduled-releases-type-press">.*?'
            r'<div class="release-date">(.*?)</div>\s*'
            r'<small[^>]*>(.*?)</small>.*?'
            r'<td class="release-title[^>]*">(.*?)</td>',
            re.IGNORECASE | re.DOTALL,
        )
        events: list[dict[str, Any]] = []
        for match in pattern.finditer(text):
            release_date_text = _normalize_text(match.group(1))
            release_time_text = _normalize_text(match.group(2))
            title = _normalize_text(match.group(3))
            if not title:
                continue
            year_match = re.search(r"\b(20\d{2})\b", title)
            year = int(year_match.group(1)) if year_match else start.year
            try:
                release_date = _parse_month_day(release_date_text, year)
            except ValueError:
                continue
            if release_date < start or release_date > end:
                continue

            impact = "High" if "GDP" in title or "Personal Income and Outlays" in title else None
            events.append(
                {
                    "date": _format_event_datetime(release_date, release_time_text or "08:30 AM"),
                    "country": "US",
                    "event": title,
                    "currency": "USD",
                    "impact": impact,
                }
            )
        return events

    async def _get_text(self, url: str) -> str:
        client = await self._get_client()
        response = await client.get(url, headers={"User-Agent": self._user_agent})
        response.raise_for_status()
        return response.text

    async def close(self) -> None:
        if self._http_client is not None and self._owns_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        return self._http_client


class FreeCompatMacroClient:
    """Orchestrates free macro providers behind a uniform compat envelope."""

    def __init__(
        self,
        *,
        fred_adapter: FREDAdapter | None = None,
        treasury_adapter: TreasuryAdapter | None = None,
        damodaran_adapter: DamodaranAdapter | None = None,
        yahoo_gateway: YahooCompatGateway | None = None,
        economic_calendar_adapter: OfficialUSEconomicCalendarAdapter | None = None,
    ) -> None:
        self._fred = fred_adapter or FREDAdapter()
        self._treasury = treasury_adapter or TreasuryAdapter()
        self._damodaran = damodaran_adapter or DamodaranAdapter()
        self._yahoo = yahoo_gateway or YahooCompatGateway()
        self._economic_calendar = economic_calendar_adapter or OfficialUSEconomicCalendarAdapter()

    async def get_economic_indicator(self, name: str, limit: int = 50) -> CompatResult:
        data = await self._fred.get_indicator(name, limit=limit)
        warnings = [] if data else [
            f"FRED series '{name}' returned no observations in free-compat mode."
        ]
        return CompatResult(
            data=data,
            provider_breakdown={"series": "fred"},
            warnings=warnings,
        )

    async def get_economic_calendar(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> CompatResult:
        payload = await self._economic_calendar.get_calendar(
            from_date=from_date,
            to_date=to_date,
        )
        return CompatResult(
            data=payload["data"],
            provider_breakdown=payload["provider_breakdown"],
            warnings=payload["warnings"],
        )

    async def get_treasury_rates(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> CompatResult:
        data = await self._treasury.get_rates(from_date=from_date, to_date=to_date)
        warnings = [] if data else ["Treasury XML feed returned no rates in free-compat mode."]
        return CompatResult(
            data=data,
            provider_breakdown={"yield_curve": "treasury"},
            warnings=warnings,
        )

    async def get_market_risk_premium(self) -> CompatResult:
        try:
            payload = await self._damodaran.get_market_risk_premium()
        except Exception as exc:  # noqa: BLE001
            return CompatResult(
                data=[],
                provider_breakdown={"equity_risk_premium": "damodaran-unavailable"},
                warnings=[
                    "Damodaran country risk premium data was unavailable in free-compat mode.",
                    f"Damodaran retrieval failed: {exc.__class__.__name__}.",
                ],
                metadata={
                    "retrieval_method": "unavailable",
                    "stale": True,
                    "fallback_used": True,
                },
            )

        data = payload.get("data", [])
        provider = payload.get("provider") or "damodaran-unavailable"
        warnings = payload.get("warnings") or []
        if not data and not warnings:
            warnings = ["Damodaran country risk premium data was unavailable in free-compat mode."]
        return CompatResult(
            data=data,
            provider_breakdown={"equity_risk_premium": provider},
            warnings=warnings,
            metadata=payload.get("metadata", {}),
        )

    async def get_earnings_calendar(
        self,
        from_date: str,
        to_date: str,
    ) -> CompatResult:
        data = await self._yahoo.get_earnings_calendar(from_date, to_date)
        warnings = [] if data else [
            "Yahoo earnings calendar returned no rows for the requested range in free-compat mode."
        ]
        return CompatResult(
            data=data,
            provider_breakdown={"calendar": "yfinance"},
            warnings=warnings,
        )

    async def close(self) -> None:
        await self._fred.close()
        await self._treasury.close()
        await self._damodaran.close()
        await self._economic_calendar.close()
