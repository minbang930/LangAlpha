"""Tests for fundamentals_mcp_server."""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest

_MOD = "mcp_servers.fundamentals_mcp_server"


def _make_fmp_client() -> AsyncMock:
    client = AsyncMock()
    client.get_income_statement = AsyncMock(return_value=[{"date": "2024-12-31", "revenue": 100}])
    client.get_balance_sheet = AsyncMock(return_value=[{"date": "2024-12-31", "totalAssets": 500}])
    client.get_cash_flow = AsyncMock(return_value=[{"date": "2024-12-31", "operatingCashFlow": 50}])
    client.get_key_metrics = AsyncMock(return_value=[{"date": "2024-12-31", "peRatio": 25}])
    client.get_financial_ratios = AsyncMock(return_value=[{"date": "2024-12-31", "roe": 0.3}])
    client.get_financial_growth = AsyncMock(return_value=[{"date": "2024-12-31", "revenueGrowth": 0.1}])
    client.get_income_statement_growth = AsyncMock(return_value=[{"date": "2024-12-31", "growthRevenue": 0.1}])
    client.get_dcf = AsyncMock(return_value=[{"dcf": 180}])
    client.get_historical_dcf = AsyncMock(return_value=[{"date": "2024-12-31", "dcf": 175}])
    client.get_enterprise_value = AsyncMock(return_value=[{"date": "2024-12-31", "enterpriseValue": 3_000_000}])
    client.get_insider_trades = AsyncMock(return_value=[{"transactionDate": "2025-01-01", "transactionType": "S-Sale"}])
    client.get_insider_trade_stats = AsyncMock(return_value=[{"totalBought": 10, "totalSold": 5}])
    client.get_dividends = AsyncMock(return_value=[{"date": "2024-12-15", "dividend": 0.25}])
    client.get_splits = AsyncMock(return_value=[{"date": "2020-08-31", "numerator": 4, "denominator": 1}])
    client.get_shares_float = AsyncMock(return_value=[{"floatShares": 15_000_000_000}])
    client.get_key_executives = AsyncMock(return_value=[{"name": "Tim Cook", "title": "CEO"}])
    client.get_technical_indicator = AsyncMock(return_value=[{"date": "2025-01-01", "rsi": 55}])
    return client


def _make_free_client() -> AsyncMock:
    client = AsyncMock()
    client.get_financial_statements = AsyncMock(
        return_value=SimpleCompat(
            data={
                "income_statement": [{"date": "2024-09-28", "revenue": 391035000000}],
                "balance_sheet": [{"date": "2024-09-28", "totalAssets": 364980000000}],
                "cash_flow": [{"date": "2024-09-28", "freeCashFlow": 108807000000}],
            },
            provider_breakdown={"statements": "sec", "fallback": "yfinance"},
            warnings=["Revenue-by-segment remains best-effort in free-compat mode."],
        )
    )
    client.get_financial_ratios = AsyncMock(
        return_value=SimpleCompat(
            data={
                "key_metrics": [{"date": "2024-09-28", "peRatioTTM": 34.5}],
                "ratios": [{"date": "2024-09-28", "currentRatioTTM": 0.87}],
            },
            provider_breakdown={"statements": "sec", "key_metrics": "local-compute", "ratios": "local-compute"},
            warnings=[],
        )
    )
    client.get_growth_metrics = AsyncMock(
        return_value=SimpleCompat(
            data={
                "financial_growth": [{"date": "2024-09-28", "revenueGrowth": 0.1}],
                "income_statement_growth": [{"date": "2024-09-28", "growthRevenue": 0.1}],
            },
            provider_breakdown={"statements": "sec", "growth": "local-compute"},
            warnings=[],
        )
    )
    client.get_historical_valuation = AsyncMock(
        return_value=SimpleCompat(
            data={
                "current_dcf": [],
                "historical_dcf": [],
                "enterprise_value": [{"date": "2024-09-28", "enterpriseValue": 3200000000000}],
            },
            provider_breakdown={"statements": "mixed", "enterprise_value": "local-compute", "market_data": "yfinance"},
            warnings=["DCF outputs are not modeled in free-compat mode yet; returning empty arrays for current_dcf and historical_dcf."],
        )
    )
    client.get_insider_trades = AsyncMock(
        return_value=SimpleCompat(
            data={"trades": [{"transactionDate": "2025-01-10"}], "stats": [{"transactionCount": 1}]},
            provider_breakdown={"transactions": "yfinance", "stats": "local-compute"},
            warnings=[],
        )
    )
    client.get_dividends_and_splits = AsyncMock(
        return_value=SimpleCompat(
            data={"dividends": [{"date": "2024-11-08", "dividend": 0.25}], "splits": []},
            provider_breakdown={"dividends": "yfinance", "splits": "yfinance"},
            warnings=["Split history was unavailable from Yahoo in free-compat mode."],
        )
    )
    client.get_shares_float = AsyncMock(
        return_value=SimpleCompat(
            data=[{"symbol": "MSFT", "floatShares": None}],
            provider_breakdown={"float": "yfinance"},
            warnings=["Float shares are partial in free-compat mode; Yahoo did not provide a reliable floatShares value."],
        )
    )
    client.get_key_executives = AsyncMock(
        return_value=SimpleCompat(
            data=[{"name": "Satya Nadella", "title": "CEO", "pay": None}],
            provider_breakdown={"executives": "yfinance"},
            warnings=["Executive compensation is partial in free-compat mode; Yahoo does not reliably expose pay for every officer."],
        )
    )
    client.get_technical_indicator = AsyncMock(
        return_value=SimpleCompat(
            data=[{"date": "2025-01-01", "rsi": 55, "close": 200}],
            provider_breakdown={"ohlcv": "yfinance", "indicator": "local-compute"},
            warnings=[],
        )
    )
    return client


class SimpleCompat:
    def __init__(self, data, provider_breakdown, warnings):
        self.data = data
        self.provider_breakdown = provider_breakdown
        self.warnings = warnings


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
        self._stack.enter_context(patch(f"{_MOD}.get_free_compat_client", return_value=self._client))
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._stack.__exit__(exc_type, exc, tb)


@pytest.mark.asyncio
async def test_get_financial_statements_fmp_path():
    from mcp_servers.fundamentals_mcp_server import get_financial_statements

    client = _make_fmp_client()
    with _fmp_context(client=client):
        result = await get_financial_statements("AAPL", statement_type="all")

    assert result["source"] == "fmp"
    assert result["count"]["income_statement"] == 1
    client.get_income_statement.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_financial_statements_free_compat_path():
    from mcp_servers.fundamentals_mcp_server import get_financial_statements

    client = _make_free_client()
    with _free_context(client):
        result = await get_financial_statements("AAPL", statement_type="all")

    assert result["source"] == "free-compat"
    assert result["provider_breakdown"]["statements"] == "sec"
    assert result["warnings"] == ["Revenue-by-segment remains best-effort in free-compat mode."]
    assert result["count"]["cash_flow"] == 1


@pytest.mark.asyncio
async def test_get_financial_ratios_fmp_path():
    from mcp_servers.fundamentals_mcp_server import get_financial_ratios

    client = _make_fmp_client()
    with _fmp_context(client=client):
        result = await get_financial_ratios("AAPL", period="quarter", limit=4)

    assert result["source"] == "fmp"
    client.get_key_metrics.assert_awaited_once_with("AAPL", period="quarter", limit=4)


@pytest.mark.asyncio
async def test_get_financial_ratios_free_compat_path():
    from mcp_servers.fundamentals_mcp_server import get_financial_ratios

    client = _make_free_client()
    with _free_context(client):
        result = await get_financial_ratios("AAPL")

    assert result["source"] == "free-compat"
    assert result["count"]["key_metrics"] == 1
    assert result["data"]["ratios"][0]["currentRatioTTM"] == 0.87


@pytest.mark.asyncio
async def test_get_growth_metrics_fmp_path():
    from mcp_servers.fundamentals_mcp_server import get_growth_metrics

    client = _make_fmp_client()
    with _fmp_context(client=client):
        result = await get_growth_metrics("AAPL")

    assert result["source"] == "fmp"
    assert "financial_growth" in result["data"]


@pytest.mark.asyncio
async def test_get_historical_valuation_free_compat_warning():
    from mcp_servers.fundamentals_mcp_server import get_historical_valuation

    client = _make_free_client()
    with _free_context(client):
        result = await get_historical_valuation("AAPL")

    assert result["source"] == "free-compat"
    assert result["count"]["historical_dcf"] == 0
    assert any("DCF outputs are not modeled" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_get_insider_trades_custom_limit_fmp_path():
    from mcp_servers.fundamentals_mcp_server import get_insider_trades

    client = _make_fmp_client()
    with _fmp_context(client=client):
        result = await get_insider_trades("AAPL", limit=10)

    assert result["source"] == "fmp"
    client.get_insider_trades.assert_awaited_once_with("AAPL", limit=10)


@pytest.mark.asyncio
async def test_get_dividends_and_splits_free_compat_partial_warning():
    from mcp_servers.fundamentals_mcp_server import get_dividends_and_splits

    client = _make_free_client()
    with _free_context(client):
        result = await get_dividends_and_splits("AAPL")

    assert result["source"] == "free-compat"
    assert any("Split history was unavailable" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_get_shares_float_free_compat_warning():
    from mcp_servers.fundamentals_mcp_server import get_shares_float

    client = _make_free_client()
    with _free_context(client):
        result = await get_shares_float("MSFT")

    assert result["source"] == "free-compat"
    assert result["count"] == 1
    assert any("Float shares are partial" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_get_key_executives_free_compat_warning():
    from mcp_servers.fundamentals_mcp_server import get_key_executives

    client = _make_free_client()
    with _free_context(client):
        result = await get_key_executives("MSFT")

    assert result["source"] == "free-compat"
    assert result["data"][0]["name"] == "Satya Nadella"
    assert any("Executive compensation is partial" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_get_technical_indicator_paths():
    from mcp_servers.fundamentals_mcp_server import get_technical_indicator

    fmp_client = _make_fmp_client()
    with _fmp_context(client=fmp_client):
        fmp_result = await get_technical_indicator("AAPL", indicator="rsi")
    assert fmp_result["source"] == "fmp"

    free_client = _make_free_client()
    with _free_context(free_client):
        free_result = await get_technical_indicator("AAPL", indicator="rsi")
    assert free_result["source"] == "free-compat"
    assert free_result["provider_breakdown"]["indicator"] == "local-compute"


@pytest.mark.asyncio
async def test_fmp_init_error_still_surfaces_when_enabled():
    from mcp_servers.fundamentals_mcp_server import get_financial_statements

    with _fmp_context(side_effect=RuntimeError("no key")):
        result = await get_financial_statements("AAPL")

    assert "error" in result
