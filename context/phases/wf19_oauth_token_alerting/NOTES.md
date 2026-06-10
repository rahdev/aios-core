# WF19 — Schwab OAuth Token Keepalive & Failure Alerting

## Context

The Schwab refresh token expires if no successful API call occurs within 7 days. Two
mechanisms already exist to prevent silent expiry:
1. `oauth_client.py` rotates the refresh token on every successful call (lines 102-104)
2. WF17-HF2 caffeinate fix ensures setup_detector polls reliably on trading days

The gap: when OAuth fails, both callers swallow the error silently:
- `schwab_fetch_fills.py` catches `OAuthError`, prints to stderr, exits 1 — no Telegram alert
- `setup_detector.py` `fetch_latest_bars()` catches broad `Exception` (including `OAuthError`),
  prints to stderr, returns [] — daemon keeps running invisibly broken

This phase adds two layers of protection:
1. **Proactive keepalive** — `schwab_token_keepalive.py` runs as step 0 of the daily
   pipeline, forcing a token rotation Mon–Fri so the 7-day window continuously resets.
2. **Immediate alerting** — all three callers send a Telegram alert when OAuth fails so
   you know to run `python scripts/schwab_auth.py` without checking logs manually.

**WF-track phase.** No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.

---

## What to Build

### 1. `scripts/schwab_token_keepalive.py` — New standalone keepalive script

Lightweight script that forces a token refresh and Telegrams on failure. Wired into
`run_daily_pipeline.py` as step 0 so the token rotates every trading day.

```python
#!/usr/bin/env python3
"""Proactively refresh the Schwab OAuth token. Alerts via Telegram if it fails."""

import os
import sys

from dotenv import load_dotenv

load_dotenv()


def _send_telegram(text: str) -> None:
    """Send a Telegram message. Fail-open — never raises."""
    import requests
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")
    if not bot_token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
    except Exception:
        pass


def main() -> None:
    from adapters.broker.schwab.oauth_client import SchwabOAuthClient, OAuthError

    try:
        oauth = SchwabOAuthClient.from_env()
        oauth.get_access_token()  # forces refresh + rotates refresh_token in .env
        print("[token_keepalive] Schwab token OK", flush=True)
    except OAuthError as exc:
        msg = (
            f"\U0001f534 Schwab OAuth Token Expired\n"
            f"{exc}\n\n"
            f"Run: python scripts/schwab_auth.py"
        )
        print(f"[token_keepalive] ERROR: {exc}", file=sys.stderr)
        _send_telegram(msg)
        sys.exit(1)


if __name__ == "__main__":
    main()
```

### 2. `scripts/run_daily_pipeline.py` — Wire keepalive as step 0

Add before the existing step [1/N] `run_daily_update.py`:

```python
# [0/N] Token keepalive — fail-open (Telegram alerts on failure; pipeline continues)
print("[0/N] schwab_token_keepalive", flush=True)
_result = subprocess.run([sys.executable, "scripts/schwab_token_keepalive.py"])
if _result.returncode != 0:
    print("  WARNING: Token keepalive failed — check Telegram for alert.", file=sys.stderr)
# Pipeline continues regardless — fill import will also fail and alert if token is dead
```

Fail-open rationale: keepalive failure = token expired or creds missing. The Telegram
alert fires via the keepalive script. Other pipeline steps (analysis, reports) that
don't need the Schwab API should still run.

### 3. `scripts/schwab_fetch_fills.py` — Telegram alert on OAuthError

Current code (lines ~110-116):
```python
try:
    oauth = SchwabOAuthClient.from_env()
except OAuthError as exc:
    print(f"Error: {exc}")
    sys.exit(1)
```

Add a `_send_telegram_alert(text)` module-level helper (same fail-open pattern) and call
it before sys.exit(1):

```python
def _send_telegram_alert(text: str) -> None:
    """Send a Telegram alert. Fail-open — never raises."""
    import requests
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")
    if not bot_token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
    except Exception:
        pass
```

Change the OAuthError catch to:
```python
try:
    oauth = SchwabOAuthClient.from_env()
except OAuthError as exc:
    msg = (
        f"\U0001f534 Schwab OAuth Error (schwab_fetch_fills)\n"
        f"{exc}\n\n"
        f"Run: python scripts/schwab_auth.py"
    )
    print(f"Error: {exc}", file=sys.stderr)
    _send_telegram_alert(msg)
    sys.exit(1)
```

### 4. `scripts/setup_detector.py` — Distinguish OAuthError in fetch_latest_bars()

Add a module-level flag and catch `OAuthError` explicitly before the broad `except`:

```python
# Module-level: alert once per daemon lifetime, not every failed poll
_oauth_alert_sent = False
```

In `fetch_latest_bars()`:
```python
from adapters.broker.schwab.oauth_client import OAuthError  # add to top-level imports

def fetch_latest_bars(api, symbol, target_date, n=60):
    global _oauth_alert_sent
    try:
        ...
        return bars
    except OAuthError as e:
        print(f"[setup_detector] OAuth error: {e}", file=sys.stderr)
        if not _oauth_alert_sent:
            _oauth_alert_sent = True
            msg = (
                f"\U0001f534 Schwab OAuth Error (setup_detector)\n"
                f"{e}\n\n"
                f"Run: python scripts/schwab_auth.py"
            )
            _send_telegram(msg, os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", ""))
        return []
    except Exception as e:
        print(f"[setup_detector] Bar fetch error: {e}", file=sys.stderr)
        return []
```

Note: `OAuthError` is imported from `adapters/` — read-only, no changes to adapters.
Import path: `from adapters.broker.schwab.oauth_client import OAuthError`.

### 5. Tests — `tests/scripts/test_schwab_token_keepalive.py` (new file)

```python
class TestTokenKeepalive:
    def test_success_exits_zero(self, monkeypatch):
        # Patch SchwabOAuthClient.from_env + get_access_token → success
        # Assert sys.exit not called; stdout contains "token OK"

    def test_oauth_error_sends_telegram_and_exits_one(self, monkeypatch):
        # Patch from_env to raise OAuthError("token expired")
        # Patch _send_telegram to capture calls
        # Assert: _send_telegram called once, message contains "OAuth Token Expired"
        # Assert: sys.exit(1) called

    def test_missing_telegram_creds_does_not_raise(self, monkeypatch):
        # TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID not set
        # OAuthError raised → _send_telegram called → no exception propagates
```

### 6. Tests — `tests/scripts/test_setup_detector.py`

Add `TestOAuthAlertBehavior` class (after `TestDetectFailedBreakout`):

```python
class TestOAuthAlertBehavior:
    def test_oauth_error_sends_telegram_once(self, monkeypatch):
        # Patch api.get_price_history to raise OAuthError
        # Patch _send_telegram to capture calls
        # Call fetch_latest_bars twice
        # Assert _send_telegram called exactly once; message contains "OAuth"

    def test_generic_error_does_not_send_telegram(self, monkeypatch):
        # Patch api.get_price_history to raise generic ValueError
        # Assert _send_telegram not called

    def test_oauth_error_returns_empty_list(self, monkeypatch):
        # Patch OAuthError raise in get_price_history
        # Assert fetch_latest_bars returns []
```

Note: reset the `_oauth_alert_sent` module flag to False in each test setup to avoid
state leakage between tests.

### 7. Tests — `tests/scripts/test_schwab_fetch_fills.py` (new file)

```python
class TestOAuthFailureTelegram:
    def test_oauth_error_sends_telegram_before_exit(self, monkeypatch):
        # Patch SchwabOAuthClient.from_env to raise OAuthError
        # Patch _send_telegram_alert to capture calls
        # Call the script entry (or the relevant init section via importlib/subprocess)
        # Assert: Telegram called once with message containing "schwab_fetch_fills"
        # Assert: sys.exit(1) called

    def test_missing_telegram_creds_does_not_raise(self, monkeypatch):
        # TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID not set
        # OAuthError raised → _send_telegram_alert called → no exception raised
```

---

## Files to Modify / Create

- `scripts/schwab_token_keepalive.py` — **new** standalone keepalive; rotates token; Telegrams on OAuthError
- `scripts/run_daily_pipeline.py` — add step 0 (fail-open keepalive subprocess)
- `scripts/schwab_fetch_fills.py` — add `_send_telegram_alert()`; call on OAuthError before sys.exit(1)
- `scripts/setup_detector.py` — add `OAuthError` import; add `_oauth_alert_sent` flag; split OAuthError from generic except in `fetch_latest_bars()`
- `tests/scripts/test_schwab_token_keepalive.py` — **new**, 3 tests
- `tests/scripts/test_setup_detector.py` — add `TestOAuthAlertBehavior` (3 tests)
- `tests/scripts/test_schwab_fetch_fills.py` — **new**, 2 tests
- `context/project_status.md` — WF19 phase section + backlog entry
- All 5 career docs

---

## Verification

```bash
pytest tests/scripts/test_schwab_token_keepalive.py -v
pytest tests/scripts/test_setup_detector.py::TestOAuthAlertBehavior -v
pytest tests/scripts/test_schwab_fetch_fills.py -v
pytest -q  # full suite must pass

# Smoke test (no live API):
python3 -c "
import os
os.environ.setdefault('TELEGRAM_BOT_TOKEN', '')
os.environ.setdefault('TELEGRAM_CHAT_ID', '')
from adapters.broker.schwab.oauth_client import OAuthError
import scripts.setup_detector as sd
sd._oauth_alert_sent = False

class FakeApi:
    def get_price_history(self, **kw): raise OAuthError('test expired')

from datetime import date
result = sd.fetch_latest_bars(FakeApi(), 'TSLA', date.today())
assert result == [], f'Expected [] got {result}'
assert sd._oauth_alert_sent, 'Flag should be set after first OAuthError'
print('setup_detector OAuthError handling: OK')
"
```
