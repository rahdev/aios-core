# WF21 — Claude Session Pre-flight Check for run_daily_pipeline.py

## Context

`run_daily_pipeline.py` uses the Claude Agent SDK (`query()`) to run slash commands
(`/daily_analysis`, `/weekly_analysis`, `/monthly_analysis`, `/session_forensic`,
`/morning_report`). The SDK spawns a `claude` CLI subprocess which authenticates
via the Claude Code interactive session stored in `~/.claude/`.

**Problem:** If the Claude Code session expires on Mac Mini (tokens have a TTL),
the entire pipeline fails mid-run with "Not logged in · Please run /login".
No Telegram reports are sent. Happened 2026-04-22.

**Fix:** Add a pre-flight check at the start of `main()` that runs `claude --version`
to detect if the session is expired. If expired, send a Telegram alert and exit 1
with a clear message — fail fast with visibility rather than failing silently mid-run.

Using `ANTHROPIC_API_KEY` directly was considered but rejected: it bills per token
on top of the Claude Code subscription (~$10-30/month extra). The session expiry is
infrequent; a Telegram alert is sufficient to prompt a manual `claude login` on Mini.

**WF-track phase.** No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.

---

## What to Build

### 1. `scripts/run_daily_pipeline.py` — Pre-flight session check

Add at the start of `main()`, after `load_dotenv()` and before any pipeline steps:

```python
# Pre-flight: confirm Claude Code session is active
preflight = subprocess.run(
    ["claude", "--version"],
    capture_output=True,
    text=True,
)
if preflight.returncode != 0:
    msg = (
        "🔴 Claude Code session expired on Mac Mini\n"
        "Pipeline aborted — no reports sent.\n\n"
        "Fix: ssh rmac@rmac2 then run: claude login"
    )
    print(f"[pipeline] ERROR: Claude Code session expired", file=sys.stderr, flush=True)
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if bot_token and chat_id:
        send_telegram(msg, bot_token, chat_id, "session-check")
    sys.exit(1)
print("[pipeline] Claude Code session OK", flush=True)
```

This check must run BEFORE any Agent SDK calls. Fail fast with a clear Telegram
alert rather than failing mid-pipeline with a cryptic SDK error.

### 2. `context/project_status.md` — Backlog updates

Add WF21 as COMPLETE. Update backlog to reflect new phase order:
- WF22 — Alert Journal (next up)
- A9 — Intraday Fills Daemon
- A10 — MCP Server
- A11 — Journal SQLite Migration

---

## Files to Create / Modify

- `scripts/run_daily_pipeline.py` — add pre-flight `claude --version` check with Telegram alert
- `context/project_status.md` — WF21 COMPLETE + backlog updates
- All 5 career docs

---

## Acceptance Criteria

- [ ] Pre-flight check runs `claude --version` before any Agent SDK call
- [ ] If session expired: Telegram alert fired, pipeline exits 1 immediately
- [ ] If session OK: `[pipeline] Claude Code session OK` printed, pipeline continues normally
- [ ] Check is fail-open on Telegram (missing creds → skip alert, still exit 1)
- [ ] `pytest -q` passes
- [ ] Career docs updated (all 5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Tests

Add to `tests/scripts/test_run_daily_pipeline.py` (or create if it doesn't exist):

```python
class TestClaudeSessionPreflight:
    def test_exits_1_when_session_expired(monkeypatch): ...
        # Patch subprocess.run for claude --version to return returncode=1
        # Assert sys.exit(1) called

    def test_sends_telegram_when_session_expired(monkeypatch): ...
        # Patch subprocess.run → returncode=1
        # Patch send_telegram to capture calls
        # Assert Telegram called once with "session expired" message

    def test_continues_when_session_ok(monkeypatch): ...
        # Patch subprocess.run → returncode=0
        # Assert pipeline does not exit at preflight step
```

---

## Verification

```bash
# Confirm pre-flight check is present
grep -n "claude --version" scripts/run_daily_pipeline.py

# Full test suite
pytest -q
```

Manual verification (Mac Mini): run `claude logout` then `python scripts/run_daily_pipeline.py`.
Expected: Telegram alert received immediately, pipeline exits 1 without running any analysis.

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf21-api-key-auth`
2. Write NOTES.md spec (this file) on branch, push
3. On Mac Mini: `git fetch && git checkout feature/phase-wf21-api-key-auth && git pull`
4. `source .venv/bin/activate && python scripts/run_phase.py WF21 api-key-auth --spec-file context/phases/wf21_api_key_auth/NOTES.md`
5. Mac Mini agent: implements, tests, career docs, COMPLETE, pushes, `gh pr create`
6. MacBook: `git pull`, review PR on GitHub, merge
7. `/promote` on MacBook
8. **Human:** merge promotion PR on GitHub
9. `/promote_done` on MacBook
