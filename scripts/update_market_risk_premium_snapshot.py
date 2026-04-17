"""Refresh the repository Damodaran market risk premium snapshot from live data."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.data_client.free_compat.damodaran_adapter import DamodaranAdapter  # noqa: E402


SNAPSHOT_PATH = REPO_ROOT / "data" / "market_risk_premium" / "damodaran_country_risk_premium.json"


async def _build_snapshot() -> dict:
    adapter = DamodaranAdapter()
    try:
        payload = await adapter.get_market_risk_premium()
    finally:
        await adapter.close()

    provider = payload.get("provider", "")
    if not provider.startswith("damodaran-live-"):
        raise SystemExit(
            f"Refusing to refresh snapshot from non-live provider: {provider or 'unknown'}"
        )

    metadata = payload.get("metadata", {})
    return {
        "schema_version": 1,
        "source": "damodaran",
        "provider": provider,
        "as_of": metadata.get("as_of"),
        "retrieved_at": metadata.get("retrieved_at"),
        "retrieval_method": metadata.get("retrieval_method"),
        "data": payload.get("data", []),
    }


def main() -> None:
    snapshot = asyncio.run(_build_snapshot())
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "snapshot_path": str(SNAPSHOT_PATH),
                "provider": snapshot["provider"],
                "as_of": snapshot["as_of"],
                "count": len(snapshot["data"]),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
