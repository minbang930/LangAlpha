"""Yahoo + SEC financial source used by free-compat."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

import pandas as pd
import yfinance as yf

from src.data_client.yfinance.financial_source import (
    YFinanceFinancialSource,
    _clean_value,
    _dataframe_to_records,
    _remap_keys,
)

from .sec_adapter import SECAdapter


_BALANCE_SHEET_KEY_MAP: dict[str, str] = {
    "cash_and_cash_equivalents": "cashAndCashEquivalents",
    "cash_cash_equivalents_and_short_term_investments": "cashAndShortTermInvestments",
    "accounts_receivable": "netReceivables",
    "inventory": "inventory",
    "current_assets": "totalCurrentAssets",
    "current_liabilities": "totalCurrentLiabilities",
    "total_assets": "totalAssets",
    "total_liabilities_net_minority_interest": "totalLiabilities",
    "stockholders_equity": "totalStockholdersEquity",
    "long_term_debt": "longTermDebt",
    "current_debt": "shortTermDebt",
    "total_debt": "totalDebt",
    "ordinary_shares_number": "weightedAverageShsOut",
}


def _series_to_records(series: pd.Series, value_key: str) -> list[dict[str, Any]]:
    if series is None or series.empty:
        return []
    return [
        {"date": idx.strftime("%Y-%m-%d"), value_key: _clean_value(value)}
        for idx, value in series.items()
    ]


def _coerce_records(df: pd.DataFrame | None) -> list[dict[str, Any]]:
    return _dataframe_to_records(df)


def _get_balance_sheets_sync(
    symbol: str,
    period: str,
    limit: int,
    ticker_factory: Callable[[str], Any],
) -> list[dict[str, Any]]:
    ticker = ticker_factory(symbol)
    frame = ticker.quarterly_balance_sheet if period == "quarter" else ticker.balance_sheet
    records = _coerce_records(frame)
    output: list[dict[str, Any]] = []
    for record in records[:limit]:
        mapped = _remap_keys(record, _BALANCE_SHEET_KEY_MAP)
        if mapped.get("cashAndShortTermInvestments") is None:
            cash = mapped.get("cashAndCashEquivalents") or 0
            short_term = mapped.get("shortTermInvestments") or 0
            mapped["cashAndShortTermInvestments"] = cash + short_term
        if mapped.get("totalDebt") is None:
            long_term = mapped.get("longTermDebt") or 0
            short_term = mapped.get("shortTermDebt") or 0
            mapped["totalDebt"] = long_term + short_term
        output.append(mapped)
    return output


def _get_shares_float_sync(
    symbol: str,
    ticker_factory: Callable[[str], Any],
) -> list[dict[str, Any]]:
    ticker = ticker_factory(symbol)
    info = getattr(ticker, "info", {}) or {}
    fast_info = getattr(ticker, "fast_info", {}) or {}
    outstanding = info.get("sharesOutstanding") or fast_info.get("shares")
    float_shares = info.get("floatShares")
    free_float = (
        round(float(float_shares) / float(outstanding) * 100, 4)
        if float_shares not in (None, 0) and outstanding not in (None, 0)
        else None
    )
    return [
        {
            "symbol": symbol,
            "floatShares": _clean_value(float_shares),
            "outstandingShares": _clean_value(outstanding),
            "freeFloat": free_float,
        }
    ]


def _get_company_officers_sync(
    symbol: str,
    ticker_factory: Callable[[str], Any],
) -> list[dict[str, Any]]:
    ticker = ticker_factory(symbol)
    info = getattr(ticker, "info", {}) or {}
    currency = info.get("financialCurrency") or info.get("currency")
    officers = info.get("companyOfficers") or []
    output: list[dict[str, Any]] = []
    for officer in officers:
        output.append(
            {
                "symbol": symbol,
                "name": officer.get("name"),
                "title": officer.get("title"),
                "age": _clean_value(officer.get("age")),
                "yearBorn": _clean_value(officer.get("yearBorn")),
                "pay": _clean_value(officer.get("totalPay")),
                "currencyPay": currency,
                "exercisedValue": _clean_value(officer.get("exercisedValue")),
                "unexercisedValue": _clean_value(officer.get("unexercisedValue")),
            }
        )
    return output


def _get_insider_transactions_sync(
    symbol: str,
    limit: int,
    ticker_factory: Callable[[str], Any],
) -> list[dict[str, Any]]:
    ticker = ticker_factory(symbol)
    data = getattr(ticker, "insider_transactions", None)
    if data is None or (hasattr(data, "empty") and data.empty):
        return []

    if hasattr(data, "reset_index"):
        data = data.reset_index()
        records = data.to_dict(orient="records")
    elif isinstance(data, list):
        records = data
    else:
        return []

    output: list[dict[str, Any]] = []
    for row in records[:limit]:
        output.append(
            {
                "symbol": symbol,
                "transactionDate": _clean_value(
                    row.get("Start Date") or row.get("start_date") or row.get("Date")
                ),
                "reportingName": row.get("Insider") or row.get("insider") or row.get("name"),
                "transactionType": row.get("Text") or row.get("transaction"),
                "securitiesTransacted": _clean_value(row.get("Shares") or row.get("shares")),
                "price": _clean_value(row.get("Price") or row.get("price")),
                "value": _clean_value(row.get("Value") or row.get("value")),
                "position": row.get("Position") or row.get("position"),
            }
        )
    return output


def _get_earnings_calendar_sync(
    from_date: str,
    to_date: str,
    calendar_factory: Callable[..., Any],
) -> list[dict[str, Any]]:
    calendars = calendar_factory(start=from_date, end=to_date)
    frame = getattr(calendars, "earnings_calendar", None)
    if frame is None or frame.empty:
        return []
    frame = frame.reset_index() if not isinstance(frame.index, pd.RangeIndex) else frame.copy()
    output: list[dict[str, Any]] = []
    for row in frame.to_dict(orient="records"):
        date_value = row.get("Event Start Date") or row.get("event_start_date")
        if hasattr(date_value, "strftime"):
            date_text = date_value.strftime("%Y-%m-%d")
        else:
            date_text = str(date_value)[:10] if date_value is not None else None
        output.append(
            {
                "symbol": row.get("Symbol") or row.get("symbol"),
                "date": date_text,
                "epsEstimated": _clean_value(row.get("EPS Estimate") or row.get("eps_estimate")),
                "eps": _clean_value(row.get("Reported EPS") or row.get("reported_eps")),
                "revenueEstimated": _clean_value(
                    row.get("Revenue Estimate") or row.get("revenue_estimate")
                ),
                "revenue": _clean_value(row.get("Revenue Actual") or row.get("revenue_actual")),
                "time": row.get("Timing") or row.get("timing"),
            }
        )
    return output


class YahooCompatGateway:
    """Additional Yahoo helpers not covered by the FinancialDataSource protocol."""

    def __init__(
        self,
        *,
        ticker_factory: Callable[[str], Any] | None = None,
        calendar_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._ticker_factory = ticker_factory or yf.Ticker
        self._calendar_factory = calendar_factory or yf.Calendars

    async def get_balance_sheets(
        self, symbol: str, period: str = "annual", limit: int = 10
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            _get_balance_sheets_sync, symbol, period, limit, self._ticker_factory
        )

    async def get_dividends(self, symbol: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            lambda: _series_to_records(
                getattr(self._ticker_factory(symbol), "dividends", pd.Series(dtype="float64")),
                "dividend",
            )
        )

    async def get_splits(self, symbol: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            lambda: _series_to_records(
                getattr(self._ticker_factory(symbol), "splits", pd.Series(dtype="float64")),
                "split",
            )
        )

    async def get_shares_float(self, symbol: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            _get_shares_float_sync, symbol, self._ticker_factory
        )

    async def get_company_officers(self, symbol: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            _get_company_officers_sync, symbol, self._ticker_factory
        )

    async def get_insider_transactions(
        self, symbol: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            _get_insider_transactions_sync, symbol, limit, self._ticker_factory
        )

    async def get_info(self, symbol: str) -> dict[str, Any]:
        ticker = self._ticker_factory(symbol)
        return getattr(ticker, "info", {}) or {}

    async def get_earnings_calendar(
        self, from_date: str, to_date: str
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            _get_earnings_calendar_sync,
            from_date,
            to_date,
            self._calendar_factory,
        )


class FreeCompatFinancialSource:
    """Protocol-compatible source that prefers Yahoo and adds SEC segments."""

    def __init__(
        self,
        yahoo_source: YFinanceFinancialSource | None = None,
        sec_adapter: SECAdapter | None = None,
        yahoo_gateway: YahooCompatGateway | None = None,
    ) -> None:
        self._yahoo = yahoo_source or YFinanceFinancialSource()
        self._sec = sec_adapter or SECAdapter()
        self.yahoo = yahoo_gateway or YahooCompatGateway()
        self._last_segment_warnings: list[str] = []

    async def get_company_profile(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_company_profile(symbol)

    async def get_realtime_quote(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_realtime_quote(symbol)

    async def get_income_statements(
        self, symbol: str, period: str = "quarter", limit: int = 8
    ) -> list[dict[str, Any]]:
        return await self._yahoo.get_income_statements(symbol, period=period, limit=limit)

    async def get_cash_flows(
        self, symbol: str, period: str = "quarter", limit: int = 8
    ) -> list[dict[str, Any]]:
        return await self._yahoo.get_cash_flows(symbol, period=period, limit=limit)

    async def get_key_metrics(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_key_metrics(symbol)

    async def get_financial_ratios(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_financial_ratios(symbol)

    async def get_price_performance(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_price_performance(symbol)

    async def get_analyst_price_targets(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_analyst_price_targets(symbol)

    async def get_analyst_ratings(self, symbol: str) -> list[dict[str, Any]]:
        return await self._yahoo.get_analyst_ratings(symbol)

    async def get_earnings_history(
        self, symbol: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        return await self._yahoo.get_earnings_history(symbol, limit=limit)

    async def get_revenue_by_segment(
        self, symbol: str, segment_type: str = "product", **kwargs: Any
    ) -> list[dict[str, Any]] | dict[str, Any]:
        include_metadata = bool(kwargs.get("include_metadata"))
        period = str(kwargs.get("period", "annual")).lower()
        filing_types = ("10-Q", "10-K") if period.startswith("q") else ("10-K", "10-Q")

        latest_result: dict[str, Any] = {
            "data": [],
            "provider": None,
            "warnings": [
                f"No free-compat {segment_type} segment data could be derived for {symbol.upper()}.",
            ],
        }

        for filing_type in filing_types:
            latest_result = await self._sec.get_revenue_by_segment_result(
                symbol,
                segment_type=segment_type,
                filing_type=filing_type,
            )
            if latest_result["data"]:
                self._last_segment_warnings = list(latest_result["warnings"])
                if include_metadata:
                    return {
                        "symbol": symbol,
                        "data_type": "revenue_by_segment",
                        "segment_type": segment_type,
                        "period": period,
                        "source": "free-compat",
                        "provider_breakdown": {"segments": latest_result["provider"]},
                        "warnings": latest_result["warnings"],
                        "count": len(latest_result["data"]),
                        "data": latest_result["data"],
                    }
                return latest_result["data"]

        self._last_segment_warnings = list(latest_result["warnings"])
        if include_metadata:
            return {
                "symbol": symbol,
                "data_type": "revenue_by_segment",
                "segment_type": segment_type,
                "period": period,
                "source": "free-compat",
                "provider_breakdown": {"segments": latest_result["provider"]},
                "warnings": latest_result["warnings"],
                "count": 0,
                "data": [],
            }
        return []

    async def get_sector_performance(self) -> list[dict[str, Any]]:
        return await self._yahoo.get_sector_performance()

    async def screen_stocks(self, **filters: Any) -> list[dict[str, Any]]:
        return await self._yahoo.screen_stocks(**filters)

    async def search_stocks(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        return await self._yahoo.search_stocks(query, limit=limit)

    async def close(self) -> None:
        await self._yahoo.close()
        await self._sec.close()
