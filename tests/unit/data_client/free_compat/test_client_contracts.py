from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.data_client.free_compat.client import FreeCompatClient
from src.data_client.free_compat.macro_client import FreeCompatMacroClient
from src.data_client.free_compat.sec_adapter import normalize_companyfacts_statements


_FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "free_compat"


def _load_json(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


class _DummyYahooGateway:
    def __init__(self, bundle: dict[str, object]) -> None:
        self._bundle = bundle

    async def get_balance_sheets(self, symbol: str, period: str = "annual", limit: int = 10):
        return list(self._bundle.get("balance_sheet", []))[:limit]

    async def get_dividends(self, symbol: str):
        return list(self._bundle.get("dividends", []))

    async def get_splits(self, symbol: str):
        return list(self._bundle.get("splits", []))

    async def get_shares_float(self, symbol: str):
        return list(self._bundle.get("shares_float", []))

    async def get_company_officers(self, symbol: str):
        return list(self._bundle.get("company_officers", []))

    async def get_insider_transactions(self, symbol: str, limit: int = 50):
        return list(self._bundle.get("insider_transactions", []))[:limit]


class _DummyFinancialSource:
    def __init__(self, bundle: dict[str, object], sec_statements: dict[str, list[dict]]) -> None:
        self._bundle = bundle
        self._sec = SimpleNamespace(get_statements=AsyncMock(return_value=sec_statements))
        self.yahoo = _DummyYahooGateway(bundle)

    async def get_realtime_quote(self, symbol: str):
        return [dict(self._bundle["quote"])]

    async def get_income_statements(self, symbol: str, period: str = "annual", limit: int = 10):
        return list(self._bundle.get("income_statement", []))[:limit]

    async def get_cash_flows(self, symbol: str, period: str = "annual", limit: int = 10):
        return list(self._bundle.get("cash_flow", []))[:limit]

    async def close(self) -> None:
        return None


class _DummyMarketSource:
    def __init__(self, prices_by_date: dict[str, float]) -> None:
        self._prices_by_date = prices_by_date

    async def get_daily(self, symbol: str, from_date: str | None = None, to_date: str | None = None, **kwargs):
        return [
            {
                "date": date_key,
                "open": price,
                "high": price + 1,
                "low": price - 1,
                "close": price,
                "volume": 1000,
            }
            for date_key, price in self._prices_by_date.items()
        ]

    async def get_intraday(self, symbol: str, interval: str, from_date: str | None = None, to_date: str | None = None, **kwargs):
        return await self.get_daily(symbol, from_date=from_date, to_date=to_date)

    async def close(self) -> None:
        return None


def _dummy_macro():
    return SimpleNamespace(close=AsyncMock())


@pytest.mark.asyncio
async def test_free_compat_client_prefers_sec_for_aapl_statements():
    yahoo_bundle = _load_json("aapl_yahoo_bundle.json")
    sec_payload = _load_json("sec_companyfacts_aapl.json")
    sec_statements = normalize_companyfacts_statements(sec_payload, period="annual", limit=10)
    client = FreeCompatClient(
        financial_source=_DummyFinancialSource(yahoo_bundle, sec_statements),
        market_source=_DummyMarketSource({"2024-09-28": 210.0, "2023-09-30": 175.0}),
        macro_client=_dummy_macro(),
    )

    compat = await client.get_financial_statements("AAPL", statement_type="all", period="annual", limit=2)

    assert compat.provider_breakdown["statements"] == "sec"
    assert compat.warnings == []
    assert compat.data["income_statement"][0]["revenue"] == 391035000000
    assert compat.data["cash_flow"][0]["freeCashFlow"] == 108807000000


@pytest.mark.asyncio
async def test_free_compat_client_emits_partial_warnings_for_msft_bundle():
    yahoo_bundle = _load_json("msft_yahoo_bundle.json")
    client = FreeCompatClient(
        financial_source=_DummyFinancialSource(
            yahoo_bundle,
            {"income_statement": [], "balance_sheet": [], "cash_flow": []},
        ),
        market_source=_DummyMarketSource({"2024-06-30": 430.0}),
        macro_client=_dummy_macro(),
    )

    valuation = await client.get_historical_valuation("MSFT", period="annual", limit=2)
    executives = await client.get_key_executives("MSFT")
    shares_float = await client.get_shares_float("MSFT")

    assert valuation.provider_breakdown["statements"] == "yfinance"
    assert any("SEC income statement normalization was unavailable" in warning for warning in valuation.warnings)
    assert any("DCF outputs are not modeled" in warning for warning in valuation.warnings)
    assert valuation.data["enterprise_value"][0]["enterpriseValue"] is not None
    assert any("Executive compensation is partial" in warning for warning in executives.warnings)
    assert any("Float shares are partial" in warning for warning in shares_float.warnings)


@pytest.mark.asyncio
async def test_free_compat_client_technical_indicator_contract():
    yahoo_bundle = _load_json("aapl_yahoo_bundle.json")
    client = FreeCompatClient(
        financial_source=_DummyFinancialSource(yahoo_bundle, {"income_statement": [], "balance_sheet": [], "cash_flow": []}),
        market_source=_DummyMarketSource(
            {
                f"2025-01-{day:02d}": 150.0 + day
                for day in range(1, 35)
            }
        ),
        macro_client=_dummy_macro(),
    )

    compat = await client.get_technical_indicator("AAPL", indicator="ema", period=10, timeframe="1day")

    assert compat.provider_breakdown == {"ohlcv": "yfinance", "indicator": "local-compute"}
    assert compat.data[0]["ema"] is not None
    assert {"date", "open", "high", "low", "close", "volume", "ema"} <= set(compat.data[0].keys())


@pytest.mark.asyncio
async def test_free_compat_macro_client_market_risk_premium_degrades_with_warning():
    class _BrokenDamodaran:
        async def get_market_risk_premium(self):
            raise RuntimeError("blocked")

        async def close(self):
            return None

    client = FreeCompatMacroClient(damodaran_adapter=_BrokenDamodaran())

    compat = await client.get_market_risk_premium()

    assert compat.data == []
    assert compat.provider_breakdown == {"equity_risk_premium": "damodaran"}
    assert any("unavailable" in warning for warning in compat.warnings)
    assert any("RuntimeError" in warning for warning in compat.warnings)
