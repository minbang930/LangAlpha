"""Valuation helpers for free-compat."""

from __future__ import annotations

from typing import Any


def _as_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def compute_enterprise_values(
    balance_sheets: list[dict[str, Any]],
    price_by_date: dict[str, float] | None = None,
    shares_outstanding: float | None = None,
) -> list[dict[str, Any]]:
    """Compute market-based enterprise values from balance-sheet snapshots."""

    price_by_date = price_by_date or {}
    output: list[dict[str, Any]] = []

    for sheet in balance_sheets:
        date = sheet.get("date")
        share_count = (
            _as_float(sheet.get("weightedAverageShsOutDil"))
            or _as_float(sheet.get("weightedAverageShsOut"))
            or shares_outstanding
        )
        stock_price = price_by_date.get(date or "")
        market_cap = share_count * stock_price if share_count and stock_price else None

        total_debt = (
            _as_float(sheet.get("totalDebt"))
            or _as_float(sheet.get("longTermDebt"))
            or 0.0
        )
        cash = (
            _as_float(sheet.get("cashAndCashEquivalents"))
            or _as_float(sheet.get("cashAndShortTermInvestments"))
            or 0.0
        )
        enterprise_value = (
            market_cap + total_debt - cash if market_cap is not None else None
        )

        output.append(
            {
                "date": date,
                "stockPrice": stock_price,
                "numberOfShares": share_count,
                "marketCapitalization": market_cap,
                "minusCashAndCashEquivalents": cash,
                "addTotalDebt": total_debt,
                "enterpriseValue": enterprise_value,
            }
        )

    output.sort(key=lambda row: row.get("date", ""), reverse=True)
    return output
