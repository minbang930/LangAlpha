"""Tests for macro_mcp_server."""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest

_MOD = "mcp_servers.macro_mcp_server"


class SimpleCompat:
    def __init__(self, data, provider_breakdown, warnings, metadata=None):
        self.data = data
        self.provider_breakdown = provider_breakdown
        self.warnings = warnings
        self.metadata = metadata or {}


def _make_fmp_client() -> AsyncMock:
    client = AsyncMock()
    client.get_economic_indicators = AsyncMock(return_value=[
        {"date": "2024-12-01", "value": 2.5},
        {"date": "2024-09-01", "value": 2.3},
    ])
    client.get_economic_calendar = AsyncMock(return_value=[
        {"event": "GDP", "date": "2025-01-30", "country": "US"},
    ])
    client.get_treasury_rates = AsyncMock(return_value=[
        {"date": "2025-01-30", "month1": 4.3, "year10": 4.5, "year30": 4.7},
    ])
    client.get_market_risk_premium = AsyncMock(return_value=[
        {"country": "United States", "totalEquityRiskPremium": 5.5},
    ])
    client.get_earnings_calendar_by_date = AsyncMock(return_value=[
        {"symbol": "AAPL", "date": "2025-01-30", "epsEstimated": 2.35},
        {"symbol": "MSFT", "date": "2025-01-30", "epsEstimated": 3.10},
    ])
    return client


def _make_free_client() -> AsyncMock:
    client = AsyncMock()
    client.get_economic_indicator = AsyncMock(
        return_value=SimpleCompat(
            data=[{"date": "2024-10-01", "value": 29184.7}],
            provider_breakdown={"series": "fred"},
            warnings=[],
        )
    )
    client.get_economic_calendar = AsyncMock(
        return_value=SimpleCompat(
            data=[],
            provider_breakdown={"calendar": "free-compat"},
            warnings=["Economic calendar is currently best-effort and US-centric in free-compat mode; no complete free source is wired yet."],
        )
    )
    client.get_treasury_rates = AsyncMock(
        return_value=SimpleCompat(
            data=[{"date": "2025-01-30", "month1": 4.3, "year10": 4.51}],
            provider_breakdown={"yield_curve": "treasury"},
            warnings=[],
        )
    )
    client.get_market_risk_premium = AsyncMock(
        return_value=SimpleCompat(
            data=[{"country": "United States", "totalEquityRiskPremium": 4.33}],
            provider_breakdown={"equity_risk_premium": "damodaran-live-xlsx"},
            warnings=[],
            metadata={
                "as_of": "2026-01-05",
                "retrieval_method": "live-xlsx",
                "stale": False,
                "fallback_used": False,
            },
        )
    )
    client.get_earnings_calendar = AsyncMock(
        return_value=SimpleCompat(
            data=[{"symbol": "AAPL", "date": "2025-01-30", "epsEstimated": 2.35}],
            provider_breakdown={"calendar": "yfinance"},
            warnings=[],
        )
    )
    return client


class _fmp_context:
    def __init__(self, *, client=None, side_effect=None):
        self._client = client
        self._side_effect = side_effect
        self._stack = ExitStack()

    def __enter__(self):
        self._stack.enter_context(patch(f"{_MOD}._fmp_available", return_value=True))
        if self._side_effect is not None:
            self._stack.enter_context(patch(f"{_MOD}.get_fmp_client", side_effect=self._side_effect))
        else:
            self._stack.enter_context(patch(f"{_MOD}.get_fmp_client", return_value=self._client))
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._stack.__exit__(exc_type, exc, tb)


class _free_context:
    def __init__(self, client):
        self._client = client
        self._stack = ExitStack()

    def __enter__(self):
        self._stack.enter_context(patch(f"{_MOD}._fmp_available", return_value=False))
        self._stack.enter_context(patch(f"{_MOD}.get_free_compat_macro_client", return_value=self._client))
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._stack.__exit__(exc_type, exc, tb)


@pytest.mark.asyncio
async def test_get_economic_indicator_fmp_path():
    from mcp_servers.macro_mcp_server import get_economic_indicator

    client = _make_fmp_client()
    with _fmp_context(client=client):
        result = await get_economic_indicator("GDP", limit=10)

    assert result["source"] == "fmp"
    client.get_economic_indicators.assert_awaited_once_with("GDP", limit=10)


@pytest.mark.asyncio
async def test_get_economic_indicator_free_compat_path():
    from mcp_servers.macro_mcp_server import get_economic_indicator

    client = _make_free_client()
    with _free_context(client):
        result = await get_economic_indicator("GDP")

    assert result["source"] == "free-compat"
    assert result["provider_breakdown"]["series"] == "fred"
    assert result["count"] == 1


@pytest.mark.asyncio
async def test_get_economic_calendar_free_compat_warning():
    from mcp_servers.macro_mcp_server import get_economic_calendar

    client = _make_free_client()
    with _free_context(client):
        result = await get_economic_calendar()

    assert result["source"] == "free-compat"
    assert result["data"] == []
    assert any("best-effort" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_get_treasury_rates_paths():
    from mcp_servers.macro_mcp_server import get_treasury_rates

    fmp_client = _make_fmp_client()
    with _fmp_context(client=fmp_client):
        fmp_result = await get_treasury_rates()
    assert fmp_result["source"] == "fmp"

    free_client = _make_free_client()
    with _free_context(free_client):
        free_result = await get_treasury_rates(from_date="2025-01-01", to_date="2025-01-31")
    assert free_result["source"] == "free-compat"
    assert free_result["provider_breakdown"]["yield_curve"] == "treasury"


@pytest.mark.asyncio
async def test_get_market_risk_premium_paths():
    from mcp_servers.macro_mcp_server import get_market_risk_premium

    fmp_client = _make_fmp_client()
    with _fmp_context(client=fmp_client):
        fmp_result = await get_market_risk_premium()
    assert fmp_result["source"] == "fmp"

    free_client = _make_free_client()
    with _free_context(free_client):
        free_result = await get_market_risk_premium()
    assert free_result["source"] == "free-compat"
    assert free_result["data"][0]["country"] == "United States"
    assert free_result["provider_breakdown"]["equity_risk_premium"] == "damodaran-live-xlsx"
    assert free_result["as_of"] == "2026-01-05"
    assert free_result["retrieval_method"] == "live-xlsx"
    assert free_result["stale"] is False


@pytest.mark.asyncio
async def test_get_earnings_calendar_paths():
    from mcp_servers.macro_mcp_server import get_earnings_calendar

    fmp_client = _make_fmp_client()
    with _fmp_context(client=fmp_client):
        fmp_result = await get_earnings_calendar(from_date="2025-01-27", to_date="2025-01-31")
    assert fmp_result["source"] == "fmp"
    assert fmp_result["count"] == 2

    free_client = _make_free_client()
    with _free_context(free_client):
        free_result = await get_earnings_calendar(from_date="2025-01-27", to_date="2025-01-31")
    assert free_result["source"] == "free-compat"
    assert free_result["provider_breakdown"]["calendar"] == "yfinance"


@pytest.mark.asyncio
async def test_fmp_init_error_still_surfaces_when_enabled():
    from mcp_servers.macro_mcp_server import get_economic_indicator

    with _fmp_context(side_effect=RuntimeError("no key")):
        result = await get_economic_indicator("GDP")

    assert "error" in result
