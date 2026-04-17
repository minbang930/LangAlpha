"""Local growth calculations for free-compat fundamentals."""

from __future__ import annotations

from typing import Any


def _safe_growth(current: Any, previous: Any) -> float | None:
    try:
        current_value = float(current)
        previous_value = float(previous)
    except (TypeError, ValueError):
        return None
    if previous_value == 0:
        return None
    return round((current_value - previous_value) / abs(previous_value), 6)


def compute_growth_metrics(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compute FMP-like financial growth rows from statement records."""

    if not records:
        return []

    ordered = sorted(records, key=lambda row: row.get("date", ""))
    output: list[dict[str, Any]] = []

    field_map = {
        "revenue": ("revenueGrowth", "growthRevenue"),
        "grossProfit": ("grossProfitGrowth", "growthGrossProfit"),
        "operatingIncome": ("operatingIncomeGrowth", "growthOperatingIncome"),
        "netIncome": ("netIncomeGrowth", "growthNetIncome"),
        "epsdiluted": ("epsGrowth", "growthEPS"),
        "operatingCashFlow": ("operatingCashFlowGrowth", "growthOperatingCashFlow"),
        "freeCashFlow": ("freeCashFlowGrowth", "growthFreeCashFlow"),
        "totalAssets": ("assetsGrowth", "growthTotalAssets"),
        "totalLiabilities": ("liabilitiesGrowth", "growthTotalLiabilities"),
        "totalStockholdersEquity": ("equityGrowth", "growthEquity"),
    }

    for index in range(1, len(ordered)):
        current = ordered[index]
        previous = ordered[index - 1]
        row: dict[str, Any] = {"date": current.get("date")}
        for field, aliases in field_map.items():
            growth = _safe_growth(current.get(field), previous.get(field))
            for alias in aliases:
                row[alias] = growth
        output.append(row)

    output.sort(key=lambda row: row.get("date", ""), reverse=True)
    return output
