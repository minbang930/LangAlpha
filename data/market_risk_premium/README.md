# Market Risk Premium Snapshot

This directory contains the canonical free-compat fallback snapshot for Damodaran country risk premium data.

- File: `damodaran_country_risk_premium.json`
- Source: Damodaran live dataset
- Update command:

```powershell
python scripts/update_market_risk_premium_snapshot.py
```

The runtime fallback order is:

1. Damodaran live XLSX
2. Damodaran live HTML export
3. Manual snapshot override via `FREE_COMPAT_MARKET_RISK_PREMIUM_SNAPSHOT`
4. Repository snapshot in this directory
5. Last-known-good cache in `FREE_COMPAT_CACHE_DIR`

Snapshot payloads include:

- `schema_version`
- `source`
- `provider`
- `as_of`
- `retrieved_at`
- `retrieval_method`
- `data`
