from __future__ import annotations

import json
from pathlib import Path

from src.data_client.free_compat.growth import compute_growth_metrics
from src.data_client.free_compat.metrics import (
    compute_financial_ratios,
    compute_key_metrics,
)
from src.data_client.free_compat.technicals import compute_indicator
from src.data_client.free_compat.valuation import compute_enterprise_values


_FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "free_compat"


def _load_bundle(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def test_growth_metrics_uses_adjacent_periods():
    bundle = _load_bundle("aapl_yahoo_bundle.json")

    growth = compute_growth_metrics(bundle["income_statement"])

    assert len(growth) == 1
    assert growth[0]["date"] == "2024-09-28"
    assert growth[0]["revenueGrowth"] > 0
    assert growth[0]["growthRevenue"] == growth[0]["revenueGrowth"]


def test_key_metrics_and_ratios_shape():
    bundle = _load_bundle("aapl_yahoo_bundle.json")
    price_by_date = {"2024-09-28": 210.0, "2023-09-30": 175.0}
    enterprise_values = compute_enterprise_values(
        bundle["balance_sheet"],
        price_by_date=price_by_date,
        shares_outstanding=15200000000,
    )

    metrics = compute_key_metrics(
        bundle["income_statement"],
        bundle["balance_sheet"],
        enterprise_values,
        current_quote=bundle["quote"],
        shares_outstanding=15200000000,
    )
    ratios = compute_financial_ratios(
        bundle["income_statement"],
        bundle["balance_sheet"],
        bundle["cash_flow"],
    )

    assert metrics[0]["date"] == "2024-09-28"
    assert metrics[0]["enterpriseValue"] is not None
    assert "peRatioTTM" in metrics[0]
    assert ratios[0]["grossProfitMargin"] > 0
    assert "currentRatioTTM" in ratios[0]


def test_compute_indicator_supports_rsi_and_macd():
    rows = [
        {"date": f"2025-01-{day:02d}", "open": 100 + day, "high": 101 + day, "low": 99 + day, "close": 100 + day, "volume": 1000 + day}
        for day in range(1, 40)
    ]

    rsi_rows = compute_indicator(rows, indicator="rsi", period=14)
    macd_rows = compute_indicator(rows, indicator="macd", period=12)

    assert len(rsi_rows) >= 20
    assert rsi_rows[0]["rsi"] is not None
    assert macd_rows[0]["macd"] is not None
    assert "signal" in macd_rows[0]
