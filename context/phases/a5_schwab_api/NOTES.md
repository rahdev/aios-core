# Phase A5 — Schwab API / TOS Pull

## Objective

Replace manual TOS CSV export with Schwab Developer API to eliminate the last
daily manual step in the pipeline. Add intraday 1-min OHLCV bar data fetch for
future A6 setup classification.

User confirmed: Schwab developer account already exists.

---

## Decisions

- Keep TOS CSV adapter unchanged (CSV path remains as fallback)
- fill_id for API fills: `schwab_<activityId>` prefix (collision-free with SHA-256 CSV ids)
- Options fills: imported into fills_clean, FIFO derivation still skips (stock_only=True)
- Bar data: saved to `artifacts/market_data/YYYY-MM-DD/<SYMBOL>_1min.json` for deterministic replay
- Credentials: OAuth tokens in `.env` only, never committed
- One-time browser auth required for initial setup; subsequent runs use refresh_token

---

## Schwab API Reference

- Base URL: `https://api.schwabapi.com`
- Auth: OAuth 2.0 authorization code flow
- Token endpoint: `POST /v1/oauth/token`
- Transactions: `GET /trader/v1/accounts/{accountHash}/transactions`
- Price history: `GET /marketdata/v1/{symbol_id}/pricehistory`
- Rate limit: ~120 req/min
- access_token TTL: 30 min; refresh_token TTL: 7 days (auto-refreshed on each run)

Transaction object fields (relevant subset):
```json
{
  "activityId": 12345678,
  "time": "2026-03-31T14:37:33+0000",
  "type": "TRADE",
  "netAmount": -37817.00,
  "transferItems": [{
    "instrument": { "symbol": "TSLA", "assetType": "EQUITY" },
    "amount": 100,
    "price": 378.17,
    "positionEffect": "OPENING",
    "cost": 37817.00
  }],
  "fees": { "commission": 0.65, "regFee": 0.01 }
}
```

---

## Files to Create

### `adapters/broker/schwab/__init__.py`
Empty package marker.

### `adapters/broker/schwab/oauth_client.py`

```python
class SchwabOAuthClient:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str): ...
    
    @classmethod
    def from_env(cls) -> "SchwabOAuthClient":
        # Reads: SCHWAB_CLIENT_ID, SCHWAB_CLIENT_SECRET, SCHWAB_REFRESH_TOKEN
        # Raises OAuthError if any missing
        ...
    
    def get_access_token(self) -> str:
        # POST /v1/oauth/token with grant_type=refresh_token
        # Caches token until expiry (expires_in seconds)
        # Raises OAuthError if refresh fails
        ...
    
    def exchange_auth_code(self, auth_code: str, redirect_uri: str) -> dict:
        # One-time: exchange authorization code for initial tokens
        # Returns {"access_token": ..., "refresh_token": ..., "expires_in": ...}
        ...
```

### `adapters/broker/schwab/api_client.py`

```python
class SchwabApiClient:
    BASE_URL = "https://api.schwabapi.com"
    
    def __init__(self, oauth_client: SchwabOAuthClient): ...
    
    def get_account_hash(self) -> str:
        # GET /trader/v1/accounts
        # Return first account's hashValue
        ...
    
    def get_transactions(
        self,
        account_hash: str,
        start_date: date,
        end_date: date,
        types: str = "TRADE",
    ) -> list[dict]:
        # GET /trader/v1/accounts/{accountHash}/transactions
        # Handles pagination. Returns raw transaction dicts.
        ...
    
    def get_price_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        frequency_type: str = "minute",
        frequency: int = 1,
    ) -> dict:
        # GET /marketdata/v1/{symbol_id}/pricehistory
        # Returns raw dict with candles list
        ...
```

### `adapters/broker/schwab/transaction_mapper.py`

```python
def map_schwab_transaction_to_fill(txn: dict, account: str) -> Fill | None:
    """Map Schwab transaction dict to Fill. Returns None for non-TRADE types.
    
    fill_id = f"schwab_{txn['activityId']}"
    
    Side derivation:
    - positionEffect "OPENING" + netAmount negative → BUY (long entry)
    - positionEffect "OPENING" + netAmount positive → SELL (short entry)  
    - positionEffect "CLOSING" + netAmount positive → SELL (long exit)
    - positionEffect "CLOSING" + netAmount negative → BUY (short exit)
    
    Raises MappingError for required missing fields.
    """
    ...

def parse_schwab_timestamp(iso_str: str) -> datetime:
    """Parse Schwab ISO 8601 timestamp to UTC-aware datetime.
    e.g. "2026-03-31T14:37:33+0000" → datetime(2026,3,31,14,37,33,tzinfo=utc)
    """
    ...
```

---

## Files to Create (Scripts)

### `scripts/schwab_auth.py`

One-time OAuth setup CLI:
1. Print authorization URL: `https://api.schwabapi.com/v1/oauth/authorize?...`
2. Prompt user to paste redirect URL after browser auth
3. Extract auth code from redirect URL query params
4. Call `oauth_client.exchange_auth_code()` to get tokens
5. Print: `Add to .env: SCHWAB_REFRESH_TOKEN=<value>`

### `scripts/schwab_fetch_fills.py`

```
Usage:
    python scripts/schwab_fetch_fills.py
    python scripts/schwab_fetch_fills.py --date 2026-03-31
    python scripts/schwab_fetch_fills.py --since 2026-03-01
    python scripts/schwab_fetch_fills.py --date 2026-03-31 --dry-run
```

Steps:
1. Load `SchwabOAuthClient.from_env()`
2. Determine date range (default: yesterday)
3. `api_client.get_transactions(account_hash, start, end)`
4. Map each transaction via `transaction_mapper.map_schwab_transaction_to_fill()`
5. Skip None returns (non-TRADE transactions)
6. If --dry-run: print fills, exit without importing
7. Call `import_to_excel.import_fills_from_objects(fills, ...)`
8. Print: `Fills added: X  Skipped: Y`

### `scripts/schwab_fetch_bars.py`

```
Usage:
    python scripts/schwab_fetch_bars.py --date 2026-03-31
```

Steps:
1. Read `trades_derived` sheet for --date to get traded symbols
2. For each symbol: `api_client.get_price_history(symbol, date, date, frequency=1)`
3. Save to `artifacts/market_data/YYYY-MM-DD/<SYMBOL>_1min.json`
4. Print: `Saved: artifacts/market_data/2026-03-31/TSLA_1min.json`

### `config/schwab_config.template.json`

```json
{
  "_comment": "Copy relevant keys to .env — never commit values",
  "required_env_vars": {
    "SCHWAB_CLIENT_ID": "App key from developer.schwab.com",
    "SCHWAB_CLIENT_SECRET": "App secret from developer.schwab.com",
    "SCHWAB_REFRESH_TOKEN": "From schwab_auth.py one-time setup",
    "SCHWAB_ACCOUNT_NUMBER": "Your account number (used to find accountHash)"
  },
  "setup_steps": [
    "1. Register app at developer.schwab.com",
    "2. Set callback URL to https://127.0.0.1",
    "3. Copy client_id + client_secret to .env",
    "4. Run: python scripts/schwab_auth.py",
    "5. Copy printed SCHWAB_REFRESH_TOKEN to .env"
  ]
}
```

---

## Files to Modify

### `adapters/broker/tos/import_to_excel.py`

Add new entry point alongside existing `import_fills()`:

```python
def import_fills_from_objects(
    fills: list[Fill],
    template_path: Path,
    output_path: Path,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Import pre-built Fill objects into journal Excel.
    Same idempotent dedup logic as import_fills() — skips CSV parsing step.
    Returns (added, skipped).
    """
```

Implementation: reuse the existing dedup, write, and save logic inside `import_fills()`.
Extract shared logic into a private `_import_fill_objects(ws, fills, existing_ids, existing_content) -> tuple[int,int]`
helper that both `import_fills()` and `import_fills_from_objects()` call.

### `scripts/run_daily_update.py`

Update step 1 to call Schwab API path when credentials available:

```python
import os

if os.getenv("SCHWAB_CLIENT_ID"):
    # Schwab API path
    run_step("python scripts/schwab_fetch_fills.py")
else:
    # CSV fallback
    print("Warning: SCHWAB_CLIENT_ID not set — falling back to CSV import")
    run_step(f"python scripts/extract_trade_history.py --raw {raw_path}")
    run_step(f"python scripts/journal_import.py ...")

run_step("python scripts/journal_derive_trades.py")
```

---

## Tests to Write

### `tests/adapters/broker/schwab/__init__.py`
Empty.

### `tests/adapters/broker/schwab/test_transaction_mapper.py`

Follow `test_fill_mapper.py` style: `_make_txn(**overrides)` helper returns dict.

Tests:
1. `test_equity_buy_maps_correctly` — OPENING + negative netAmount → BUY, correct fields
2. `test_equity_sell_maps_correctly` — CLOSING + positive netAmount → SELL
3. `test_fill_id_uses_schwab_prefix` — fill_id == f"schwab_{activityId}"
4. `test_timestamp_parsed_as_utc` — ISO 8601 string → UTC datetime
5. `test_non_trade_transaction_returns_none` — type=DIVIDEND → None
6. `test_commission_captured` — fees.commission → fill.commission as Decimal
7. `test_options_fill_mapped` — assetType=OPTION → Fill returned (not None)
8. `test_missing_activity_id_raises` — MappingError

### `tests/adapters/broker/schwab/test_oauth_client.py`

Use `unittest.mock.patch` to mock `requests.post`. No real API calls.

Tests:
1. `test_get_access_token_calls_refresh_endpoint` — POST called with correct params
2. `test_token_cached_until_expiry` — second call within TTL does not re-POST
3. `test_missing_env_var_raises` — OAuthError when SCHWAB_CLIENT_ID missing

---

## Commit Plan

1. `chore(a5): add backlog and renumber phases in project_status.md`
2. `feat(a5): add Schwab OAuth client and API client`
3. `feat(a5): add Schwab transaction mapper (API JSON → Fill objects)`
4. `feat(a5): add schwab_fetch_fills.py and schwab_fetch_bars.py`
5. `feat(a5): add schwab_auth.py and config template`
6. `feat(a5): add import_fills_from_objects() to import_to_excel`
7. `feat(a5): update run_daily_update.py with Schwab path and CSV fallback`
8. `test(a5): add transaction mapper and OAuth client tests`

---

## Verification

```bash
# Tests pass
pytest -v tests/adapters/broker/schwab/
pytest -q

# Dry run (no import)
python scripts/schwab_fetch_fills.py --date 2026-03-31 --dry-run

# Real fetch
python scripts/schwab_fetch_fills.py --date 2026-03-31

# Bar data
python scripts/schwab_fetch_bars.py --date 2026-03-31
ls artifacts/market_data/2026-03-31/

# Full pipeline
python scripts/run_daily_update.py

# CSV fallback
unset SCHWAB_CLIENT_ID
python scripts/run_daily_update.py --raw data/input/raw_export.csv
```
