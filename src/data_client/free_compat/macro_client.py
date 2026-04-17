"""Macro orchestration for the free-compat path."""

from __future__ import annotations

from .damodaran_adapter import DamodaranAdapter
from .financial_source import YahooCompatGateway
from .fred_adapter import FREDAdapter
from .schemas import CompatResult
from .treasury_adapter import TreasuryAdapter


class FreeCompatMacroClient:
    """Orchestrates free macro providers behind a uniform compat envelope."""

    def __init__(
        self,
        *,
        fred_adapter: FREDAdapter | None = None,
        treasury_adapter: TreasuryAdapter | None = None,
        damodaran_adapter: DamodaranAdapter | None = None,
        yahoo_gateway: YahooCompatGateway | None = None,
    ) -> None:
        self._fred = fred_adapter or FREDAdapter()
        self._treasury = treasury_adapter or TreasuryAdapter()
        self._damodaran = damodaran_adapter or DamodaranAdapter()
        self._yahoo = yahoo_gateway or YahooCompatGateway()

    async def get_economic_indicator(self, name: str, limit: int = 50) -> CompatResult:
        data = await self._fred.get_indicator(name, limit=limit)
        warnings = [] if data else [
            f"FRED series '{name}' returned no observations in free-compat mode."
        ]
        return CompatResult(
            data=data,
            provider_breakdown={"series": "fred"},
            warnings=warnings,
        )

    async def get_economic_calendar(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> CompatResult:
        return CompatResult(
            data=[],
            provider_breakdown={"calendar": "free-compat"},
            warnings=[
                "Economic calendar is currently best-effort and US-centric in free-compat mode; no complete free source is wired yet.",
            ],
        )

    async def get_treasury_rates(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> CompatResult:
        data = await self._treasury.get_rates(from_date=from_date, to_date=to_date)
        warnings = [] if data else ["Treasury XML feed returned no rates in free-compat mode."]
        return CompatResult(
            data=data,
            provider_breakdown={"yield_curve": "treasury"},
            warnings=warnings,
        )

    async def get_market_risk_premium(self) -> CompatResult:
        try:
            data = await self._damodaran.get_market_risk_premium()
            warnings = [] if data else [
                "Damodaran country risk premium data was unavailable in free-compat mode."
            ]
        except Exception as exc:  # noqa: BLE001
            data = []
            warnings = [
                "Damodaran country risk premium data was unavailable in free-compat mode.",
                f"Damodaran live fetch failed: {exc.__class__.__name__}.",
            ]
        return CompatResult(
            data=data,
            provider_breakdown={"equity_risk_premium": "damodaran"},
            warnings=warnings,
        )

    async def get_earnings_calendar(
        self,
        from_date: str,
        to_date: str,
    ) -> CompatResult:
        data = await self._yahoo.get_earnings_calendar(from_date, to_date)
        warnings = [] if data else [
            "Yahoo earnings calendar returned no rows for the requested range in free-compat mode."
        ]
        return CompatResult(
            data=data,
            provider_breakdown={"calendar": "yfinance"},
            warnings=warnings,
        )

    async def close(self) -> None:
        await self._fred.close()
        await self._treasury.close()
        await self._damodaran.close()
