"""SEC-backed statement normalization for the free-compat path."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from typing import Any, Awaitable, Callable

import httpx

from .cache import AsyncTTLCache


_SEC_BASE_URL = "https://data.sec.gov"
_DEFAULT_USER_AGENT = os.getenv(
    "FREE_COMPAT_USER_AGENT",
    "LangAlpha free-compat support@example.com",
)

_INCOME_CONCEPTS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
        "Revenues",
    ),
    "grossProfit": ("GrossProfit",),
    "operatingIncome": ("OperatingIncomeLoss",),
    "netIncome": ("NetIncomeLoss", "ProfitLoss"),
    "costOfRevenue": ("CostOfGoodsSold", "CostOfSales"),
    "interestExpense": ("InterestExpenseAndOther", "InterestExpense"),
    "incomeTaxExpense": ("IncomeTaxExpenseBenefit",),
    "incomeBeforeTax": ("IncomeBeforeTaxExpenseBenefit", "PretaxIncome"),
    "epsdiluted": ("EarningsPerShareDiluted",),
    "basicEps": ("EarningsPerShareBasic",),
    "weightedAverageShsOutDil": (
        "WeightedAverageNumberOfDilutedSharesOutstanding",
    ),
    "weightedAverageShsOut": ("WeightedAverageNumberOfSharesOutstandingBasic",),
}

_BALANCE_CONCEPTS: dict[str, tuple[str, ...]] = {
    "totalAssets": ("Assets",),
    "totalLiabilities": ("Liabilities",),
    "totalStockholdersEquity": (
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ),
    "cashAndCashEquivalents": ("CashAndCashEquivalentsAtCarryingValue",),
    "shortTermInvestments": ("AvailableForSaleSecuritiesCurrent",),
    "totalCurrentAssets": ("AssetsCurrent",),
    "totalCurrentLiabilities": ("LiabilitiesCurrent",),
    "inventory": ("InventoryNet",),
    "netReceivables": ("AccountsReceivableNetCurrent",),
    "longTermDebt": (
        "LongTermDebtNoncurrent",
        "LongTermDebtAndCapitalLeaseObligations",
    ),
    "totalDebt": (
        "LongTermDebtNoncurrent",
        "LongTermDebtAndCapitalLeaseObligations",
        "LongTermDebtCurrent",
        "ShortTermBorrowings",
    ),
}

_CASHFLOW_CONCEPTS: dict[str, tuple[str, ...]] = {
    "operatingCashFlow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capitalExpenditure": ("PaymentsToAcquirePropertyPlantAndEquipment",),
    "depreciationAndAmortization": (
        "DepreciationDepletionAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
    ),
    "stockBasedCompensation": ("ShareBasedCompensation",),
    "dividendsPaid": ("PaymentsOfDividends",),
}


def _normalize_period_label(period: str) -> str:
    return "quarter" if str(period).lower().startswith("q") else "annual"


def _iter_units(facts: dict[str, Any], concept: str) -> list[dict[str, Any]]:
    units = (
        facts.get("facts", {})
        .get("us-gaap", {})
        .get(concept, {})
        .get("units", {})
    )
    entries: list[dict[str, Any]] = []
    for values in units.values():
        if isinstance(values, list):
            entries.extend(values)
    return entries


def _select_entries(entries: list[dict[str, Any]], period: str) -> dict[str, dict[str, Any]]:
    target_period = _normalize_period_label(period)
    selected: dict[str, dict[str, Any]] = {}

    for entry in entries:
        end = entry.get("end")
        if not end or "val" not in entry:
            continue
        form = str(entry.get("form") or "")
        fiscal_period = str(entry.get("fp") or "")
        if target_period == "annual":
            if fiscal_period != "FY" and form != "10-K":
                continue
        else:
            if not fiscal_period.startswith("Q") and form != "10-Q":
                continue

        existing = selected.get(end)
        if existing is None or str(entry.get("filed", "")) > str(existing.get("filed", "")):
            selected[end] = entry

    return selected


def _apply_field_map(
    payload: dict[str, Any],
    field_map: dict[str, tuple[str, ...]],
    period: str,
) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = defaultdict(dict)

    for field_name, concepts in field_map.items():
        for concept in concepts:
            selected = _select_entries(_iter_units(payload, concept), period)
            if not selected:
                continue
            for end_date, entry in selected.items():
                row = rows[end_date]
                row["date"] = end_date
                row["calendarYear"] = entry.get("fy")
                row["period"] = entry.get("fp")
                row["fillingDate"] = entry.get("filed")
                value = entry.get("val")
                if field_name == "capitalExpenditure" and value is not None:
                    value = -abs(value)
                if field_name == "totalDebt":
                    row[field_name] = (row.get(field_name) or 0) + value
                else:
                    row[field_name] = value
            break

    return rows


def normalize_companyfacts_statements(
    payload: dict[str, Any],
    period: str = "annual",
    limit: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """Normalize SEC companyfacts into FMP-like statement rows."""

    income_rows = _apply_field_map(payload, _INCOME_CONCEPTS, period)
    balance_rows = _apply_field_map(payload, _BALANCE_CONCEPTS, period)
    cash_rows = _apply_field_map(payload, _CASHFLOW_CONCEPTS, period)

    for date_key, row in income_rows.items():
        revenue = row.get("revenue")
        gross_profit = row.get("grossProfit")
        operating_income = row.get("operatingIncome")
        net_income = row.get("netIncome")
        diluted_shares = row.get("weightedAverageShsOutDil")
        if revenue not in (None, 0):
            if gross_profit is not None:
                row["grossProfitRatio"] = round(gross_profit / revenue, 6)
            if operating_income is not None:
                row["operatingIncomeRatio"] = round(operating_income / revenue, 6)
            if net_income is not None:
                row["netIncomeRatio"] = round(net_income / revenue, 6)
        if diluted_shares not in (None, 0) and net_income is not None:
            row["epsdiluted"] = round(net_income / diluted_shares, 6)

        balance_row = balance_rows.get(date_key)
        if balance_row:
            cash = balance_row.get("cashAndCashEquivalents") or 0
            short_term = balance_row.get("shortTermInvestments") or 0
            balance_row["cashAndShortTermInvestments"] = cash + short_term

        cash_row = cash_rows.get(date_key)
        if cash_row:
            ocf = cash_row.get("operatingCashFlow")
            capex = cash_row.get("capitalExpenditure")
            if ocf is not None and capex is not None:
                cash_row["freeCashFlow"] = ocf + capex

    def _sorted_rows(rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        ordered = sorted(rows.values(), key=lambda row: row.get("date", ""), reverse=True)
        return ordered[:limit]

    return {
        "income_statement": _sorted_rows(income_rows),
        "balance_sheet": _sorted_rows(balance_rows),
        "cash_flow": _sorted_rows(cash_rows),
    }


def parse_revenue_by_segment_markdown(
    markdown: str,
    segment_type: str = "product",
) -> list[dict[str, Any]]:
    """Parse a simple markdown segment table into FMP-style flat records."""

    target = segment_type.lower()
    heading_patterns = {
        "product": (
            "net sales by product",
            "revenue by product",
            "sales by product",
        ),
        "geography": (
            "net sales by reportable segment",
            "net sales by geographic",
            "revenue by geographic",
            "sales by geographic",
        ),
    }
    lowered = markdown.lower()
    start = 0
    for pattern in heading_patterns.get(target, ()):
        index = lowered.find(pattern)
        if index >= 0:
            start = index
            break
    snippet = markdown[start:]

    table_lines = [line.strip() for line in snippet.splitlines() if line.strip().startswith("|")]
    if len(table_lines) < 3:
        return []

    header_cells = [cell.strip() for cell in table_lines[0].strip("|").split("|")]
    if len(header_cells) < 3:
        return []

    period_labels = header_cells[1:]
    grouped: dict[str, dict[str, float]] = {label: {} for label in period_labels}

    scale = 1.0
    numeric_values: list[float] = []

    for line in table_lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != len(header_cells):
            continue
        segment = cells[0]
        if not segment or segment.lower() == "total":
            continue
        for label, raw_value in zip(period_labels, cells[1:], strict=False):
            cleaned = re.sub(r"[^0-9.\-]", "", raw_value)
            if not cleaned:
                continue
            value = float(cleaned)
            numeric_values.append(abs(value))
            grouped[label][segment] = value

    if numeric_values and max(numeric_values) < 1_000_000:
        scale = 1_000_000.0

    output: list[dict[str, Any]] = []
    for label in period_labels:
        output.append(
            {
                label: {
                    segment: round(value * scale, 2)
                    for segment, value in grouped.get(label, {}).items()
                }
            }
        )

    output.sort(key=lambda row: next(iter(row.keys())), reverse=True)
    return output


class SECAdapter:
    """Minimal SEC adapter for companyfacts statements and segment parsing."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache: AsyncTTLCache | None = None,
        user_agent: str | None = None,
        companyfacts_loader: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
        filing_loader: Callable[[str], Awaitable[str | None]] | None = None,
    ) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None
        self._cache = cache or AsyncTTLCache(ttl_seconds=3600)
        self._user_agent = user_agent or _DEFAULT_USER_AGENT
        self._companyfacts_loader = companyfacts_loader
        self._filing_loader = filing_loader

    async def get_statements(
        self,
        symbol: str,
        period: str = "annual",
        limit: int = 10,
    ) -> dict[str, list[dict[str, Any]]]:
        payload = await self._load_companyfacts(symbol)
        if not payload:
            return {
                "income_statement": [],
                "balance_sheet": [],
                "cash_flow": [],
            }
        return normalize_companyfacts_statements(payload, period=period, limit=limit)

    async def get_revenue_by_segment(
        self,
        symbol: str,
        segment_type: str = "product",
    ) -> list[dict[str, Any]]:
        markdown = await self._load_filing_markdown(symbol)
        if not markdown:
            return []
        return parse_revenue_by_segment_markdown(markdown, segment_type=segment_type)

    async def close(self) -> None:
        if self._http_client is not None and self._owns_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def _load_companyfacts(self, symbol: str) -> dict[str, Any] | None:
        if self._companyfacts_loader is not None:
            return await self._companyfacts_loader(symbol)

        async def _fetch() -> dict[str, Any] | None:
            client = await self._get_client()
            cik = await self._lookup_cik(symbol)
            if not cik:
                return None
            response = await client.get(
                f"{_SEC_BASE_URL}/api/xbrl/companyfacts/CIK{cik}.json",
                headers={"User-Agent": self._user_agent},
            )
            response.raise_for_status()
            return response.json()

        return await self._cache.get_or_set(f"sec-companyfacts:{symbol.upper()}", _fetch)

    async def _load_filing_markdown(self, symbol: str) -> str | None:
        if self._filing_loader is not None:
            return await self._filing_loader(symbol)

        async def _fetch() -> str | None:
            try:
                from src.tools.sec.tool import get_sec_filing_async
            except Exception:
                return None

            content, _artifact = await get_sec_filing_async(
                symbol=symbol,
                filing_type="10-K",
                include_financials=False,
                include_earnings_call=False,
                output_format="markdown",
            )
            return content if isinstance(content, str) else None

        return await self._cache.get_or_set(f"sec-filing:{symbol.upper()}", _fetch)

    async def _lookup_cik(self, symbol: str) -> str | None:
        cache_key = f"sec-cik:{symbol.upper()}"
        cached = await self._cache.get(cache_key)
        if cached:
            return str(cached)

        client = await self._get_client()
        response = await client.get(
            "https://www.sec.gov/files/company_tickers.json",
            headers={"User-Agent": self._user_agent},
        )
        response.raise_for_status()
        payload = response.json()

        wanted = symbol.upper()
        for row in payload.values():
            if str(row.get("ticker", "")).upper() == wanted:
                cik = str(row.get("cik_str", "")).zfill(10)
                await self._cache.set(cache_key, cik, ttl_seconds=86400)
                return cik
        return None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        return self._http_client
