from __future__ import annotations

import json
from pathlib import Path

from src.data_client.free_compat.damodaran_adapter import parse_country_risk_premium_csv
from src.data_client.free_compat.fred_adapter import parse_fred_series_observations
from src.data_client.free_compat.sec_adapter import (
    normalize_companyfacts_statements,
    parse_revenue_by_segment_markdown,
)
from src.data_client.free_compat.treasury_adapter import parse_treasury_rates_xml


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


def test_parse_fred_series_observations():
    payload = json.loads((_FIXTURES / "fred_gdp.json").read_text(encoding="utf-8"))

    rows = parse_fred_series_observations(payload, limit=10)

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
