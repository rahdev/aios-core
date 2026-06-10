#!/usr/bin/env python3
"""One-time Schwab OAuth 2.0 authorization code setup.

Run this once to exchange an authorization code for your initial tokens.
After this, token refresh is automatic on every pipeline run.

Prerequisites (add to .env before running):
    SCHWAB_CLIENT_ID=<App key from developer.schwab.com>
    SCHWAB_CLIENT_SECRET=<App secret from developer.schwab.com>

Usage:
    source .venv/bin/activate
    python scripts/schwab_auth.py
"""

import os
import sys
import urllib.parse
from datetime import datetime
from pathlib import Path


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[schwab_auth] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

# Allow running from repo root without install
sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv()

from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient

REDIRECT_URI = "https://127.0.0.1"
AUTH_URL_BASE = "https://api.schwabapi.com/v1/oauth/authorize"


def main() -> None:
    client_id = os.getenv("SCHWAB_CLIENT_ID")
    client_secret = os.getenv("SCHWAB_CLIENT_SECRET")

    if not client_id or not client_secret:
        _log(
            "Error: SCHWAB_CLIENT_ID and SCHWAB_CLIENT_SECRET must be set in .env\n"
            "Get these from developer.schwab.com after registering your app.",
            error=True,
        )
        sys.exit(1)

    # Build authorization URL
    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
        }
    )
    auth_url = f"{AUTH_URL_BASE}?{params}"

    _log("=" * 60)
    _log("Schwab OAuth Setup")
    _log("=" * 60)
    _log("Step 1: Open this URL in your browser:")
    _log(f"  {auth_url}")
    _log("Step 2: Log in and authorize the app.")
    _log("Step 3: You will be redirected to https://127.0.0.1")
    _log("        (the page will not load — that's expected).")
    _log("        Copy the full redirect URL from your browser address bar.")
    redirect_url = input("Paste the full redirect URL here: ").strip()

    # Extract auth code from redirect URL
    parsed = urllib.parse.urlparse(redirect_url)
    query = urllib.parse.parse_qs(parsed.query)
    auth_code_list = query.get("code")
    if not auth_code_list:
        _log("Error: No 'code' parameter found in the redirect URL.", error=True)
        _log(f"  Received: {redirect_url}", error=True)
        sys.exit(1)

    auth_code = urllib.parse.unquote(auth_code_list[0])

    # Exchange auth code for tokens
    _log("Exchanging authorization code for tokens...")
    try:
        client = SchwabOAuthClient(
            client_id=client_id,
            client_secret=client_secret,
            refresh_token="",  # not needed for exchange
        )
        tokens = client.exchange_auth_code(auth_code=auth_code, redirect_uri=REDIRECT_URI)
    except OAuthError as exc:
        _log(f"Error: {exc}", error=True)
        sys.exit(1)

    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        _log(f"Error: No refresh_token in response: {tokens}", error=True)
        sys.exit(1)

    _log("=" * 60)
    _log("SUCCESS — add this to your .env file:")
    _log("=" * 60)
    print(f"SCHWAB_REFRESH_TOKEN={refresh_token}")
    _log("After adding to .env, the pipeline will refresh tokens automatically.")
    _log("Re-run this script only if your refresh_token expires (after 7 days of non-use).")


if __name__ == "__main__":
    main()
