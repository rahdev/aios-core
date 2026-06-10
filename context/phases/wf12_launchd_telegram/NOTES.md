# Phase WF12 — launchd + Telegram + MEMORY.md Injection

## Objective

Three WF-track deliverables bundled into one branch:

1. **launchd job** — runs `/daily_update` (i.e. `run_daily_update.py`) nightly after
   market close, fully unattended. No human at the keyboard.

2. **Telegram delivery** — sends `/morning_report` output to a Telegram chat as a
   pre-market brief. Triggered by a second launchd job at 06:15 PST each weekday.

3. **MEMORY.md injection into `run_phase.py`** — the Agent SDK orchestrator currently
   has no access to persistent memory (feedback rules, commit style, naming conventions).
   This injects MEMORY.md content into the system prompt dynamically, closing the gap
   between interactive Claude Code sessions and autonomous runs.

---

## WF-Track Invariant

This phase MUST NOT touch `domain/`, `adapters/`, `core_os/`, or `schemas/`.

All changes are confined to:
- `scripts/` — new delivery scripts, modified run_phase.py
- `config/` — launchd plist templates (not committed if they contain machine paths,
  but template versions with placeholders ARE committed)
- `.env.template` — document new Telegram env keys
- `context/project_status.md` — phase entry

---

## Deliverable 1: launchd — Nightly Daily Update

### What it does

Runs `python scripts/run_daily_update.py` each weekday at 17:30 PST (30 min after
market close). Logs stdout/stderr to `artifacts/logs/daily_update_launchd.log`.

### Files to create

**`config/launchd/com.raheem.agentos.daily_update.plist.template`**

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.raheem.agentos.daily_update</string>
    <key>ProgramArguments</key>
    <array>
        <string>__VENV_PYTHON__</string>
        <string>__REPO_ROOT__/scripts/run_daily_update.py</string>
    </array>
    <key>StartCalendarInterval</key>
    <array>
        <dict>
            <key>Weekday</key><integer>1</integer>
            <key>Hour</key><integer>17</integer>
            <key>Minute</key><integer>30</integer>
        </dict>
        <dict>
            <key>Weekday</key><integer>2</integer>
            <key>Hour</key><integer>17</integer>
            <key>Minute</key><integer>30</integer>
        </dict>
        <dict>
            <key>Weekday</key><integer>3</integer>
            <key>Hour</key><integer>17</integer>
            <key>Minute</key><integer>30</integer>
        </dict>
        <dict>
            <key>Weekday</key><integer>4</integer>
            <key>Hour</key><integer>17</integer>
            <key>Minute</key><integer>30</integer>
        </dict>
        <dict>
            <key>Weekday</key><integer>5</integer>
            <key>Hour</key><integer>17</integer>
            <key>Minute</key><integer>30</integer>
        </dict>
    </array>
    <key>WorkingDirectory</key>
    <string>__REPO_ROOT__</string>
    <key>StandardOutPath</key>
    <string>__REPO_ROOT__/artifacts/logs/daily_update_launchd.log</string>
    <key>StandardErrorPath</key>
    <string>__REPO_ROOT__/artifacts/logs/daily_update_launchd.error.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
        <key>HOME</key>
        <string>/Users/raheem</string>
    </dict>
    <key>RunAtLoad</key>
    <false/>
</dict>
</plist>
```

**`scripts/install_launchd.py`**

A setup script that:
1. Reads the `.plist.template` file
2. Substitutes `__VENV_PYTHON__` with the actual venv python path (`sys.executable`)
   and `__REPO_ROOT__` with the repo root (parent of the script's directory)
3. Writes the resolved plist to `~/Library/LaunchAgents/com.raheem.agentos.daily_update.plist`
4. Runs `launchctl load ~/Library/LaunchAgents/com.raheem.agentos.daily_update.plist`
5. Does the same for the morning_report plist (Deliverable 2)
6. Prints confirmation for each job

```python
#!/usr/bin/env python3
"""Install launchd jobs for core-agent-os automation.

Usage:
    python scripts/install_launchd.py

Installs:
    - com.raheem.agentos.daily_update  (weekdays 17:30 PST)
    - com.raheem.agentos.morning_report (weekdays 06:15 PST)
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parent.parent
VENV_PYTHON = sys.executable
LAUNCHD_DIR = Path.home() / "Library/LaunchAgents"

PLISTS = [
    "com.raheem.agentos.daily_update",
    "com.raheem.agentos.morning_report",
]

def install(label: str) -> None:
    template = (REPO / f"config/launchd/{label}.plist.template").read_text()
    resolved = (
        template
        .replace("__VENV_PYTHON__", str(VENV_PYTHON))
        .replace("__REPO_ROOT__", str(REPO))
    )
    dest = LAUNCHD_DIR / f"{label}.plist"
    dest.write_text(resolved)
    subprocess.run(["launchctl", "unload", str(dest)], capture_output=True)
    subprocess.run(["launchctl", "load", str(dest)], check=True)
    print(f"Installed: {dest}")

if __name__ == "__main__":
    LAUNCHD_DIR.mkdir(parents=True, exist_ok=True)
    for label in PLISTS:
        install(label)
    print("\nDone. Jobs will run on schedule.")
    print("Verify: launchctl list | grep agentos")
```

---

## Deliverable 2: Telegram Morning Report Delivery

### What it does

After `/daily_analysis` runs (the nightly launchd job), a second launchd job at 06:15
PST reads `artifacts/morning_reports/YYYY-MM-DD.txt` (today's date) and sends it to
a Telegram chat via the Telegram Bot API.

### Required .env keys (document in .env.template)

```
TELEGRAM_BOT_TOKEN=<from @BotFather>
TELEGRAM_CHAT_ID=<your personal chat ID or group ID>
```

### Files to create

**`config/launchd/com.raheem.agentos.morning_report.plist.template`**

Same structure as the daily_update plist. ProgramArguments:
```xml
<string>__VENV_PYTHON__</string>
<string>__REPO_ROOT__/scripts/send_morning_report.py</string>
```

StartCalendarInterval: weekdays (1–5), Hour=6, Minute=15.

Log paths:
```
__REPO_ROOT__/artifacts/logs/morning_report_launchd.log
__REPO_ROOT__/artifacts/logs/morning_report_launchd.error.log
```

**`scripts/send_morning_report.py`**

```python
#!/usr/bin/env python3
"""Send today's morning report to Telegram.

Reads artifacts/morning_reports/YYYY-MM-DD.txt (today's date).
Sends to TELEGRAM_CHAT_ID via TELEGRAM_BOT_TOKEN.

Exits 0 on success, 1 on any error (logged to stderr for launchd).
"""
import os
import sys
import datetime
from pathlib import Path

try:
    import requests
    from dotenv import load_dotenv
except ImportError as e:
    print(f"Missing dependency: {e}. Run: pip install requests python-dotenv", file=sys.stderr)
    sys.exit(1)

REPO = Path(__file__).parent.parent

def main() -> None:
    load_dotenv(REPO / ".env")

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID")

    if not bot_token or not chat_id:
        print(
            "Error: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set in .env",
            file=sys.stderr,
        )
        sys.exit(1)

    today = datetime.date.today().isoformat()
    report_path = REPO / f"artifacts/morning_reports/{today}.txt"

    if not report_path.exists():
        print(f"No morning report found for {today}: {report_path}", file=sys.stderr)
        sys.exit(1)

    text = report_path.read_text().strip()
    if not text:
        print(f"Morning report for {today} is empty — skipping.", file=sys.stderr)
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
        print(f"Telegram API error {resp.status_code}: {resp.text}", file=sys.stderr)
        sys.exit(1)

    print(f"Morning report sent to Telegram chat {chat_id} ({len(text)} chars).")

if __name__ == "__main__":
    main()
```

Note: `requests` is already a dependency (added in A5). `python-dotenv` is already
a dependency. No new dependencies needed.

---

## Deliverable 3: MEMORY.md Injection into run_phase.py

### Problem

`run_phase.py` spawns Agent SDK sessions with only CLAUDE.md as the system prompt.
Persistent memory (MEMORY.md) — feedback rules, commit style, naming conventions,
phase execution workflow — is not loaded. Autonomous runs can violate rules that
interactive sessions never would.

### Implementation

File: `scripts/run_phase.py`

Modify the `run_agent()` function to load MEMORY.md dynamically and append it to
the system prompt.

**Current code (in `run_agent()`):**
```python
opts = ClaudeAgentOptions(
    cwd=str(REPO),
    system_prompt=(REPO / "CLAUDE.md").read_text(),
    allowed_tools=["Read", "Write", "Edit", "Bash", "Glob", "Grep", "Agent"],
    permission_mode="bypassPermissions",
)
```

**New code:**
```python
# Build system prompt: CLAUDE.md + persistent memory if available
_claude_md = (REPO / "CLAUDE.md").read_text()

# Resolve MEMORY.md path dynamically from the Claude projects directory.
# The projects dir is named after the repo path with slashes replaced by dashes.
# Pattern: ~/.claude/projects/<path-encoded-repo-root>/memory/MEMORY.md
_repo_encoded = str(REPO).replace("/", "-").lstrip("-")
_memory_path = Path.home() / f".claude/projects/{_repo_encoded}/memory/MEMORY.md"
_memory_content = ""
if _memory_path.exists():
    _memory_content = _memory_path.read_text().strip()
    print(f"[memory] Loaded {len(_memory_content)} chars from {_memory_path}", flush=True)
else:
    print(f"[memory] MEMORY.md not found at {_memory_path} — running without persistent memory", flush=True)

_system_prompt = _claude_md
if _memory_content:
    _system_prompt += f"\n\n# Persistent Memory (MEMORY.md)\n\n{_memory_content}"

opts = ClaudeAgentOptions(
    cwd=str(REPO),
    system_prompt=_system_prompt,
    allowed_tools=["Read", "Write", "Edit", "Bash", "Glob", "Grep", "Agent"],
    permission_mode="bypassPermissions",
)
```

Also add `from pathlib import Path` at the top if not already imported (it is —
REPO is already a Path).

### Path encoding logic

The Claude projects directory encodes the repo path as:
`/Users/raheem/Documents/business/ai/agentos/core-agent-os`
→ `-Users-raheem-Documents-business-ai-agentos-core-agent-os`

The encoding: replace all `/` with `-`, then lstrip the leading `-`.

Verify this produces the correct path before committing by checking:
```python
from pathlib import Path
REPO = Path("/Users/raheem/Documents/business/ai/agentos/core-agent-os")
encoded = str(REPO).replace("/", "-").lstrip("-")
memory_path = Path.home() / f".claude/projects/{encoded}/memory/MEMORY.md"
print(memory_path.exists(), memory_path)
```
Expected: `True /Users/raheem/.claude/projects/-Users-raheem-Documents-business-ai-agentos-core-agent-os/memory/MEMORY.md`

Note: The leading `-` is intentional in the actual directory name — lstrip only
removes from the left of the encoded string before prepending. Double-check the
actual directory name matches exactly.

---

## Acceptance Criteria

- [ ] `config/launchd/com.raheem.agentos.daily_update.plist.template` created
- [ ] `config/launchd/com.raheem.agentos.morning_report.plist.template` created
- [ ] `scripts/install_launchd.py` created — resolves template vars, installs both plists
- [ ] `scripts/send_morning_report.py` created — reads today's .txt, sends to Telegram
- [ ] `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` documented in `.env.template`
- [ ] `scripts/run_phase.py` modified — MEMORY.md loaded dynamically and appended to system_prompt
- [ ] `run_phase.py` prints `[memory] Loaded N chars` or `[memory] MEMORY.md not found` on each run
- [ ] MEMORY.md path encoding verified to match actual ~/.claude/projects/ directory name
- [ ] All existing 251 tests pass (no logic changes to core pipeline)
- [ ] No secrets committed (.env never touched, only .env.template)

## Out of Scope

- Actually running `/daily_analysis` from launchd (that's a separate Claude Code
  invocation — out of scope for this WF phase; the launchd job runs `run_daily_update.py`
  which is a pure Python pipeline script, not Claude Code)
- Telegram delivery of `/daily_reminder` or `/daily_analysis` (future WF13)
- Two-way Telegram bot (command handling) — future phase
- `artifacts/logs/` directory creation — already handled by `LOG_DIR.mkdir()` in run_phase.py;
  `run_daily_update.py` doesn't write to logs but launchd captures stdout/stderr directly

## Commit Plan

1. `feat(wf12): add launchd plist templates for daily_update and morning_report`
2. `feat(wf12): add install_launchd.py setup script`
3. `feat(wf12): add send_morning_report.py Telegram delivery script`
4. `feat(wf12): inject MEMORY.md into run_phase.py system prompt`
5. `chore(wf12): document TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.template`

## One-Time Human Setup Required

After this phase merges, the human must:

1. Create a Telegram bot via @BotFather → get `TELEGRAM_BOT_TOKEN`
2. Get your Telegram chat ID (message @userinfobot) → get `TELEGRAM_CHAT_ID`
3. Add both to `.env`
4. Run: `python scripts/install_launchd.py`
5. Verify: `launchctl list | grep agentos`
6. Test send: `python scripts/send_morning_report.py`

The launchd jobs are loaded at login (RunAtLoad=false means they won't fire
immediately on load — they wait for their scheduled time).
