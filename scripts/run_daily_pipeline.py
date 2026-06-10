#!/usr/bin/env python3
"""Post-market daily pipeline. Called by launchd at 13:15 PST weekdays.

Steps:
  1.  run_daily_update.py  — import fills + derive trades (subprocess)
  1.5 backfill_bars.py     — fetch today's 1-min bar data (fail-open)
  1.6 journal_derive_trades.py — re-derive trades with fresh bar data (fail-open)
  2.  /daily_analysis      — Agent SDK → artifacts/trading_analysis/YYYY-MM-DD.{json,md}
  2b. /session_forensic   — if |net_pnl| >= 200, Agent SDK → artifacts/session_forensic/YYYY-MM-DD.md
  2c. replay_alerts.py     — replay today's alerts; artifact saved (fail-open)
  3.  /weekly_analysis     — Agent SDK → artifacts/weekly_analysis/*.md
  4.  /monthly_analysis    — Agent SDK → artifacts/monthly_analysis/YYYY-MM.md
  5.  /morning_report      — Agent SDK → artifacts/morning_reports/TOMORROW.txt
  6.  Send daily_analysis .md to Telegram (+ forensic divider if applicable)
      Send alert_replay .md to Telegram (if alerts fired)
  7.  Send weekly_analysis .md to Telegram
  8.  Send monthly_analysis .md to Telegram

Exit codes: 0 = success, 1 = daily_update failed (hard stop)
Missing Telegram creds: log warning, exit 0 (graceful)
"""
import asyncio
import datetime
import json
import os
import subprocess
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

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, TextBlock, query

REPO = Path(__file__).parent.parent
LOG_DIR = REPO / "artifacts" / "logs"

# Threshold: auto-send forensic to Telegram if |net_pnl| >= this value
FORENSIC_THRESHOLD = 200.0


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[pipeline] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def load_command(name: str) -> str:
    return (REPO / f".claude/commands/{name}.md").read_text()


def build_system_prompt() -> str:
    claude_md = (REPO / "CLAUDE.md").read_text()
    repo_encoded = str(REPO).replace("/", "-")
    memory_path = Path.home() / f".claude/projects/{repo_encoded}/memory/MEMORY.md"
    if memory_path.exists():
        memory_content = memory_path.read_text().strip()
        _log(f"[memory] Loaded {len(memory_content)} chars")
        return claude_md + f"\n\n# Persistent Memory (MEMORY.md)\n\n{memory_content}"
    _log("[memory] MEMORY.md not found — running without persistent memory")
    return claude_md


async def run_command(name: str, args: str = "") -> None:
    """Run a slash command via the Claude Agent SDK."""
    prompt = load_command(name)
    if args:
        prompt += f"\n\nARGUMENTS: {args}"
    opts = ClaudeAgentOptions(
        cwd=str(REPO),
        system_prompt=build_system_prompt(),
        allowed_tools=["Read", "Write", "Edit", "Bash", "Glob", "Grep"],
        permission_mode="bypassPermissions",
    )
    async for msg in query(prompt=prompt, options=opts):
        if isinstance(msg, AssistantMessage):
            for block in msg.content:
                if isinstance(block, TextBlock):
                    print(block.text, end="", flush=True)


def send_telegram(text: str, bot_token: str, chat_id: str, label: str) -> None:
    if len(text) > 4000:
        text = text[:4000] + "\n\n[truncated]"
    resp = requests.post(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        json={"chat_id": chat_id, "text": text},
        timeout=10,
    )
    if resp.ok:
        _log(f"Sent {label} to Telegram ({len(text)} chars).")
    else:
        _log(f"Telegram error {resp.status_code}: {resp.text}", error=True)


async def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    load_dotenv(REPO / ".env")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    # Pre-flight: confirm Claude Code session is active before running any Agent SDK calls
    _search_path = ":".join([
        str(Path.home() / ".local/bin"),
        "/usr/local/bin",
        "/opt/homebrew/bin",
        os.environ.get("PATH", ""),
    ])
    import shutil
    import json as _json
    _claude_bin = shutil.which("claude", path=_search_path) or "claude"
    preflight = subprocess.run([_claude_bin, "auth", "status"],
                               capture_output=True, text=True)
    _logged_in = False
    try:
        _logged_in = _json.loads(preflight.stdout).get("loggedIn", False)
    except Exception:
        pass
    if not _logged_in:
        msg = (
            "🔴 Claude Code session expired\n"
            "Pipeline aborted — no reports sent.\n\n"
            "FIX: log into claude"
        )
        _log("ERROR: Claude Code session expired — aborting", error=True)
        if bot_token and chat_id:
            send_telegram(msg, bot_token, chat_id, "session-check")
        sys.exit(1)
    _log("Claude Code session OK")

    today = datetime.date.today().isoformat()
    # Skip weekends: Friday (weekday=4) → Monday (+3 days), else +1 day
    _today = datetime.date.today()
    _days_ahead = 3 if _today.weekday() == 4 else 1
    tomorrow = (_today + datetime.timedelta(days=_days_ahead)).isoformat()

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"daily_pipeline_{ts}.log"

    with open(log_path, "w") as log:

        def step(n: str, label: str) -> None:
            msg = f"\n{'=' * 56}\n[{n}] {label}\n{'=' * 56}"
            _log(msg)
            log.write(msg + "\n")

        # Step 0: Token keepalive (fail-open — Telegram alerts on failure; pipeline continues)
        step("0/9", "schwab_token_keepalive")
        _keepalive_result = subprocess.run(
            [sys.executable, str(REPO / "scripts/schwab_token_keepalive.py")],
            cwd=str(REPO),
        )
        if _keepalive_result.returncode != 0:
            msg = "WARNING: Token keepalive failed — check Telegram for alert."
            _log(msg, error=True)
            log.write(msg + "\n")
        # Pipeline continues regardless — fill import will also fail and alert if token is dead

        # Step 1: daily_update (hard stop on failure)
        step("1/9", "run_daily_update.py")
        r = subprocess.run(
            [sys.executable, str(REPO / "scripts/run_daily_update.py")],
            cwd=str(REPO),
        )
        if r.returncode != 0:
            msg = f"daily_update failed (exit {r.returncode}) — aborting pipeline."
            _log(msg, error=True)
            log.write(msg + "\n")
            sys.exit(1)

        # Step 1.5: fetch today's bar data (fail-open — Schwab outage must not kill pipeline)
        step("1.5/9", "backfill_bars.py — fetch today's bar data")
        bar_result = subprocess.run(
            [sys.executable, str(REPO / "scripts/backfill_bars.py")],
            cwd=str(REPO),
            capture_output=True,
            text=True,
        )
        if bar_result.returncode != 0:
            msg = f"WARNING: bar fetch failed (non-fatal): {bar_result.stderr.strip()}"
            _log(msg, error=True)
            log.write(msg + "\n")
        else:
            _log("Bar fetch complete.")

        # Step 1.6: re-derive trades with fresh bar data (fail-open)
        step("1.6/9", "journal_derive_trades.py — recompute tags with bar data")
        derive_result = subprocess.run(
            [sys.executable, str(REPO / "scripts/journal_derive_trades.py")],
            cwd=str(REPO),
            capture_output=True,
            text=True,
        )
        if derive_result.returncode != 0:
            msg = f"WARNING: re-derive failed (non-fatal): {derive_result.stderr.strip()}"
            _log(msg, error=True)
            log.write(msg + "\n")
        else:
            _log("Re-derive complete.")

        # Step 2: daily_analysis
        step("2/9", f"daily_analysis for {today}")
        await run_command("daily_analysis")

        # Step 2b: session_forensic (conditional on |net_pnl| >= FORENSIC_THRESHOLD)
        forensic_sent = False
        da_json_path = REPO / f"artifacts/trading_analysis/{today}.json"
        if da_json_path.exists():
            try:
                da_data = json.loads(da_json_path.read_text())
                net_pnl = float(da_data.get("net_pnl", 0.0))
                if abs(net_pnl) >= FORENSIC_THRESHOLD:
                    step("2b/9", f"session_forensic for {today} (|net_pnl|={abs(net_pnl):.2f} >= {FORENSIC_THRESHOLD})")
                    await run_command("session_forensic", f"--date {today}")
                    forensic_sent = True
                else:
                    msg = f"session_forensic skipped: |net_pnl|={abs(net_pnl):.2f} < {FORENSIC_THRESHOLD}"
                    _log(msg)
                    log.write(msg + "\n")
            except Exception as e:
                _log(f"WARNING: Could not read {da_json_path} to check net_pnl: {e}", error=True)
        else:
            _log(f"WARNING: {da_json_path} not found — skipping forensic.", error=True)

        # Step 2c: alert_replay (fail-open — no alerts on non-trading days)
        step("2c/9", f"alert_replay for {today}")
        replay_result = subprocess.run(
            [sys.executable, str(REPO / "scripts/replay_alerts.py"),
             "--date", today, "--symbol", "TSLA"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
        )
        replay_path = REPO / f"artifacts/alert_replay/{today}.md"
        if replay_result.returncode != 0:
            msg = f"WARNING: replay_alerts failed (non-fatal): {replay_result.stderr.strip()}"
            _log(msg, error=True)
            log.write(msg + "\n")
        elif replay_path.exists():
            _log("Alert replay complete.")

        # Step 2d: compute_edge_table (fail-open — updates pattern_edge.json after replay)
        step("2d/9", "compute_edge_table.py — refresh pattern edge from replayed outcomes")
        edge_result = subprocess.run(
            [sys.executable, str(REPO / "scripts/compute_edge_table.py")],
            cwd=str(REPO),
            capture_output=True,
            text=True,
        )
        if edge_result.returncode != 0:
            msg = f"WARNING: compute_edge_table failed (non-fatal): {edge_result.stderr.strip()}"
            _log(msg, error=True)
            log.write(msg + "\n")
        else:
            _log("Edge table updated.")

        # Step 3: weekly_analysis
        step("3/9", "weekly_analysis")
        await run_command("weekly_analysis")

        # Step 4: monthly_analysis
        target_month = datetime.date.today().strftime("%Y-%m")
        step("4/9", f"monthly_analysis for {target_month}")
        await run_command("monthly_analysis", f"--month {target_month}")

        # Step 5: morning_report for tomorrow
        step("5/9", f"morning_report for {tomorrow}")
        await run_command("morning_report", f"--date {tomorrow}")

        # Steps 6-8: Telegram delivery
        if not bot_token or not chat_id:
            _log("No TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID in .env — skipping Telegram steps.", error=True)
            _log("Pipeline complete (no Telegram).")
            log.write("Skipped Telegram — no credentials.\n")
            sys.exit(0)

        # Step 6: daily_analysis + forensic (if applicable)
        step("6/9", "Send daily_analysis to Telegram")
        da_path = REPO / f"artifacts/trading_analysis/{today}.md"
        forensic_path = REPO / f"artifacts/session_forensic/{today}.md"
        if da_path.exists():
            da_text = da_path.read_text().strip()
            if forensic_sent and forensic_path.exists():
                divider = (
                    "\n\n"
                    "────────────────────────────────────────────\n"
                    "SESSION FORENSIC\n"
                    "────────────────────────────────────────────\n\n"
                )
                da_text = da_text + divider + forensic_path.read_text().strip()
            send_telegram(da_text, bot_token, chat_id, "daily_analysis+forensic" if forensic_sent else "daily_analysis")
        else:
            _log(f"WARNING: {da_path} not found — skipping.", error=True)

        # Send alert replay if artifact exists and has alerts
        if replay_path.exists():
            replay_text = replay_path.read_text().strip()
            if replay_text and "No alerts found" not in replay_text and "No TRADE/UNCERTAIN" not in replay_text:
                divider = (
                    "\n\n"
                    "────────────────────────────────────────────\n"
                    "ALERT REPLAY\n"
                    "────────────────────────────────────────────\n\n"
                )
                send_telegram(
                    divider.lstrip() + replay_text,
                    bot_token, chat_id, "alert_replay"
                )

        # Step 7: weekly_analysis report (most recent file)
        step("7a/9", "Send weekly_analysis to Telegram")
        wa_files = sorted((REPO / "artifacts/weekly_analysis").glob("*.md"))
        if wa_files:
            send_telegram(
                wa_files[-1].read_text().strip(), bot_token, chat_id, "weekly_analysis"
            )
        else:
            _log("WARNING: No weekly_analysis artifact found — skipping.", error=True)

        # Step 8: monthly_analysis report (most recent file)
        step("7b/9", "Send monthly_analysis to Telegram")
        ma_files = sorted((REPO / "artifacts/monthly_analysis").glob("*.md"))
        if ma_files:
            send_telegram(
                ma_files[-1].read_text().strip(), bot_token, chat_id, "monthly_analysis"
            )
        else:
            _log("WARNING: No monthly_analysis artifact found — skipping.", error=True)

        _log(f"Pipeline complete. Log: {log_path}")
        log.write("Pipeline complete.\n")


if __name__ == "__main__":
    asyncio.run(main())
