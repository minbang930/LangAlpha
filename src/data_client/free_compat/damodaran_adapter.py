"""Damodaran market risk premium adapter for free-compat."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import httpx

from .cache import AsyncTTLCache
from .schemas import ensure_warnings


_DEFAULT_USER_AGENT = os.getenv(
    "FREE_COMPAT_USER_AGENT",
    "LangAlpha free-compat support@example.com",
)
_MARKET_RISK_SNAPSHOT_ENV = "FREE_COMPAT_MARKET_RISK_PREMIUM_SNAPSHOT"
_DAMODARAN_DATACURRENT_URL = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html"
_DAMODARAN_DEFAULT_XLSX_URLS = [
    "https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctryprem.xlsx",
    "https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctrypremApr26.xlsx",
    "https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctrypremJuly25.xlsx",
]
_DAMODARAN_HTML_URLS = [
    "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ctryprem.html",
    "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ctryprem.htm",
]
_XLSX_NS = {
    "a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _repo_snapshot_path() -> Path:
    return _repo_root() / "data" / "market_risk_premium" / "damodaran_country_risk_premium.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    stripped = value.strip().replace(",", "")
    if not stripped or stripped.upper() == "NA":
        return None
    try:
        return float(stripped)
    except ValueError:
        return None


def _parse_percent_text(value: str | None) -> float | None:
    if value is None:
        return None
    stripped = value.strip().replace("%", "").replace(",", "")
    if not stripped or stripped.upper() == "NA":
        return None
    try:
        return round(float(stripped), 2)
    except ValueError:
        return None


def _as_percent_points(value: str | None) -> float | None:
    parsed = _parse_float(value)
    if parsed is None:
        return None
    if abs(parsed) <= 1:
        parsed *= 100
    return round(parsed, 2)


def _clean_text(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())


def _dedupe(values: list[str]) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value and value not in seen:
            seen.add(value)
            output.append(value)
    return output


def _looks_numeric_text(value: str | None) -> bool:
    if value is None:
        return False
    return bool(re.fullmatch(r"[-+0-9.Ee]+", value.strip()))


def _xlsx_quality_is_poor(rows: list[dict[str, Any]]) -> bool:
    if not rows:
        return True
    suspicious = 0
    for row in rows:
        region = row.get("region")
        rating = row.get("rating")
        if not region or _looks_numeric_text(str(region)):
            suspicious += 1
            continue
        if not rating or _looks_numeric_text(str(rating)):
            suspicious += 1
    return (suspicious / len(rows)) > 0.02


def parse_country_risk_premium_csv(text: str) -> list[dict[str, Any]]:
    """Parse country risk premium CSV into a stable list of records."""

    reader = csv.DictReader(io.StringIO(text))
    output: list[dict[str, Any]] = []

    for row in reader:
        country = (row.get("Country") or "").strip()
        if not country:
            continue
        try:
            country_risk = float(row.get("Country Risk Premium") or 0)
            total_erp = float(row.get("Total ERP") or 0)
        except (TypeError, ValueError):
            continue

        output.append(
            {
                "country": country,
                "countryRiskPremium": country_risk,
                "totalEquityRiskPremium": total_erp,
            }
        )

    output.sort(key=lambda row: row["country"])
    return output


def parse_country_risk_premium_html(text: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse the Damodaran HTML export table into a stable list of records."""

    as_of_match = re.search(
        r"Last updated:\s*((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})",
        text,
        re.IGNORECASE,
    )
    as_of = (
        datetime.strptime(as_of_match.group(1), "%B %d, %Y").date().isoformat()
        if as_of_match
        else None
    )

    table_snippets = list(re.finditer(r"<table.*?</table>", text, re.IGNORECASE | re.DOTALL))
    table_html: str | None = None
    for match in table_snippets:
        snippet = match.group(0)
        if "Country Risk Premium" in snippet and "Equity Risk Premium" in snippet:
            table_html = snippet
            break
    if table_html is None and len(table_snippets) >= 2:
        table_html = table_snippets[1].group(0)
    if table_html is None:
        raise ValueError("Damodaran HTML table was not found.")

    rows: list[dict[str, Any]] = []
    row_matches = re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, re.IGNORECASE | re.DOTALL)
    for row_html in row_matches[1:]:
        cells = [
            _clean_text(cell)
            for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_html, re.IGNORECASE | re.DOTALL)
        ]
        if len(cells) < 5:
            continue
        country = cells[0]
        if not country or country == "Country":
            continue
        rows.append(
            {
                "country": country,
                "rating": cells[1] or None,
                "defaultSpread": _parse_percent_text(cells[2]),
                "countryRiskPremium": _parse_percent_text(cells[3]),
                "totalEquityRiskPremium": _parse_percent_text(cells[4]),
                "taxRate": _parse_percent_text(cells[5]) if len(cells) > 5 else None,
                "sovereignCds": _parse_percent_text(cells[6]) if len(cells) > 6 else None,
                "cdsTotalEquityRiskPremium": _parse_percent_text(cells[7]) if len(cells) > 7 else None,
            }
        )

    rows.sort(key=lambda item: item["country"])
    return rows, as_of


def parse_country_risk_premium_xlsx(
    workbook_bytes: bytes,
    *,
    as_of: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Parse the live Damodaran XLSX workbook without third-party Excel dependencies."""

    with zipfile.ZipFile(io.BytesIO(workbook_bytes)) as zf:
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        relationships = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        relationship_map = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in relationships
        }
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            shared = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(node.text or "" for node in entry.iterfind(".//a:t", _XLSX_NS))
                for entry in shared.findall("a:si", _XLSX_NS)
            ]

        target = None
        for sheet in workbook.find("a:sheets", _XLSX_NS) or []:
            if sheet.attrib.get("name") == "ERPs by country":
                rel_id = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
                target = "xl/" + relationship_map[rel_id].lstrip("/")
                break
        if target is None:
            raise ValueError("Damodaran workbook did not contain the ERPs by country sheet.")

        worksheet = ET.fromstring(zf.read(target))
        sheet_data = worksheet.find("a:sheetData", _XLSX_NS)
        if sheet_data is None:
            raise ValueError("Damodaran workbook sheet data was empty.")

        rows: list[dict[str, str]] = []
        for row in sheet_data.findall("a:row", _XLSX_NS):
            parsed_row: dict[str, str] = {}
            for cell in row.findall("a:c", _XLSX_NS):
                ref = cell.attrib.get("r", "")
                column = "".join(ch for ch in ref if ch.isalpha())
                cell_type = cell.attrib.get("t")
                value_node = cell.find("a:v", _XLSX_NS)
                if value_node is None:
                    continue
                value = shared_strings[int(value_node.text)] if cell_type == "s" else value_node.text
                parsed_row[column] = value
            if parsed_row:
                rows.append(parsed_row)

    resolved_as_of = as_of
    if not resolved_as_of:
        date_match = next(
            (
                row.get("B")
                for row in rows
                if row.get("A") == "Date of update:"
            ),
            None,
        )
        if date_match:
            parsed = _parse_float(date_match)
            if parsed and parsed > 45000:
                excel_epoch = datetime(1899, 12, 30)
                resolved_as_of = (excel_epoch + timedelta(days=parsed)).date().isoformat()

    mature_market_premium = next(
        (_as_percent_points(row.get("E")) for row in rows if row.get("A") == "Enter the current risk premium for the US ="),
        None,
    )
    output: list[dict[str, Any]] = []
    header_seen = False
    for row in rows:
        country = row.get("A")
        if country == "Country":
            header_seen = True
            continue
        if not header_seen or not country:
            continue
        total_equity = _as_percent_points(row.get("E"))
        country_risk = _as_percent_points(row.get("F"))
        if total_equity is None and country_risk is None:
            continue
        output.append(
            {
                "country": country.strip(),
                "region": row.get("B") or None,
                "rating": row.get("C") or None,
                "defaultSpread": _as_percent_points(row.get("D")),
                "countryRiskPremium": country_risk,
                "totalEquityRiskPremium": total_equity,
                "sovereignCds": _as_percent_points(row.get("G")),
                "cdsTotalEquityRiskPremium": _as_percent_points(row.get("H")),
                "cdsCountryRiskPremium": _as_percent_points(row.get("I")),
                "matureMarketPremium": mature_market_premium,
            }
        )

    output.sort(key=lambda item: item["country"])
    return output, resolved_as_of


class DamodaranAdapter:
    """Damodaran risk premium adapter with live + snapshot + cache fallback."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache: AsyncTTLCache | None = None,
        user_agent: str | None = None,
    ) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None
        self._cache = cache or AsyncTTLCache(ttl_seconds=86400)
        self._user_agent = user_agent or _DEFAULT_USER_AGENT
        cache_dir = os.getenv("FREE_COMPAT_CACHE_DIR")
        self._last_known_good_path = (
            Path(cache_dir) / "damodaran_market_risk_premium_last_known_good.json"
            if cache_dir
            else None
        )

    async def get_market_risk_premium(self) -> dict[str, Any]:
        return await self._cache.get_or_set(
            "damodaran:country-risk-premium:v2",
            self._resolve_market_risk_premium,
        )

    async def _resolve_market_risk_premium(self) -> dict[str, Any]:
        xlsx_failures: list[str] = []
        html_failures: list[str] = []
        retrieved_at = _utc_now_iso()

        discovered_urls: list[str] = []
        as_of: str | None = None
        try:
            discovered_urls, as_of = await self._discover_live_xlsx_urls()
        except Exception as exc:  # noqa: BLE001
            xlsx_failures.append(f"Damodaran update index fetch failed: {exc.__class__.__name__}.")

        for url in _dedupe(discovered_urls + _DAMODARAN_DEFAULT_XLSX_URLS):
            try:
                client = await self._get_client()
                response = await client.get(url, headers={"User-Agent": self._user_agent})
                response.raise_for_status()
                data, parsed_as_of = parse_country_risk_premium_xlsx(response.content, as_of=as_of)
                if _xlsx_quality_is_poor(data):
                    raise ValueError("Damodaran xlsx quality gate rejected malformed rows.")
                payload = self._build_payload(
                    data=data,
                    provider="damodaran-live-xlsx",
                    warnings=[],
                    as_of=parsed_as_of or as_of,
                    retrieved_at=retrieved_at,
                    retrieval_method="live-xlsx",
                    stale=False,
                    fallback_used=False,
                )
                await self._write_last_known_good(payload)
                return payload
            except Exception as exc:  # noqa: BLE001
                xlsx_failures.append(
                    f"Damodaran xlsx source failed for {url}: {exc.__class__.__name__}."
                )

        for url in _DAMODARAN_HTML_URLS:
            try:
                client = await self._get_client()
                response = await client.get(url, headers={"User-Agent": self._user_agent})
                response.raise_for_status()
                data, parsed_as_of = parse_country_risk_premium_html(response.text)
                payload = self._build_payload(
                    data=data,
                    provider="damodaran-live-html",
                    warnings=[
                        "Damodaran xlsx live fetch failed, serving HTML export instead.",
                    ],
                    as_of=parsed_as_of or as_of,
                    retrieved_at=retrieved_at,
                    retrieval_method="live-html",
                    stale=False,
                    fallback_used=True,
                )
                await self._write_last_known_good(payload)
                return payload
            except Exception as exc:  # noqa: BLE001
                html_failures.append(
                    f"Damodaran HTML export failed for {url}: {exc.__class__.__name__}."
                )

        fallback_warnings = ensure_warnings(xlsx_failures, html_failures)
        fallback_payload = self._load_manual_snapshot(
            warnings=fallback_warnings,
            retrieved_at=retrieved_at,
        )
        if fallback_payload is not None:
            return fallback_payload

        snapshot_payload = self._load_snapshot_file(
            _repo_snapshot_path(),
            provider="damodaran-snapshot",
            retrieval_method="repo-snapshot",
            retrieved_at=retrieved_at,
            warnings=[
                *fallback_warnings,
                "Damodaran live fetch failed, serving repository snapshot.",
            ],
        )
        if snapshot_payload is not None:
            return snapshot_payload

        last_known_good_payload = self._load_last_known_good_cache(
            warnings=[
                *fallback_warnings,
                "Damodaran live fetch failed, serving last-known-good cache.",
            ],
            retrieved_at=retrieved_at,
        )
        if last_known_good_payload is not None:
            return last_known_good_payload

        return self._build_payload(
            data=[],
            provider="damodaran-unavailable",
            warnings=ensure_warnings(
                fallback_warnings,
                ["Damodaran country risk premium data was unavailable in free-compat mode."],
            ),
            as_of=None,
            retrieved_at=retrieved_at,
            retrieval_method="unavailable",
            stale=True,
            fallback_used=True,
        )

    async def close(self) -> None:
        if self._http_client is not None and self._owns_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        return self._http_client

    async def _discover_live_xlsx_urls(self) -> tuple[list[str], str | None]:
        client = await self._get_client()
        response = await client.get(
            _DAMODARAN_DATACURRENT_URL,
            headers={"User-Agent": self._user_agent},
        )
        response.raise_for_status()
        text = response.text
        links = [
            urljoin(_DAMODARAN_DATACURRENT_URL, match)
            for match in re.findall(r'https?://[^"\']*ctryprem[^"\']+\.xlsx', text, re.IGNORECASE)
        ]
        as_of_match = re.search(
            r"Country risk premiums last updates:\s*(?:<[^>]+>\s*)*((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})",
            text,
            re.IGNORECASE,
        )
        as_of = (
            datetime.strptime(as_of_match.group(1), "%B %d, %Y").date().isoformat()
            if as_of_match
            else None
        )
        return _dedupe(links), as_of

    def _load_manual_snapshot(
        self,
        *,
        warnings: list[str],
        retrieved_at: str,
    ) -> dict[str, Any] | None:
        manual_path_value = os.getenv(_MARKET_RISK_SNAPSHOT_ENV, "").strip()
        if not manual_path_value:
            return None
        manual_path = Path(manual_path_value).expanduser()
        if not manual_path.is_absolute():
            manual_path = (_repo_root() / manual_path).resolve()
        return self._load_snapshot_file(
            manual_path,
            provider="manual-snapshot",
            retrieval_method="manual-snapshot",
            retrieved_at=retrieved_at,
            warnings=[
                *warnings,
                "Damodaran live fetch failed, serving manual snapshot override.",
            ],
        )

    def _load_last_known_good_cache(
        self,
        *,
        warnings: list[str],
        retrieved_at: str,
    ) -> dict[str, Any] | None:
        if self._last_known_good_path is None:
            return None
        return self._load_snapshot_file(
            self._last_known_good_path,
            provider="last-known-good-cache",
            retrieval_method="last-known-good-cache",
            retrieved_at=retrieved_at,
            warnings=warnings,
        )

    def _load_snapshot_file(
        self,
        path: Path,
        *,
        provider: str,
        retrieval_method: str,
        retrieved_at: str,
        warnings: list[str],
    ) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        data = payload.get("data")
        if not isinstance(data, list):
            return None
        return self._build_payload(
            data=data,
            provider=provider,
            warnings=warnings,
            as_of=payload.get("as_of"),
            retrieved_at=retrieved_at,
            retrieval_method=retrieval_method,
            stale=True,
            fallback_used=True,
        )

    async def _write_last_known_good(self, payload: dict[str, Any]) -> None:
        if self._last_known_good_path is None:
            return
        try:
            self._last_known_good_path.parent.mkdir(parents=True, exist_ok=True)
            self._last_known_good_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "source": "damodaran",
                        "provider": payload["provider"],
                        "as_of": payload["metadata"].get("as_of"),
                        "retrieved_at": payload["metadata"].get("retrieved_at"),
                        "data": payload["data"],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _build_payload(
        self,
        *,
        data: list[dict[str, Any]],
        provider: str,
        warnings: list[str],
        as_of: str | None,
        retrieved_at: str,
        retrieval_method: str,
        stale: bool,
        fallback_used: bool,
    ) -> dict[str, Any]:
        return {
            "data": data,
            "provider": provider,
            "warnings": ensure_warnings(warnings),
            "metadata": {
                "as_of": as_of,
                "retrieved_at": retrieved_at,
                "retrieval_method": retrieval_method,
                "stale": stale,
                "fallback_used": fallback_used,
            },
        }
