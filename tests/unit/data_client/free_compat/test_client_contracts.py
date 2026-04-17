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


class _RiskPremiumAdapter:
    def __init__(self, payload=None, error: Exception | None = None) -> None:
        self._payload = payload
        self._error = error

    async def get_market_risk_premium(self):
        if self._error is not None:
            raise self._error
        return self._payload

    async def close(self):
        return None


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
async def test_free_compat_macro_client_market_risk_premium_live_payload():
    client = FreeCompatMacroClient(
        damodaran_adapter=_RiskPremiumAdapter(
            {
                "data": [{"country": "United States", "totalEquityRiskPremium": 4.46}],
                "provider": "damodaran-live-xlsx",
                "warnings": [],
                "metadata": {
                    "as_of": "2026-01-05",
                    "retrieval_method": "live-xlsx",
                    "stale": False,
                    "fallback_used": False,
                },
            }
        )
    )

    compat = await client.get_market_risk_premium()

    assert compat.data[0]["country"] == "United States"
    assert compat.provider_breakdown == {"equity_risk_premium": "damodaran-live-xlsx"}
    assert compat.metadata["as_of"] == "2026-01-05"
    assert compat.metadata["stale"] is False


@pytest.mark.asyncio
async def test_free_compat_macro_client_market_risk_premium_snapshot_payload():
    client = FreeCompatMacroClient(
        damodaran_adapter=_RiskPremiumAdapter(
            {
                "data": [{"country": "Brazil", "totalEquityRiskPremium": 7.26}],
                "provider": "damodaran-snapshot",
                "warnings": [
                    "Damodaran live fetch failed, serving repository snapshot.",
                ],
                "metadata": {
                    "as_of": "2026-01-05",
                    "retrieval_method": "repo-snapshot",
                    "stale": True,
                    "fallback_used": True,
                },
            }
        )
    )

    compat = await client.get_market_risk_premium()

    assert compat.data[0]["country"] == "Brazil"
    assert compat.provider_breakdown == {"equity_risk_premium": "damodaran-snapshot"}
    assert compat.metadata["retrieval_method"] == "repo-snapshot"
    assert compat.metadata["stale"] is True
    assert any("repository snapshot" in warning for warning in compat.warnings)


@pytest.mark.asyncio
async def test_free_compat_macro_client_market_risk_premium_last_known_good_payload():
    client = FreeCompatMacroClient(
        damodaran_adapter=_RiskPremiumAdapter(
            {
                "data": [{"country": "India", "totalEquityRiskPremium": 6.94}],
                "provider": "last-known-good-cache",
                "warnings": [
                    "Damodaran live fetch failed, serving last-known-good cache.",
                ],
                "metadata": {
                    "as_of": "2026-01-05",
                    "retrieval_method": "last-known-good-cache",
                    "stale": True,
                    "fallback_used": True,
                },
            }
        )
    )

    compat = await client.get_market_risk_premium()

    assert compat.provider_breakdown == {"equity_risk_premium": "last-known-good-cache"}
    assert compat.metadata["retrieval_method"] == "last-known-good-cache"
    assert compat.metadata["fallback_used"] is True


@pytest.mark.asyncio
async def test_free_compat_macro_client_market_risk_premium_manual_snapshot_payload():
    client = FreeCompatMacroClient(
        damodaran_adapter=_RiskPremiumAdapter(
            {
                "data": [{"country": "Australia", "totalEquityRiskPremium": 4.23}],
                "provider": "manual-snapshot",
                "warnings": [
                    "Damodaran live fetch failed, serving manual snapshot override.",
                ],
                "metadata": {
                    "as_of": "2026-01-05",
                    "retrieval_method": "manual-snapshot",
                    "stale": True,
                    "fallback_used": True,
                },
            }
        )
    )

    compat = await client.get_market_risk_premium()

    assert compat.provider_breakdown == {"equity_risk_premium": "manual-snapshot"}
    assert compat.metadata["retrieval_method"] == "manual-snapshot"
    assert any("manual snapshot override" in warning for warning in compat.warnings)


@pytest.mark.asyncio
async def test_free_compat_macro_client_market_risk_premium_all_fail_contract():
    client = FreeCompatMacroClient(damodaran_adapter=_RiskPremiumAdapter(error=RuntimeError("blocked")))

    compat = await client.get_market_risk_premium()

    assert compat.data == []
    assert compat.provider_breakdown == {"equity_risk_premium": "damodaran-unavailable"}
    assert compat.metadata["stale"] is True
    assert compat.metadata["fallback_used"] is True
    assert any("unavailable" in warning for warning in compat.warnings)
    assert any("RuntimeError" in warning for warning in compat.warnings)
