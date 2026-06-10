#!/usr/bin/env python3
"""Rsync journal data/ from Mac Mini to MacBook and report status via Telegram.

Designed to run on MacBook. Pulls data/ from Mini via rsync over SSH.
Do NOT install the launchd job on Mini — it will rsync nothing useful and
send a false-positive Telegram success.
"""

import datetime
import os
import subprocess
import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[journal_backup] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _send_telegram(text: str) -> None:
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
    macmini_user = os.getenv("MACMINI_USER", "")
    macmini_host = os.getenv("MACMINI_HOST", "")
    macmini_repo = os.getenv("MACMINI_REPO", "")
    repo_root    = str(_PROJECT_ROOT)

    if not all([macmini_user, macmini_host, macmini_repo]):
        msg = "Journal backup skipped — MACMINI_USER, MACMINI_HOST, or MACMINI_REPO not set in .env"
        _log(msg, error=True)
        _send_telegram(f"⚠️ {msg}")
        sys.exit(1)

    ssh_key  = os.getenv("MACMINI_SSH_KEY", str(Path.home() / ".ssh" / "id_rsa"))
    ssh_opts = f"ssh -i {ssh_key} -o StrictHostKeyChecking=no -o IdentitiesOnly=yes"
    source   = f"{macmini_user}@{macmini_host}:{macmini_repo}/data/"
    dest     = f"{repo_root}/data/"

    result = subprocess.run(
        ["/usr/bin/rsync", "-av", "--stats",
         "--exclude", "bars.db",   # MacBook has no local MCP server; bars.db not needed here
         "-e", ssh_opts, source, dest],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        _log(result.stderr.strip(), error=True)
        _send_telegram(f"🔴 Journal backup FAILED\n{result.stderr[:300]}")
        sys.exit(1)

    _log(result.stdout.strip())

    # Only send Telegram if files were actually transferred
    # rsync --stats output varies: "Number of files transferred:" or
    # "Number of regular files transferred:" depending on version
    transferred = 0
    for line in result.stdout.splitlines():
        if "files transferred:" in line:
            try:
                transferred = int(line.split(":")[1].strip().replace(",", ""))
            except ValueError:
                pass

    if transferred > 0:
        _send_telegram(f"✅ Journal backup complete — {transferred} file(s) synced from Mac Mini")
    else:
        _log("No new files to sync — journal already up to date")

    # launchd marks jobs that exit in <10s as EX_CONFIG and stops firing them.
    # Sleep ensures the process runs long enough to satisfy launchd's minimum runtime.
    time.sleep(15)


if __name__ == "__main__":
    main()
