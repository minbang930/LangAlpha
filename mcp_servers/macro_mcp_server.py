#!/usr/bin/env python3
"""Macro MCP Server.

Provides macro-economic data, treasury rates, risk premium, and event calendars via MCP.
Designed for DCF/WACC calculations, catalyst tracking, and morning note generation.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from src.data_client.fmp import close_fmp_client, get_fmp_client
from src.data_client.free_compat import (
    close_free_compat_macro_client,
    get_free_compat_macro_client,
)
from src.data_client.free_compat.schemas import CompatResult


def _fmp_available() -> bool:
    return bool(os.getenv("FMP_API_KEY"))


@asynccontextmanager
async def _lifespan(app):
    try:
        yield
    finally:
        await close_free_compat_macro_client()
        await close_fmp_client()


def _compat_response(
    compat: CompatResult,
    *,
    data_type: str,
    data: Any | None = None,
    **extra: Any,
) -> dict[str, Any]:
    payload = data if data is not None else compat.data
    return {
        "data_type": data_type,
        **extra,
        "count": len(payload) if isinstance(payload, list) else 0,
        "data": payload,
        "source": "free-compat",
        "provider_breakdown": compat.provider_breakdown,
        "warnings": compat.warnings,
        **compat.metadata,
    }


mcp = FastMCP("MacroMCP", lifespan=_lifespan)


@mcp.tool()
async def get_economic_indicator(name: str, limit: int = 50) -> dict:
    """Fetch economic indicator time series data."""
    if _fmp_available():
        try:
            client = await get_fmp_client()
        except Exception as e:  # noqa: BLE001
            return {"error": f"Failed to initialize FMP client: {e}", "indicator": name}

        try:
            data = await client.get_economic_indicators(name, limit=limit)
            return {
                "data_type": "economic_indicator",
                "indicator": name,
                "count": len(data) if data else 0,
                "data": data or [],
                "source": "fmp",
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e), "indicator": name}

    try:
        client = await get_free_compat_macro_client()
        compat = await client.get_economic_indicator(name, limit=limit)
        return _compat_response(
            compat,
            data_type="economic_indicator",
            indicator=name,
        )
    except Exception as e:  # noqa: BLE001
        return {"error": str(e), "indicator": name}


@mcp.tool()
async def get_economic_calendar(
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
) -> dict:
    """Fetch upcoming economic events with prior, estimate, and actual values."""
    if _fmp_available():
        try:
            client = await get_fmp_client()
        except Exception as e:  # noqa: BLE001
            return {"error": f"Failed to initialize FMP client: {e}"}

        try:
            data = await client.get_economic_calendar(from_date=from_date, to_date=to_date)
            return {
                "data_type": "economic_calendar",
                "from_date": from_date,
                "to_date": to_date,
                "count": len(data) if data else 0,
                "data": data or [],
                "source": "fmp",
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    try:
        client = await get_free_compat_macro_client()
        compat = await client.get_economic_calendar(from_date=from_date, to_date=to_date)
        return _compat_response(
            compat,
            data_type="economic_calendar",
            from_date=from_date,
            to_date=to_date,
        )
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@mcp.tool()
async def get_treasury_rates(
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
) -> dict:
    """Fetch treasury rates across the full yield curve (1M to 30Y)."""
    if _fmp_available():
        try:
            client = await get_fmp_client()
        except Exception as e:  # noqa: BLE001
            return {"error": f"Failed to initialize FMP client: {e}"}

        try:
            data = await client.get_treasury_rates(from_date=from_date, to_date=to_date)
            return {
                "data_type": "treasury_rates",
                "from_date": from_date,
                "to_date": to_date,
                "count": len(data) if data else 0,
                "data": data or [],
                "source": "fmp",
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    try:
        client = await get_free_compat_macro_client()
        compat = await client.get_treasury_rates(from_date=from_date, to_date=to_date)
        return _compat_response(
            compat,
            data_type="treasury_rates",
            from_date=from_date,
            to_date=to_date,
        )
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@mcp.tool()
async def get_market_risk_premium() -> dict:
    """Fetch market risk premium by country for CAPM/WACC calculations."""
    if _fmp_available():
        try:
            client = await get_fmp_client()
        except Exception as e:  # noqa: BLE001
            return {"error": f"Failed to initialize FMP client: {e}"}

        try:
            data = await client.get_market_risk_premium()
            return {
                "data_type": "market_risk_premium",
                "count": len(data) if data else 0,
                "data": data or [],
                "source": "fmp",
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    try:
        client = await get_free_compat_macro_client()
        compat = await client.get_market_risk_premium()
        return _compat_response(compat, data_type="market_risk_premium")
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@mcp.tool()
async def get_earnings_calendar(from_date: str, to_date: str) -> dict:
    """Fetch earnings calendar for all companies reporting in a date range."""
    if _fmp_available():
        try:
            client = await get_fmp_client()
        except Exception as e:  # noqa: BLE001
            return {"error": f"Failed to initialize FMP client: {e}"}

        try:
            data = await client.get_earnings_calendar_by_date(from_date=from_date, to_date=to_date)
            return {
                "data_type": "earnings_calendar",
                "from_date": from_date,
                "to_date": to_date,
                "count": len(data) if data else 0,
                "data": data or [],
                "source": "fmp",
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    try:
        client = await get_free_compat_macro_client()
        compat = await client.get_earnings_calendar(from_date=from_date, to_date=to_date)
        return _compat_response(
            compat,
            data_type="earnings_calendar",
            from_date=from_date,
            to_date=to_date,
        )
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


if __name__ == "__main__":
    mcp.run()
