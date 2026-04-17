from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from tests.conftest import create_test_app


def _load_calendar_module():
    repo_root = Path(__file__).resolve().parents[4]
    src_root = repo_root / "src"
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))
    module_path = src_root / "server" / "app" / "calendar.py"
    spec = importlib.util.spec_from_file_location("calendar_route_test_module", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_economic_calendar_route_uses_free_compat_when_fmp_unavailable():
    calendar_module = _load_calendar_module()

    app = create_test_app(calendar_module.router)
    compat_client = AsyncMock()
    compat_client.get_economic_calendar = AsyncMock(
        return_value=SimpleNamespace(
            data=[
                {
                    "date": "2026-04-30 08:30:00",
                    "country": "US",
                    "event": "GDP (Advance Estimate), 1st Quarter 2026",
                    "currency": "USD",
                    "impact": "High",
                }
            ],
            provider_breakdown={"calendar": "official-us-schedules", "gdp": "bea-schedule"},
            warnings=["Economic calendar is best-effort and US-centric in free-compat mode."],
        )
    )

    with (
        patch.object(calendar_module, "FMPClient", side_effect=ValueError("missing key")),
        patch.object(calendar_module, "get_free_compat_macro_client", return_value=compat_client),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                "/api/v1/calendar/economic",
                params={"from": "2026-04-01", "to": "2026-05-05"},
            )

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["source"] == "free-compat"
    assert payload["provider_breakdown"]["calendar"] == "official-us-schedules"
    assert any("best-effort" in warning for warning in payload["warnings"])
    compat_client.get_economic_calendar.assert_awaited_once_with(
        from_date="2026-04-01",
        to_date="2026-05-05",
    )
