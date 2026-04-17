"""Local key-metric and ratio calculations for free-compat."""

from __future__ import annotations

from typing import Any


def _as_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_div(numerator: Any, denominator: Any) -> float | None:
    num = _as_float(numerator)
    den = _as_float(denominator)
    if num is None or den in (None, 0):
        return None
    return round(num / den, 6)


def compute_financial_ratios(
    income_statements: list[dict[str, Any]],
    balance_sheets: list[dict[str, Any]],
    cash_flows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compute historical ratio rows from aligned statement lists."""

    by_date = {row.get("date"): row for row in balance_sheets}
    cash_by_date = {row.get("date"): row for row in (cash_flows or [])}
    output: list[dict[str, Any]] = []

    for income in income_statements:
        date = income.get("date")
        balance = by_date.get(date, {})
        cash = cash_by_date.get(date, {})
        row = {
            "date": date,
            "grossProfitMargin": _safe_div(
                income.get("grossProfit"), income.get("revenue")
            ),
            "operatingProfitMargin": _safe_div(
                income.get("operatingIncome"), income.get("revenue")
            ),
            "netProfitMargin": _safe_div(
                income.get("netIncome"), income.get("revenue")
            ),
            "returnOnEquity": _safe_div(
                income.get("netIncome"), balance.get("totalStockholdersEquity")
            ),
            "returnOnAssets": _safe_div(
                income.get("netIncome"), balance.get("totalAssets")
            ),
            "debtToEquity": _safe_div(
                balance.get("totalDebt"), balance.get("totalStockholdersEquity")
            ),
            "debtEquityRatioTTM": _safe_div(
                balance.get("totalDebt"), balance.get("totalStockholdersEquity")
            ),
            "currentRatio": _safe_div(
                balance.get("totalCurrentAssets"), balance.get("totalCurrentLiabilities")
            ),
            "currentRatioTTM": _safe_div(
                balance.get("totalCurrentAssets"), balance.get("totalCurrentLiabilities")
            ),
            "quickRatio": _safe_div(
                (
                    _as_float(balance.get("cashAndCashEquivalents"))
                    or 0.0
                )
                + (_as_float(balance.get("netReceivables")) or 0.0),
                balance.get("totalCurrentLiabilities"),
            ),
            "quickRatioTTM": _safe_div(
                (
                    _as_float(balance.get("cashAndCashEquivalents"))
                    or 0.0
                )
                + (_as_float(balance.get("netReceivables")) or 0.0),
                balance.get("totalCurrentLiabilities"),
            ),
            "interestCoverageTTM": _safe_div(
                income.get("operatingIncome"), income.get("interestExpense")
            ),
            "operatingCashFlowRatioTTM": _safe_div(
                cash.get("operatingCashFlow"), balance.get("totalCurrentLiabilities")
            ),
            "netProfitMarginTTM": _safe_div(
                income.get("netIncome"), income.get("revenue")
            ),
            "operatingProfitMarginTTM": _safe_div(
                income.get("operatingIncome"), income.get("revenue")
            ),
            "returnOnEquityTTM": _safe_div(
                income.get("netIncome"), balance.get("totalStockholdersEquity")
            ),
            "returnOnAssetsTTM": _safe_div(
                income.get("netIncome"), balance.get("totalAssets")
            ),
        }
        output.append(row)

    output.sort(key=lambda row: row.get("date", ""), reverse=True)
    return output


def compute_key_metrics(
    income_statements: list[dict[str, Any]],
    balance_sheets: list[dict[str, Any]],
    enterprise_values: list[dict[str, Any]],
    current_quote: dict[str, Any] | None = None,
    shares_outstanding: float | None = None,
) -> list[dict[str, Any]]:
    """Compute historical key metrics with TTM-style aliases."""

    quote = current_quote or {}
    balance_by_date = {row.get("date"): row for row in balance_sheets}
    ev_by_date = {row.get("date"): row for row in enterprise_values}
    current_price = _as_float(quote.get("price") or quote.get("currentPrice"))
    output: list[dict[str, Any]] = []

    for income in income_statements:
        date = income.get("date")
        balance = balance_by_date.get(date, {})
        ev_row = ev_by_date.get(date, {})

        diluted_eps = _as_float(income.get("epsdiluted"))
        revenue = _as_float(income.get("revenue"))
        net_income = _as_float(income.get("netIncome"))
        total_equity = _as_float(balance.get("totalStockholdersEquity"))
        share_count = (
            _as_float(income.get("weightedAverageShsOutDil"))
            or _as_float(income.get("weightedAverageShsOut"))
            or shares_outstanding
        )
        book_value_per_share = (
            total_equity / share_count
            if total_equity is not None and share_count not in (None, 0)
            else None
        )
        revenue_per_share = (
            revenue / share_count
            if revenue is not None and share_count not in (None, 0)
            else None
        )
        enterprise_value = _as_float(ev_row.get("enterpriseValue"))
        ebitda = (
            _as_float(income.get("ebitda"))
            or (
                (_as_float(income.get("operatingIncome")) or 0.0)
                + (_as_float(income.get("depreciationAndAmortization")) or 0.0)
            )
        )

        pe_ratio = (
            round(current_price / diluted_eps, 6)
            if current_price is not None and diluted_eps not in (None, 0)
            else None
        )
        price_to_book = (
            round(current_price / book_value_per_share, 6)
            if current_price is not None and book_value_per_share not in (None, 0)
            else None
        )
        price_to_sales = (
            round(current_price / revenue_per_share, 6)
            if current_price is not None and revenue_per_share not in (None, 0)
            else None
        )
        ev_to_ebitda = (
            round(enterprise_value / ebitda, 6)
            if enterprise_value is not None and ebitda not in (None, 0)
            else None
        )

        output.append(
            {
                "date": date,
                "marketCap": ev_row.get("marketCapitalization"),
                "enterpriseValue": enterprise_value,
                "peRatio": pe_ratio,
                "peRatioTTM": pe_ratio,
                "forwardPERatio": None,
                "priceToBookRatio": price_to_book,
                "pbRatioTTM": price_to_book,
                "priceToSalesRatio": price_to_sales,
                "enterpriseValueOverEBITDA": ev_to_ebitda,
                "evToOperatingCashFlowTTM": ev_to_ebitda,
                "beta": _as_float(quote.get("beta")),
                "dividendYield": _as_float(quote.get("dividendYield")),
                "payoutRatio": _as_float(quote.get("payoutRatio")),
                "returnOnEquity": _safe_div(net_income, total_equity),
                "roeTTM": _safe_div(net_income, total_equity),
                "returnOnAssets": _safe_div(net_income, balance.get("totalAssets")),
                "roaTTM": _safe_div(net_income, balance.get("totalAssets")),
                "debtToEquity": _safe_div(
                    balance.get("totalDebt"), balance.get("totalStockholdersEquity")
                ),
                "currentRatio": _safe_div(
                    balance.get("totalCurrentAssets"),
                    balance.get("totalCurrentLiabilities"),
                ),
                "quickRatio": _safe_div(
                    (
                        _as_float(balance.get("cashAndCashEquivalents"))
                        or 0.0
                    )
                    + (_as_float(balance.get("netReceivables")) or 0.0),
                    balance.get("totalCurrentLiabilities"),
                ),
                "revenuePerShare": revenue_per_share,
                "bookValuePerShare": book_value_per_share,
                "earningsYield": _safe_div(1.0, pe_ratio),
            }
        )

    output.sort(key=lambda row: row.get("date", ""), reverse=True)
    return output
