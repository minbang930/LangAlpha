# Free-Compat Data Path

## Architecture

When `FMP_API_KEY` is present, LangAlpha keeps the existing FMP-backed behavior unchanged.

When `FMP_API_KEY` is absent, the new internal `free-compat` path is used for the fundamentals and macro MCP servers, and as a stock OHLCV fallback in the price-data MCP server.

Core pieces:

- `src/data_client/free_compat/client.py`
  Orchestrates fundamentals responses by combining SEC-normalized statements, Yahoo-backed market/company data, and local computations.
- `src/data_client/free_compat/financial_source.py`
  Implements the financial data protocol on top of existing Yahoo adapters plus SEC enrichment.
- `src/data_client/free_compat/macro_client.py`
  Orchestrates macro responses via FRED, Treasury, Damodaran, and Yahoo.
- `src/data_client/free_compat/sec_adapter.py`
  Normalizes SEC Company Facts data into LangAlpha-compatible statement shapes and parses revenue-by-segment on a best-effort basis.
- `src/data_client/free_compat/metrics.py`, `growth.py`, `valuation.py`, `technicals.py`
  Compute key metrics, ratios, growth, enterprise value, and technical indicators locally.
- `src/data_client/free_compat/cache.py`
  Provides async TTL caching, optional disk persistence, and single-flight deduplication to avoid duplicate upstream fetches.

The MCP response contract is preserved as closely as possible. Free-compat responses add only:

- `source: "free-compat"`
- `provider_breakdown: {...}`
- `warnings: [...]`

Unsupported or partial fields return `[]` or `null` with warnings instead of hard failures unless the whole tool is impossible.

## Source Mapping

### Fundamentals

- Company profile, quotes, analyst targets, analyst ratings, earnings history, search/screener, sector performance, earnings calendar:
  Yahoo-backed, reusing existing yfinance logic where possible.
- Financial statements:
  SEC Company Facts first for normalized income statement, balance sheet, and cash flow.
- Financial statements fallback:
  Yahoo statements when SEC normalization is unavailable or incomplete.
- Revenue by segment:
  Best-effort SEC filing markdown parsing for US issuers, with warnings when partial.
- Key metrics and financial ratios:
  Computed locally from statements and market data.
- Growth metrics:
  Computed locally from normalized statement history.
- Enterprise value and market-based valuation fields:
  Computed locally from market cap, debt, cash, and share data.
- Technical indicators:
  Computed locally from Yahoo OHLCV history.
- Insider trades, dividends/splits, shares float, key executives:
  Best-effort free-source path with warnings for partial coverage.

### Macro

- Economic indicators:
  FRED, using a configurable indicator-to-series map.
- Treasury rates:
  US Treasury XML feed.
- Market risk premium:
  Damodaran country risk premium dataset with layered fallback:
  live XLSX, live HTML export, manual snapshot override, repo snapshot, then last-known-good cache.
- Earnings calendar:
  Yahoo-backed.
- Economic calendar:
  Best-effort, currently US-centric and intentionally warning-heavy because free coverage is incomplete.

### Price Data

- `1s` data and short-data behavior:
  Unchanged, still ginlix-only.
- Stock OHLCV fallback without FMP:
  Yahoo-backed via existing market data adapters.
- Non-stock OHLCV fallback without FMP:
  Returns a clear error and warning when a reliable free fallback is not available.

## Known Limitations

- DCF outputs are not yet modeled in free-compat mode. The valuation endpoint returns enterprise value and market-based fields, while `current_dcf` and `historical_dcf` are empty arrays with warnings.
- Revenue by segment is best-effort and currently strongest for US issuers with parseable SEC filings.
- Economic calendar coverage is partial and US-centric.
- Executive compensation and float share fields may be partial depending on free-source availability.
- Non-stock OHLCV fallback remains limited when FMP is unavailable.

## Environment Variables

- `FMP_API_KEY`
  Keeps the original FMP path enabled. If present, existing FMP behavior is preserved.
- `FRED_API_KEY`
  Optional API key for FRED requests. Public CSV fallback is used where possible when absent.
- `FREE_COMPAT_CACHE_DIR`
  Optional directory for persisted free-compat cache entries.
- `FREE_COMPAT_USER_AGENT`
  Custom User-Agent for SEC, Treasury, and FRED requests. Recommended for polite upstream access and clearer identification.
- `FREE_COMPAT_MARKET_RISK_PREMIUM_SNAPSHOT`
  Optional path to a manual country-risk-premium snapshot JSON file used when live Damodaran fetches fail.

## Running Without FMP

1. Leave `FMP_API_KEY` unset.
2. Optionally set:
   - `FRED_API_KEY`
   - `FREE_COMPAT_CACHE_DIR`
   - `FREE_COMPAT_USER_AGENT`
3. Start the existing LangAlpha services and MCP servers as usual.
4. Fundamentals and macro MCP tools will automatically switch to `free-compat`.
5. Price-data MCP tools will keep ginlix-first behavior for supported paths and use Yahoo-backed stock fallback where appropriate.

## Current Partial Areas

- DCF outputs remain intentionally unimplemented in free-compat mode.
- Economic calendar is best-effort only, currently using official US release schedules from BEA and BLS.
- Some executive, float, and insider fields can be partial depending on source quality.

## Market Risk Premium Snapshot

- Canonical snapshot path:
  `data/market_risk_premium/damodaran_country_risk_premium.json`
- Refresh command:
  `python scripts/update_market_risk_premium_snapshot.py`
- Snapshot responses surface freshness metadata including:
  `as_of`, `retrieved_at`, `retrieval_method`, `stale`, and `fallback_used`
