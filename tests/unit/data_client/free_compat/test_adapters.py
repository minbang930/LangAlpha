from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import httpx

from src.data_client.free_compat.damodaran_adapter import (
    _xlsx_quality_is_poor,
    parse_country_risk_premium_csv,
    parse_country_risk_premium_html,
)
from src.data_client.free_compat.fred_adapter import FREDAdapter, parse_fred_series_csv, parse_fred_series_observations
from src.data_client.free_compat.sec_adapter import (
    SECAdapter,
    normalize_companyfacts_statements,
    parse_revenue_by_segment_inline_xbrl,
    parse_revenue_by_segment_markdown,
)
from src.data_client.free_compat.treasury_adapter import TreasuryAdapter, parse_treasury_rates_xml


_FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "free_compat"


def test_normalize_companyfacts_statements():
    payload = json.loads((_FIXTURES / "sec_companyfacts_aapl.json").read_text(encoding="utf-8"))

    statements = normalize_companyfacts_statements(payload, period="annual", limit=5)

    income = statements["income_statement"][0]
    balance = statements["balance_sheet"][0]
    cash_flow = statements["cash_flow"][0]

    assert income["date"] == "2024-09-28"
    assert income["revenue"] == 391035000000
    assert income["grossProfitRatio"] > 0.4
    assert balance["totalAssets"] > balance["totalCurrentAssets"]
    assert cash_flow["freeCashFlow"] == 108807000000


def test_parse_revenue_by_segment_markdown_scales_millions():
    markdown = (_FIXTURES / "sec_segments_aapl.md").read_text(encoding="utf-8")

    rows = parse_revenue_by_segment_markdown(markdown, segment_type="product")

    assert rows[0]["2024"]["iPhone"] == 201183000000.0
    assert rows[0]["2024"]["Services"] == 96169000000.0


def test_parse_revenue_by_segment_inline_xbrl_scales_and_humanizes_members():
    html = """
    <xbrli:context id="c1">
      <xbrli:entity>
        <xbrli:identifier scheme="http://www.sec.gov/CIK">0000320193</xbrli:identifier>
        <xbrli:segment>
          <xbrldi:explicitMember dimension="srt:ProductOrServiceAxis">aapl:IPhoneMember</xbrldi:explicitMember>
        </xbrli:segment>
      </xbrli:entity>
      <xbrli:period>
        <xbrli:startDate>2024-09-29</xbrli:startDate>
        <xbrli:endDate>2025-09-27</xbrli:endDate>
      </xbrli:period>
    </xbrli:context>
    <xbrli:context id="c2">
      <xbrli:entity>
        <xbrli:identifier scheme="http://www.sec.gov/CIK">0000320193</xbrli:identifier>
        <xbrli:segment>
          <xbrldi:explicitMember dimension="srt:ProductOrServiceAxis">us-gaap:ServiceMember</xbrldi:explicitMember>
        </xbrli:segment>
      </xbrli:entity>
      <xbrli:period>
        <xbrli:startDate>2024-09-29</xbrli:startDate>
        <xbrli:endDate>2025-09-27</xbrli:endDate>
      </xbrli:period>
    </xbrli:context>
    <ix:nonFraction contextRef="c1" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" scale="6">201,183</ix:nonFraction>
    <ix:nonFraction contextRef="c2" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" scale="6">96,169</ix:nonFraction>
    """

    rows = parse_revenue_by_segment_inline_xbrl(html, segment_type="product")

    assert rows == [
        {
            "2025-09-27": {
                "iPhone": 201183000000.0,
                "Services": 96169000000.0,
            }
        }
    ]


def test_parse_fred_series_observations():
    payload = json.loads((_FIXTURES / "fred_gdp.json").read_text(encoding="utf-8"))

    rows = parse_fred_series_observations(payload, limit=10)

    assert rows == [
        {"date": "2024-10-01", "value": 29184.7},
        {"date": "2024-07-01", "value": 29016.2},
    ]


def test_parse_fred_series_csv_public_graph_format():
    csv_text = "observation_date,GDP\n2024-10-01,29184.7\n2024-07-01,29016.2\n"

    rows = parse_fred_series_csv(csv_text, limit=10)

    assert rows == [
        {"date": "2024-10-01", "value": 29184.7},
        {"date": "2024-07-01", "value": 29016.2},
    ]


def test_parse_treasury_rates_xml():
    xml_text = (_FIXTURES / "treasury_yield_curve.xml").read_text(encoding="utf-8")

    rows = parse_treasury_rates_xml(xml_text)

    assert rows[0]["date"] == "2025-01-30"
    assert rows[0]["month1"] == 4.3
    assert rows[0]["year10"] == 4.51
    assert rows[1]["date"] == "2025-01-29"


def test_parse_country_risk_premium_csv():
    csv_text = (_FIXTURES / "damodaran_country_risk.csv").read_text(encoding="utf-8")

    rows = parse_country_risk_premium_csv(csv_text)

    assert rows[0]["country"] == "Brazil"
    assert rows[-1]["country"] == "United States"
    assert rows[-1]["totalEquityRiskPremium"] == 4.33


def test_parse_country_risk_premium_html_extracts_values_and_as_of():
    html = """
    <html>
      <body>
        <p><em>Last updated: January 5, 2026</em></p>
        <table><tr><td>ignore</td></tr></table>
        <table>
          <tr>
            <td>Country</td>
            <td>Moody's rating</td>
            <td>Adj. Default Spread</td>
            <td>Country Risk Premium</td>
            <td>Equity Risk Premium</td>
            <td>Corporate Tax Rate</td>
            <td>Sovereign CDS</td>
            <td>ERP based on sovereign CDSS</td>
          </tr>
          <tr>
            <td>Brazil</td>
            <td>Ba1</td>
            <td>2.13%</td>
            <td>3.24%</td>
            <td>7.47%</td>
            <td>34.00%</td>
            <td>2.21%</td>
            <td>7.59%</td>
          </tr>
        </table>
      </body>
    </html>
    """

    rows, as_of = parse_country_risk_premium_html(html)

    assert as_of == "2026-01-05"
    assert rows == [
        {
            "country": "Brazil",
            "rating": "Ba1",
            "defaultSpread": 2.13,
            "countryRiskPremium": 3.24,
            "totalEquityRiskPremium": 7.47,
            "taxRate": 34.0,
            "sovereignCds": 2.21,
            "cdsTotalEquityRiskPremium": 7.59,
        }
    ]


def test_xlsx_quality_gate_rejects_malformed_rows():
    assert _xlsx_quality_is_poor(
        [
            {"country": "Brazil", "region": "Central and South America", "rating": "Ba1"},
            {"country": "Algeria", "region": "67", "rating": "0.1134273794076581"},
        ]
    )


@pytest.mark.asyncio
async def test_sec_lookup_cik_uses_sec_www_tickers_url():
    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"0": {"ticker": "AAPL", "cik_str": 320193}}

    class _Client:
        def __init__(self):
            self.requested_urls = []
            self.is_closed = False

        async def get(self, url, headers=None):
            self.requested_urls.append((url, headers))
            return _Response()

        async def aclose(self):
            self.is_closed = True

    client = _Client()
    adapter = SECAdapter(http_client=client)  # type: ignore[arg-type]

    cik = await adapter._lookup_cik("AAPL")

    assert cik == "0000320193"
    assert client.requested_urls[0][0] == "https://www.sec.gov/files/company_tickers.json"


@pytest.mark.asyncio
async def test_sec_get_revenue_by_segment_prefers_inline_xbrl():
    html = """
    <xbrli:context id="c1">
      <xbrli:entity>
        <xbrli:identifier scheme="http://www.sec.gov/CIK">0000320193</xbrli:identifier>
        <xbrli:segment>
          <xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">aapl:AmericasSegmentMember</xbrldi:explicitMember>
        </xbrli:segment>
      </xbrli:entity>
      <xbrli:period>
        <xbrli:startDate>2024-09-29</xbrli:startDate>
        <xbrli:endDate>2025-09-27</xbrli:endDate>
      </xbrli:period>
    </xbrli:context>
    <ix:nonFraction contextRef="c1" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" scale="6">167,045</ix:nonFraction>
    """

    adapter = SECAdapter(filing_loader=lambda _symbol: asyncio.sleep(0, result=html))

    result = await adapter.get_revenue_by_segment_result("AAPL", segment_type="geography")

    assert result["provider"] == "sec-inline-xbrl"
    assert result["warnings"] == []
    assert result["data"] == [{"2025-09-27": {"Americas": 167045000000.0}}]


@pytest.mark.asyncio
async def test_sec_get_revenue_by_segment_returns_warning_on_http_error():
    async def _raiser(_symbol: str) -> str | None:
        request = httpx.Request("GET", "https://www.sec.gov/files/company_tickers.json")
        response = httpx.Response(403, request=request)
        raise httpx.HTTPStatusError("forbidden", request=request, response=response)

    adapter = SECAdapter(filing_loader=_raiser)

    result = await adapter.get_revenue_by_segment_result("AAPL", segment_type="product")

    assert result["data"] == []
    assert result["provider"] is None
    assert any("HTTPStatusError" in warning for warning in result["warnings"])
    assert any("content was unavailable" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_fred_adapter_maps_unemployment_alias_to_unrate():
    class _Response:
        text = "observation_date,UNRATE\n2025-01-01,4.0\n"

        def raise_for_status(self):
            return None

    class _Client:
        def __init__(self):
            self.calls = []
            self.is_closed = False

        async def get(self, url, params=None):
            self.calls.append((url, params))
            return _Response()

        async def aclose(self):
            self.is_closed = True

    client = _Client()
    adapter = FREDAdapter(http_client=client)  # type: ignore[arg-type]

    rows = await adapter.get_indicator("unemployment", limit=5)

    assert rows == [{"date": "2025-01-01", "value": 4.0}]
    assert client.calls[0][1] == {"id": "UNRATE"}


@pytest.mark.asyncio
async def test_treasury_adapter_uses_live_dataset_name():
    xml_text = (_FIXTURES / "treasury_yield_curve.xml").read_text(encoding="utf-8")

    class _Response:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            return None

    class _Client:
        def __init__(self):
            self.calls = []
            self.is_closed = False

        async def get(self, url, params=None, headers=None):
            self.calls.append((url, params, headers))
            return _Response(xml_text)

        async def aclose(self):
            self.is_closed = True

    client = _Client()
    adapter = TreasuryAdapter(http_client=client)  # type: ignore[arg-type]

    rows = await adapter.get_rates(from_date="2025-01-01", to_date="2025-01-31")

    assert rows[0]["date"] == "2025-01-30"
    assert client.calls[0][1] == {
        "data": "daily_treasury_yield_curve",
        "field_tdr_date_value": "2025",
    }
