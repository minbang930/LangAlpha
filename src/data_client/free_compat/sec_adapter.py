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
    "LangAlpha FreeCompat support@langalpha.dev",
)

_SEGMENT_REVENUE_CONCEPTS = {
    "revenuefromcontractwithcustomerexcludingassessedtax",
    "salesrevenuenet",
    "revenues",
}
_SEGMENT_AXIS_PRIORITY = {
    "product": ("productorserviceaxis",),
    "geography": (
        "statementbusinesssegmentsaxis",
        "statementgeographicalaxis",
        "geographicalaxis",
    ),
}
_SEGMENT_LABEL_OVERRIDES = {
    "IPhone": "iPhone",
    "IPad": "iPad",
    "Service": "Services",
    "Product": "Products",
    "WearablesHomeandAccessories": "Wearables, Home and Accessories",
    "GreaterChina": "Greater China",
    "RestOfAsiaPacific": "Rest of Asia Pacific",
    "US": "United States",
    "CN": "China",
    "OtherCountries": "Other Countries",
}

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


def parse_revenue_by_segment_inline_xbrl(
    document: str,
    segment_type: str = "product",
) -> list[dict[str, Any]]:
    """Extract revenue-by-segment rows from a filing's inline XBRL contexts/facts."""

    context_index = _build_segment_context_index(document, segment_type=segment_type)
    if not context_index:
        return []

    grouped: dict[str, dict[str, float]] = defaultdict(dict)
    seen_contexts: set[tuple[str, str]] = set()

    for match in re.finditer(
        r"<ix:nonfraction\b([^>]*)>(.*?)</ix:nonfraction>",
        document,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        attributes, raw_value = match.groups()
        context_ref = _extract_attribute(attributes, "contextRef")
        if not context_ref:
            continue

        concept_name = _extract_attribute(attributes, "name")
        if not concept_name:
            continue
        concept = concept_name.split(":", 1)[-1].lower()
        if concept not in _SEGMENT_REVENUE_CONCEPTS or context_ref not in context_index:
            continue

        dedupe_key = (context_ref, concept)
        if dedupe_key in seen_contexts:
            continue

        numeric_value = _parse_inline_numeric_value(attributes, raw_value)
        if numeric_value is None:
            continue

        period_label, segment_label = context_index[context_ref]
        grouped[period_label][segment_label] = round(numeric_value, 2)
        seen_contexts.add(dedupe_key)

    output = [{period: values} for period, values in grouped.items() if values]
    if segment_type.lower() == "product":
        for row in output:
            values = next(iter(row.values()))
            if "Products" in values and any(
                label not in {"Products", "Services"} for label in values
            ):
                values.pop("Products", None)
    output.sort(key=lambda row: next(iter(row.keys())), reverse=True)
    return output


def _build_segment_context_index(
    document: str,
    *,
    segment_type: str,
) -> dict[str, tuple[str, str]]:
    segment_index: dict[str, tuple[str, str]] = {}

    for match in re.finditer(
        r"<xbrli:context id=\"([^\"]+)\">(.*?)</xbrli:context>",
        document,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        context_id, body = match.groups()
        explicit_members = re.findall(
            r"<xbrldi:explicitMember[^>]*dimension=\"([^\"]+)\"[^>]*>([^<]+)</xbrldi:explicitMember>",
            body,
            flags=re.IGNORECASE,
        )
        member = _select_segment_member(explicit_members, segment_type=segment_type)
        if not member:
            continue

        date_match = re.search(
            r"<xbrli:(?:endDate|instant)>([^<]+)</xbrli:(?:endDate|instant)>",
            body,
            flags=re.IGNORECASE,
        )
        if not date_match:
            continue

        segment_index[context_id] = (
            date_match.group(1)[:10],
            _humanize_segment_label(member),
        )

    return segment_index


def _select_segment_member(
    explicit_members: list[tuple[str, str]],
    *,
    segment_type: str,
) -> str | None:
    priorities = _SEGMENT_AXIS_PRIORITY.get(segment_type.lower(), ())
    for axis_name in priorities:
        for dimension, member in explicit_members:
            if axis_name in dimension.lower():
                return member
    return None


def _extract_attribute(attributes: str, name: str) -> str | None:
    match = re.search(rf"{name}=\"([^\"]+)\"", attributes, flags=re.IGNORECASE)
    return match.group(1) if match else None


def _parse_inline_numeric_value(attributes: str, raw_value: str) -> float | None:
    cleaned_text = re.sub(r"<[^>]+>", "", raw_value).strip()
    numeric_text = re.sub(r"[^0-9.\-]", "", cleaned_text)
    if numeric_text in {"", "-", ".", "-."}:
        return None

    try:
        value = float(numeric_text)
    except ValueError:
        return None

    scale = _extract_attribute(attributes, "scale")
    if scale is not None:
        try:
            value *= 10 ** int(scale)
        except ValueError:
            pass

    sign = _extract_attribute(attributes, "sign")
    if sign == "-" and value > 0:
        value = -value

    return value


def _humanize_segment_label(member: str) -> str:
    raw = member.split(":", 1)[-1]
    for suffix in ("Member", "Segment"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]

    override = _SEGMENT_LABEL_OVERRIDES.get(raw)
    if override:
        return override

    humanized = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    return re.sub(r"\s+", " ", humanized).strip()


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
        filing_type: str = "10-K",
    ) -> list[dict[str, Any]]:
        result = await self.get_revenue_by_segment_result(
            symbol,
            segment_type=segment_type,
            filing_type=filing_type,
        )
        return result["data"]

    async def get_revenue_by_segment_result(
        self,
        symbol: str,
        segment_type: str = "product",
        filing_type: str = "10-K",
    ) -> dict[str, Any]:
        warnings: list[str] = []

        try:
            document = await self._load_filing_document(symbol, filing_type=filing_type)
        except httpx.HTTPError as exc:
            document = None
            warnings.append(
                f"SEC {filing_type} filing fetch failed for {symbol.upper()}: {exc.__class__.__name__}."
            )
        if not document:
            warnings.append(
                f"SEC {filing_type} filing content was unavailable for {symbol.upper()}."
            )
        else:
            rows = parse_revenue_by_segment_inline_xbrl(document, segment_type=segment_type)
            if rows:
                return {
                    "data": rows,
                    "provider": "sec-inline-xbrl",
                    "warnings": warnings,
                }

            markdown_rows = parse_revenue_by_segment_markdown(
                document,
                segment_type=segment_type,
            )
            if markdown_rows:
                warnings.append(
                    f"Inline XBRL facts did not expose {segment_type} segment revenue cleanly for {symbol.upper()}; fell back to filing-markdown parsing."
                )
                return {
                    "data": markdown_rows,
                    "provider": "sec-filing-markdown",
                    "warnings": warnings,
                }

            warnings.append(
                f"SEC {filing_type} filing did not contain parseable {segment_type} segment revenue for {symbol.upper()}."
            )

        markdown = await self._load_filing_markdown_tool(symbol, filing_type=filing_type)
        if markdown:
            markdown_rows = parse_revenue_by_segment_markdown(
                markdown,
                segment_type=segment_type,
            )
            if markdown_rows:
                warnings.append(
                    f"Used legacy SEC tool markdown fallback for {symbol.upper()} {filing_type} {segment_type} segments."
                )
                return {
                    "data": markdown_rows,
                    "provider": "sec-tool-markdown",
                    "warnings": warnings,
                }

        warnings.append(
            f"No free-compat {segment_type} segment data could be derived for {symbol.upper()} from SEC {filing_type} filings."
        )
        return {"data": [], "provider": None, "warnings": warnings}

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
                headers=self._build_headers(host="data.sec.gov"),
            )
            response.raise_for_status()
            return response.json()

        return await self._cache.get_or_set(f"sec-companyfacts:{symbol.upper()}", _fetch)

    async def _load_submissions(self, cik: str) -> dict[str, Any] | None:
        async def _fetch() -> dict[str, Any] | None:
            client = await self._get_client()
            response = await client.get(
                f"{_SEC_BASE_URL}/submissions/CIK{cik}.json",
                headers=self._build_headers(host="data.sec.gov"),
            )
            response.raise_for_status()
            return response.json()

        return await self._cache.get_or_set(f"sec-submissions:{cik}", _fetch)

    async def _load_filing_document(
        self,
        symbol: str,
        *,
        filing_type: str = "10-K",
    ) -> str | None:
        if self._filing_loader is not None:
            return await self._filing_loader(symbol)

        async def _fetch() -> str | None:
            client = await self._get_client()
            cik = await self._lookup_cik(symbol)
            if not cik:
                return None
            submissions = await self._load_submissions(cik)
            recent = submissions.get("filings", {}).get("recent", {}) if submissions else {}
            forms = recent.get("form") or []
            accessions = recent.get("accessionNumber") or []
            primary_documents = recent.get("primaryDocument") or []

            for index, form in enumerate(forms):
                if str(form).upper() != filing_type.upper():
                    continue
                accession = str(accessions[index])
                primary_document = str(primary_documents[index])
                accession_compact = accession.replace("-", "")
                response = await client.get(
                    f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession_compact}/{primary_document}",
                    headers=self._build_headers(host="www.sec.gov", accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
                )
                response.raise_for_status()
                return response.text

            return None

        cache_key = f"sec-filing-document:{symbol.upper()}:{filing_type.upper()}"
        return await self._cache.get_or_set(cache_key, _fetch)

    async def _load_filing_markdown_tool(
        self,
        symbol: str,
        *,
        filing_type: str = "10-K",
    ) -> str | None:
        async def _fetch() -> str | None:
            try:
                from src.tools.sec.tool import get_sec_filing_async
            except Exception:
                return None

            content, _artifact = await get_sec_filing_async(
                symbol=symbol,
                filing_type=filing_type,
                include_financials=False,
                include_earnings_call=False,
                output_format="markdown",
            )
            return content if isinstance(content, str) else None

        cache_key = f"sec-filing-markdown:{symbol.upper()}:{filing_type.upper()}"
        return await self._cache.get_or_set(cache_key, _fetch)

    async def _lookup_cik(self, symbol: str) -> str | None:
        cache_key = f"sec-cik:{symbol.upper()}"
        cached = await self._cache.get(cache_key)
        if cached:
            return str(cached)

        client = await self._get_client()
        response = await client.get(
            "https://www.sec.gov/files/company_tickers.json",
            headers=self._build_headers(host="www.sec.gov"),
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

    def _build_headers(
        self,
        *,
        host: str,
        accept: str = "application/json, text/plain, */*",
    ) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept": accept,
            "Accept-Encoding": "gzip, deflate",
            "Host": host,
        }
