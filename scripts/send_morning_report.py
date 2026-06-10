#!/usr/bin/env python3
"""Send today's morning report to Telegram.

Reads artifacts/morning_reports/YYYY-MM-DD.txt (today's date).
Sends to TELEGRAM_CHAT_ID via TELEGRAM_BOT_TOKEN.

Exits 0 on success, 1 on any error (logged to stderr for launchd).
"""
import datetime
import os
import sys
from pathlib import Path

try:
    import requests
    from dotenv import load_dotenv
except ImportError as e:
    print(
        f"Missing dependency: {e}. Run: pip install requests python-dotenv",
        file=sys.stderr,
    )
    sys.exit(1)

REPO = Path(__file__).parent.parent


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    line = f"[morning_report] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def main() -> None:
    load_dotenv(REPO / ".env")

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not bot_token or not chat_id:
        _log("Error: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set in .env", error=True)
        sys.exit(1)

    today = datetime.date.today().isoformat()
    report_path = REPO / f"artifacts/morning_reports/{today}.txt"

    if not report_path.exists():
        _log(f"No morning report found for {today}: {report_path}", error=True)
        sys.exit(1)

    text = report_path.read_text().strip()
    if not text:
        _log(f"Morning report for {today} is empty — skipping.", error=True)
        sys.exit(0)

    # Telegram message limit is 4096 chars; truncate with notice if needed
    if len(text) > 4000:
        text = text[:4000] + "\n\n[truncated]"

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={"chat_id": chat_id, "text": text},
        timeout=10,
    )

    if not resp.ok:
        _log(f"Telegram API error {resp.status_code}: {resp.text}", error=True)
        sys.exit(1)

    _log(f"Morning report sent to Telegram chat {chat_id} ({len(text)} chars).")


if __name__ == "__main__":
    main()
