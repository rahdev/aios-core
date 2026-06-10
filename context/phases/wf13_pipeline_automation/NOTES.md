# WF13 — Full Daily Pipeline Automation

## Goal

Create `scripts/run_daily_pipeline.py` — a single script called by launchd at 13:15 PST
weekdays that runs the full post-market sequence autonomously:

1. `run_daily_update.py` (fills import + trade derivation)
2. `/daily_analysis` via Claude Agent SDK (LLM observations + artifacts)
3. `/weekly_analysis` via Claude Agent SDK (LLM weekly wrap + artifact)
4. `/morning_report --date TOMORROW` via Claude Agent SDK (pre-market brief for next day)
5. Send daily_analysis `.md` to Telegram
6. Send weekly_analysis `.md` to Telegram

Also update the launchd plist template to point at the new script and change schedule
from 17:30 to 13:15.

---

## Implementation Spec

### 1. `scripts/run_daily_pipeline.py` (NEW)

```python
#!/usr/bin/env python3
"""Post-market daily pipeline. Called by launchd at 13:15 PST weekdays.

Steps:
  1. run_daily_update.py  — import fills + derive trades (subprocess)
  2. /daily_analysis      — Agent SDK → artifacts/trading_analysis/YYYY-MM-DD.{json,md}
  3. /weekly_analysis     — Agent SDK → artifacts/weekly_analysis/*.md
  4. /morning_report      — Agent SDK → artifacts/morning_reports/TOMORROW.txt
  5. Send daily_analysis .md to Telegram
  6. Send weekly_analysis .md to Telegram

Exit codes: 0 = success, 1 = daily_update failed (hard stop)
Missing Telegram creds: log warning, exit 0 (graceful)
"""
import asyncio
import datetime
import os
import subprocess
import sys
from pathlib import Path

try:
    import requests
    from dotenv import load_dotenv
except ImportError as e:
    print(f"Missing dependency: {e}. Run: pip install requests python-dotenv", file=sys.stderr)
    sys.exit(1)

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, TextBlock, query

REPO = Path(__file__).parent.parent
LOG_DIR = REPO / "artifacts" / "logs"


def load_command(name: str) -> str:
    return (REPO / f".claude/commands/{name}.md").read_text()


def build_system_prompt() -> str:
    claude_md = (REPO / "CLAUDE.md").read_text()
    repo_encoded = str(REPO).replace("/", "-")
    memory_path = Path.home() / f".claude/projects/{repo_encoded}/memory/MEMORY.md"
    if memory_path.exists():
        memory_content = memory_path.read_text().strip()
        print(f"[memory] Loaded {len(memory_content)} chars", flush=True)
        return claude_md + f"\n\n# Persistent Memory (MEMORY.md)\n\n{memory_content}"
    print("[memory] MEMORY.md not found — running without persistent memory", flush=True)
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
        print(f"  Sent {label} to Telegram ({len(text)} chars).", flush=True)
    else:
        print(f"  Telegram error {resp.status_code}: {resp.text}", file=sys.stderr)


async def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    load_dotenv(REPO / ".env")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    today    = datetime.date.today().isoformat()
    tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"daily_pipeline_{ts}.log"

    with open(log_path, "w") as log:
        def step(n, label):
            msg = f"\n{'='*56}\n[{n}/6] {label}\n{'='*56}"
            print(msg, flush=True)
            log.write(msg + "\n")

        # Step 1: daily_update (hard stop on failure)
        step(1, "run_daily_update.py")
        r = subprocess.run(
            [sys.executable, str(REPO / "scripts/run_daily_update.py")],
            cwd=str(REPO),
        )
        if r.returncode != 0:
            msg = f"daily_update failed (exit {r.returncode}) — aborting pipeline."
            print(msg, file=sys.stderr)
            log.write(msg + "\n")
            sys.exit(1)

        # Step 2: daily_analysis
        step(2, f"daily_analysis for {today}")
        await run_command("daily_analysis")

        # Step 3: weekly_analysis
        step(3, "weekly_analysis")
        await run_command("weekly_analysis")

        # Step 4: morning_report for tomorrow
        step(4, f"morning_report for {tomorrow}")
        await run_command("morning_report", f"--date {tomorrow}")

        # Steps 5-6: Telegram delivery
        if not bot_token or not chat_id:
            print("\nNo TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID in .env — skipping Telegram steps.", file=sys.stderr)
            print("\nPipeline complete (no Telegram).", flush=True)
            log.write("Skipped Telegram — no credentials.\n")
            sys.exit(0)

        # Step 5: daily_analysis report
        step(5, "Send daily_analysis to Telegram")
        da_path = REPO / f"artifacts/trading_analysis/{today}.md"
        if da_path.exists():
            send_telegram(da_path.read_text().strip(), bot_token, chat_id, "daily_analysis")
        else:
            print(f"  WARNING: {da_path} not found — skipping.", file=sys.stderr)

        # Step 6: weekly_analysis report (most recent file)
        step(6, "Send weekly_analysis to Telegram")
        wa_files = sorted((REPO / "artifacts/weekly_analysis").glob("*.md"))
        if wa_files:
            send_telegram(wa_files[-1].read_text().strip(), bot_token, chat_id, "weekly_analysis")
        else:
            print("  WARNING: No weekly_analysis artifact found — skipping.", file=sys.stderr)

        print(f"\nPipeline complete. Log: {log_path}", flush=True)
        log.write("Pipeline complete.\n")


if __name__ == "__main__":
    asyncio.run(main())
```

### 2. `config/launchd/com.raheem.agentos.daily_update.plist.template`

Change `ProgramArguments` second entry from `run_daily_update.py` to `run_daily_pipeline.py`.
Change all 5 `StartCalendarInterval` entries: `Hour` 17→13, `Minute` 30→15.

---

## Acceptance Criteria

- [ ] `scripts/run_daily_pipeline.py` created; all 6 steps execute in sequence
- [ ] Exit 1 if `run_daily_update.py` fails; exits 0 gracefully if no Telegram creds
- [ ] Plist template updated: calls `run_daily_pipeline.py` at 13:15 PST weekdays
- [ ] `python scripts/install_launchd.py` reinstalls; `launchctl list | grep agentos` shows both
- [ ] Manual test: `launchctl start com.raheem.agentos.daily_update` triggers full pipeline
- [ ] Telegram receives daily_analysis and weekly_analysis reports
- [ ] `artifacts/morning_reports/TOMORROW.txt` written by pipeline
- [ ] All existing tests pass
- [ ] Career docs updated (5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Commit Plan

1. `feat(wf13): add run_daily_pipeline.py with Agent SDK orchestration`
2. `chore(wf13): update launchd plist to 13:15 and run_daily_pipeline.py`
3. `chore(wf13): add WF13 phase to project_status.md`
