"""Fundamentals orchestration for the free-compat path."""

from __future__ import annotations

from bisect import bisect_right
from datetime import date, timedelta
from typing import Any

from src.data_client.normalize import normalize_bars
from src.data_client.yfinance.data_source import YFinanceDataSource

from .cache import AsyncTTLCache
from .financial_source import FreeCompatFinancialSource
from .growth import compute_growth_metrics
from .macro_client import FreeCompatMacroClient
from .metrics import compute_financial_ratios, compute_key_metrics
from .schemas import CompatResult, ensure_warnings
from .technicals import compute_indicator
from .valuation import compute_enterprise_values


def _merge_statement_rows(*datasets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for dataset in datasets:
        for row in dataset:
            date_key = row.get("date")
            if not date_key:
                continue
            merged.setdefault(date_key, {"date": date_key}).update(row)
    ordered = sorted(merged.values(), key=lambda row: row.get("date", ""), reverse=True)
    return ordered


def _price_lookup(statement_dates: list[str], bars: list[dict[str, Any]], fallback_price: float | None) -> dict[str, float]:
    if not bars:
        return {statement_date: fallback_price for statement_date in statement_dates if fallback_price is not None}

    ordered = sorted(
        (
            (bar["date"], float(bar["close"]))
            for bar in bars
            if bar.get("date") and bar.get("close") is not None
        ),
        key=lambda item: item[0],
    )
    dates = [item[0] for item in ordered]
    prices = [item[1] for item in ordered]
    output: dict[str, float] = {}
    for statement_date in statement_dates:
        index = bisect_right(dates, statement_date) - 1
        if index >= 0:
            output[statement_date] = prices[index]
        elif fallback_price is not None:
            output[statement_date] = fallback_price
    return output


class FreeCompatClient:
    """Free-compat fundamentals client that preserves FMP-like envelopes."""

    def __init__(
        self,
        *,
        financial_source: FreeCompatFinancialSource | None = None,
        market_source: YFinanceDataSource | None = None,
        macro_client: FreeCompatMacroClient | None = None,
        cache: AsyncTTLCache | None = None,
    ) -> None:
        self._financial = financial_source or FreeCompatFinancialSource()
        self._market = market_source or YFinanceDataSource()
        self._macro = macro_client or FreeCompatMacroClient(
            yahoo_gateway=self._financial.yahoo
        )
        self._cache = cache or AsyncTTLCache(ttl_seconds=300)

    async def get_financial_statements(
        self,
        symbol: str,
        statement_type: str = "all",
        period: str = "annual",
        limit: int = 10,
    ) -> CompatResult:
        bundle = await self._load_statement_bundle(symbol, period=period, limit=limit)
        statements = bundle.data
        if statement_type == "income":
            data = statements["income_statement"]
        elif statement_type == "balance":
            data = statements["balance_sheet"]
        elif statement_type == "cash":
            data = statements["cash_flow"]
        else:
            data = statements
        return CompatResult(
            data=data,
            provider_breakdown=bundle.provider_breakdown,
            warnings=bundle.warnings,
        )

    async def get_financial_ratios(
        self,
        symbol: str,
        period: str = "annual",
        limit: int = 10,
    ) -> CompatResult:
        bundle = await self._load_statement_bundle(symbol, period=period, limit=limit)
        quote = await self._latest_quote(symbol)
        prices, price_warnings = await self._statement_prices(
            symbol,
            [row.get("date") for row in bundle.data["income_statement"] if row.get("date")],
            fallback_price=quote.get("price"),
        )
        enterprise_values = compute_enterprise_values(
            bundle.data["balance_sheet"],
            price_by_date=prices,
            shares_outstanding=quote.get("sharesOutstanding"),
        )
        key_metrics = compute_key_metrics(
            bundle.data["income_statement"],
            bundle.data["balance_sheet"],
            enterprise_values,
            current_quote=quote,
            shares_outstanding=quote.get("sharesOutstanding"),
        )
        ratios = compute_financial_ratios(
            bundle.data["income_statement"],
            bundle.data["balance_sheet"],
            bundle.data["cash_flow"],
        )
        return CompatResult(
            data={"key_metrics": key_metrics, "ratios": ratios},
            provider_breakdown={
                **bundle.provider_breakdown,
                "key_metrics": "local-compute",
                "ratios": "local-compute",
                "market_data": "yfinance",
            },
            warnings=ensure_warnings(bundle.warnings, price_warnings),
        )

    async def get_growth_metrics(
        self,
        symbol: str,
        period: str = "annual",
        limit: int = 10,
    ) -> CompatResult:
        bundle = await self._load_statement_bundle(symbol, period=period, limit=limit)
        merged = _merge_statement_rows(
            bundle.data["income_statement"],
            bundle.data["balance_sheet"],
            bundle.data["cash_flow"],
        )
        return CompatResult(
            data={
                "financial_growth": compute_growth_metrics(merged),
                "income_statement_growth": compute_growth_metrics(
                    bundle.data["income_statement"]
                ),
            },
            provider_breakdown={
                **bundle.provider_breakdown,
                "growth": "local-compute",
            },
            warnings=bundle.warnings,
        )

    async def get_historical_valuation(
        self,
        symbol: str,
        period: str = "annual",
        limit: int = 10,
    ) -> CompatResult:
        bundle = await self._load_statement_bundle(symbol, period=period, limit=limit)
        quote = await self._latest_quote(symbol)
        prices, price_warnings = await self._statement_prices(
            symbol,
            [row.get("date") for row in bundle.data["balance_sheet"] if row.get("date")],
            fallback_price=quote.get("price"),
        )
        enterprise_values = compute_enterprise_values(
            bundle.data["balance_sheet"],
            price_by_date=prices,
            shares_outstanding=quote.get("sharesOutstanding"),
        )
        warnings = ensure_warnings(
            bundle.warnings,
            price_warnings,
            [
                "DCF outputs are not modeled in free-compat mode yet; returning empty arrays for current_dcf and historical_dcf.",
            ],
        )
        return CompatResult(
            data={
                "current_dcf": [],
                "historical_dcf": [],
                "enterprise_value": enterprise_values,
            },
            provider_breakdown={
                **bundle.provider_breakdown,
                "enterprise_value": "local-compute",
                "market_data": "yfinance",
            },
            warnings=warnings,
        )

    async def get_insider_trades(self, symbol: str, limit: int = 50) -> CompatResult:
        trades = await self._financial.yahoo.get_insider_transactions(symbol, limit=limit)
        bought = 0
        sold = 0
        for trade in trades:
            transaction_type = str(trade.get("transactionType") or "").lower()
            shares = trade.get("securitiesTransacted") or 0
            try:
                share_count = abs(float(shares))
            except (TypeError, ValueError):
                share_count = 0
            if "sale" in transaction_type or "sell" in transaction_type:
                sold += share_count
            elif "buy" in transaction_type or "purchase" in transaction_type:
                bought += share_count
        warnings = [] if trades else ["Yahoo insider transaction data was unavailable in free-compat mode."]
        return CompatResult(
            data={
                "trades": trades,
                "stats": [{"totalBought": bought, "totalSold": sold, "transactionCount": len(trades)}] if trades else [],
            },
            provider_breakdown={"transactions": "yfinance", "stats": "local-compute"},
            warnings=warnings,
        )

    async def get_dividends_and_splits(self, symbol: str) -> CompatResult:
        dividends = await self._financial.yahoo.get_dividends(symbol)
        splits = await self._financial.yahoo.get_splits(symbol)
        warnings = []
        if not dividends:
            warnings.append("Dividend history was unavailable from Yahoo in free-compat mode.")
        if not splits:
            warnings.append("Split history was unavailable from Yahoo in free-compat mode.")
        return CompatResult(
            data={"dividends": dividends, "splits": splits},
            provider_breakdown={"dividends": "yfinance", "splits": "yfinance"},
            warnings=warnings,
        )

    async def get_shares_float(self, symbol: str) -> CompatResult:
        data = await self._financial.yahoo.get_shares_float(symbol)
        warnings = []
        if not data:
            warnings.append("Shares float data was unavailable from Yahoo in free-compat mode.")
        elif data[0].get("floatShares") in (None, 0):
            warnings.append("Float shares are partial in free-compat mode; Yahoo did not provide a reliable floatShares value.")
        return CompatResult(
            data=data,
            provider_breakdown={"float": "yfinance"},
            warnings=warnings,
        )

    async def get_key_executives(self, symbol: str) -> CompatResult:
        data = await self._financial.yahoo.get_company_officers(symbol)
        warnings = []
        if not data:
            warnings.append("Key executive data was unavailable from Yahoo in free-compat mode.")
        elif any(record.get("pay") in (None, 0) for record in data):
            warnings.append("Executive compensation is partial in free-compat mode; Yahoo does not reliably expose pay for every officer.")
        return CompatResult(
            data=data,
            provider_breakdown={"executives": "yfinance"},
            warnings=warnings,
        )

    async def get_technical_indicator(
        self,
        symbol: str,
        indicator: str,
        period: int = 14,
        timeframe: str = "1day",
    ) -> CompatResult:
        interval = timeframe.lower()
        if interval in {"1day", "daily"}:
            raw_rows = await self._market.get_daily(
                symbol,
                from_date=(date.today() - timedelta(days=750)).isoformat(),
                to_date=date.today().isoformat(),
            )
            normalized = normalize_bars(raw_rows or [], symbol)
        else:
            raw_rows = await self._market.get_intraday(symbol, interval=interval)
            normalized = normalize_bars(raw_rows or [], symbol, intraday=True)

        data = compute_indicator(normalized, indicator=indicator, period=period)
        return CompatResult(
            data=data,
            provider_breakdown={"ohlcv": "yfinance", "indicator": "local-compute"},
            warnings=[] if data else ["Technical indicator could not be computed from Yahoo OHLCV data in free-compat mode."],
        )

    async def close(self) -> None:
        await self._financial.close()
        await self._market.close()
        await self._macro.close()

    async def _load_statement_bundle(
        self,
        symbol: str,
        period: str = "annual",
        limit: int = 10,
    ) -> CompatResult:
        async def _build() -> CompatResult:
            sec_statements = await self._financial._sec.get_statements(symbol, period=period, limit=limit)
            yahoo_income = await self._financial.get_income_statements(symbol, period=period, limit=limit)
            yahoo_balance = await self._financial.yahoo.get_balance_sheets(symbol, period=period, limit=limit)
            yahoo_cash = await self._financial.get_cash_flows(symbol, period=period, limit=limit)

            warnings: list[str] = []
            provider_breakdown: dict[str, str] = {}

            income = sec_statements.get("income_statement") or yahoo_income
            if sec_statements.get("income_statement"):
                provider_breakdown["income_statement"] = "sec"
            else:
                provider_breakdown["income_statement"] = "yfinance"
                warnings.append("SEC income statement normalization was unavailable; fell back to Yahoo statements.")

            balance = sec_statements.get("balance_sheet") or yahoo_balance
            if sec_statements.get("balance_sheet"):
                provider_breakdown["balance_sheet"] = "sec"
            else:
                provider_breakdown["balance_sheet"] = "yfinance"
                warnings.append("SEC balance sheet normalization was unavailable; fell back to Yahoo statements.")

            cash_flow = sec_statements.get("cash_flow") or yahoo_cash
            if sec_statements.get("cash_flow"):
                provider_breakdown["cash_flow"] = "sec"
            else:
                provider_breakdown["cash_flow"] = "yfinance"
                warnings.append("SEC cash flow normalization was unavailable; fell back to Yahoo statements.")

            if all(value == "sec" for value in provider_breakdown.values()):
                provider_breakdown["statements"] = "sec"
            elif any(value == "sec" for value in provider_breakdown.values()):
                provider_breakdown["statements"] = "mixed"
                provider_breakdown["fallback"] = "yfinance"
            else:
                provider_breakdown["statements"] = "yfinance"

            return CompatResult(
                data={
                    "income_statement": income or [],
                    "balance_sheet": balance or [],
                    "cash_flow": cash_flow or [],
                },
                provider_breakdown=provider_breakdown,
                warnings=warnings,
            )

        result = await self._cache.get_or_set(
            f"free-compat:statements:{symbol.upper()}:{period}:{limit}",
            _build,
        )
        return result

    async def _latest_quote(self, symbol: str) -> dict[str, Any]:
        quote_rows = await self._financial.get_realtime_quote(symbol)
        quote = quote_rows[0] if quote_rows else {}
        shares_float_rows = await self._financial.yahoo.get_shares_float(symbol)
        if shares_float_rows:
            quote.setdefault("sharesOutstanding", shares_float_rows[0].get("outstandingShares"))
        return quote

    async def _statement_prices(
        self,
        symbol: str,
        statement_dates: list[str],
        fallback_price: float | None = None,
    ) -> tuple[dict[str, float], list[str]]:
        try:
            raw_rows = await self._market.get_daily(
                symbol,
                from_date=(date.today() - timedelta(days=3650)).isoformat(),
                to_date=date.today().isoformat(),
            )
            normalized = normalize_bars(raw_rows or [], symbol)
            price_map = _price_lookup(statement_dates, normalized, fallback_price)
            warnings = []
            if fallback_price is not None and any(date_key not in price_map for date_key in statement_dates):
                warnings.append("Some historical valuation rows used current Yahoo price as a fallback for missing historical closes.")
            return price_map, warnings
        except Exception:
            if fallback_price is not None:
                return (
                    {statement_date: fallback_price for statement_date in statement_dates},
                    ["Historical Yahoo price data was unavailable; used the current quote as a valuation fallback."],
                )
            return {}, ["Historical Yahoo price data was unavailable for free-compat valuation calculations."]
