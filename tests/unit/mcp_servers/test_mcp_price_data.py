"""Tests for price_data_mcp_server: get_stock_data, get_asset_data, get_short_data."""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

_MOD = "mcp_servers.price_data_mcp_server"

_OHLCV_ROWS = [
    {"date": "2025-01-02", "open": 100, "high": 105, "low": 99, "close": 103, "volume": 1000},
    {"date": "2025-01-03", "open": 103, "high": 108, "low": 102, "close": 107, "volume": 1200},
]

_SHORT_INTEREST = {
    "results": [
        {"ticker": "AAPL", "settlement_date": "2025-03-14", "short_interest": 133_000_000},
    ],
    "status": "OK",
}


def _make_fmp_client(**overrides) -> MagicMock:
    client = AsyncMock()
    client.get_stock_price = AsyncMock(return_value=overrides.get("stock_price", _OHLCV_ROWS))
    client.get_intraday_chart = AsyncMock(return_value=overrides.get("intraday", _OHLCV_ROWS))
    client.get_commodity_price = AsyncMock(return_value=overrides.get("commodity", _OHLCV_ROWS))
    client.get_crypto_price = AsyncMock(return_value=overrides.get("crypto", _OHLCV_ROWS))
    client.get_forex_price = AsyncMock(return_value=overrides.get("forex", _OHLCV_ROWS))
    client.get_commodity_intraday_chart = AsyncMock(return_value=overrides.get("commodity_intra", _OHLCV_ROWS))
    client.get_crypto_intraday_chart = AsyncMock(return_value=overrides.get("crypto_intra", _OHLCV_ROWS))
    client.get_forex_intraday_chart = AsyncMock(return_value=overrides.get("forex_intra", _OHLCV_ROWS))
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
    def __init__(self):
        self._stack = ExitStack()

    def __enter__(self):
        self._stack.enter_context(patch(f"{_MOD}._fmp_available", return_value=False))
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._stack.__exit__(exc_type, exc, tb)


class TestGetStockData:
    @pytest.mark.asyncio
    async def test_daily_fmp_path(self):
        from mcp_servers.price_data_mcp_server import get_stock_data

        client = _make_fmp_client()
        with _fmp_context(client=client):
            result = await get_stock_data("AAPL", interval="1day")

        assert result["source"] == "fmp"
        assert result["count"] == 2
        client.get_stock_price.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_intraday_fmp_path(self):
        from mcp_servers.price_data_mcp_server import get_stock_data

        client = _make_fmp_client()
        with _fmp_context(client=client):
            result = await get_stock_data("AAPL", interval="5min", start_date="2025-01-01", end_date="2025-01-07")

        assert result["source"] == "fmp"
        client.get_intraday_chart.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_stock_free_compat_yfinance_fallback(self):
        from mcp_servers.price_data_mcp_server import get_stock_data

        with _free_context(), patch(f"{_MOD}._yf_market.get_daily", new=AsyncMock(return_value=_OHLCV_ROWS)):
            result = await get_stock_data("AAPL", interval="1day")

        assert result["source"] == "free-compat"
        assert result["provider_breakdown"]["ohlcv"] == "yfinance"
        assert result["count"] == 2

    @pytest.mark.asyncio
    async def test_fmp_init_error_when_enabled(self):
        from mcp_servers.price_data_mcp_server import get_stock_data

        with _fmp_context(side_effect=RuntimeError("no key")):
            result = await get_stock_data("AAPL")

        assert "error" in result
        assert "FMP" in result["error"]


class TestGetAssetData:
    @pytest.mark.asyncio
    async def test_stock_free_compat_fallback(self):
        from mcp_servers.price_data_mcp_server import get_asset_data

        with _free_context(), patch(f"{_MOD}._yf_market.get_daily", new=AsyncMock(return_value=_OHLCV_ROWS)):
            result = await get_asset_data("AAPL", asset_type="stock")

        assert result["source"] == "free-compat"
        assert result["asset_type"] == "stock"

    @pytest.mark.asyncio
    async def test_non_stock_without_fmp_fails_clearly(self):
        from mcp_servers.price_data_mcp_server import get_asset_data

        with _free_context():
            result = await get_asset_data("BTCUSD", asset_type="crypto")

        assert "error" in result
        assert "stock OHLCV" in result["error"]
        assert "warnings" in result

    @pytest.mark.asyncio
    async def test_commodity_fmp_path(self):
        from mcp_servers.price_data_mcp_server import get_asset_data

        client = _make_fmp_client()
        with _fmp_context(client=client):
            result = await get_asset_data("GCUSD", asset_type="commodity")

        assert result["source"] == "fmp"
        client.get_commodity_price.assert_awaited_once()


class TestGetShortData:
    @pytest.mark.asyncio
    async def test_short_data_no_ginlix_client(self):
        import mcp_servers.price_data_mcp_server as mod

        with patch.object(mod._ginlix, "ensure", return_value=False), patch.object(mod._ginlix, "request", new_callable=AsyncMock):
            result = await mod.get_short_data("AAPL")

        assert "error" in result
        assert "ginlix-data" in result["error"]

    @pytest.mark.asyncio
    async def test_short_data_both_types(self):
        import mcp_servers.price_data_mcp_server as mod

        response = MagicMock()
        response.json.return_value = _SHORT_INTEREST
        response.raise_for_status = MagicMock()

        with patch.object(mod._ginlix, "ensure", return_value=True), patch.object(
            mod._ginlix, "request", new_callable=AsyncMock, return_value=response
        ):
            result = await mod.get_short_data("AAPL", data_type="short_interest")

        assert result["source"] == "ginlix-data"
        assert result["short_interest"][0]["short_interest"] == 133_000_000

    @pytest.mark.asyncio
    async def test_short_data_http_error_is_captured(self):
        import mcp_servers.price_data_mcp_server as mod

        with patch.object(mod._ginlix, "ensure", return_value=True), patch.object(
            mod._ginlix,
            "request",
            new_callable=AsyncMock,
            side_effect=httpx.HTTPStatusError("500", request=MagicMock(), response=MagicMock()),
        ):
            result = await mod.get_short_data("AAPL")

        assert "short_interest_error" in result or "short_volume_error" in result
