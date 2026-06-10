#!/usr/bin/env python3
"""Proactively refresh the Schwab OAuth token. Alerts via Telegram if it fails."""

import os
import sys
from datetime import datetime
from pathlib import Path


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[schwab_token_keepalive] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()

from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient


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
    try:
        oauth = SchwabOAuthClient.from_env()
        oauth.get_access_token()  # forces refresh + rotates refresh_token in .env
        _log("Schwab token OK")
    except OAuthError as exc:
        msg = (
            f"\U0001f534 Schwab OAuth Token Expired\n"
            f"{exc}\n\n"
            f"Run: python scripts/schwab_auth.py"
        )
        _log(f"ERROR: {exc}", error=True)
        _send_telegram(msg)
        sys.exit(1)


if __name__ == "__main__":
    main()
