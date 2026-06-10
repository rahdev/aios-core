# Phase WF24 – Setup Detector Logging Timestamps

## Goal

Add timestamps to every log line in `scripts/setup_detector.py` so errors
in `.error` log files can be correlated to specific bar times. Currently
all `print()` calls lack timestamps, making it impossible to know when an
OAuth failure or bar fetch error occurred during the session.

## Scope

WF-track — only `scripts/setup_detector.py` and its test file.
No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.

## Problem

All stderr/stdout output in setup_detector lacks timestamps. When reviewing
`*.error` logs after a session, you cannot determine:
- What time the OAuth token failed
- What time bar fetches started erroring
- How many polls occurred before/after an error

## Solution

Add a module-level `_log()` helper that prepends `HH:MM:SS` to every message,
and replace all bare `print()` calls with it.

### `_log(msg, error=False)` helper

```python
def _log(msg: str, error: bool = False) -> None:
    from datetime import datetime
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[setup_detector] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)
```

### Replace all print statements

Replace every `print(f"[setup_detector] ...")` call with `_log(...)`.

**Exact replacements (line numbers from current file):**

1. Line 637: `print(f"[setup_detector] OAuth error: {e}", file=sys.stderr)`
   → `_log(f"OAuth error: {e}", error=True)`

2. Line 648: `print(f"[setup_detector] Bar fetch error: {e}", file=sys.stderr)`
   → `_log(f"Bar fetch error: {e}", error=True)`

3. Line 658: `print("[setup_detector] WARNING: edge table not found", file=sys.stderr)`
   → `_log("WARNING: edge table not found", error=True)`

4. Line 663: `print(f"[setup_detector] WARNING: could not load edge table: {e}", file=sys.stderr)`
   → `_log(f"WARNING: could not load edge table: {e}", error=True)`

5. Line 681: `print(f"[setup_detector] Telegram error {resp.status_code}", file=sys.stderr)`
   → `_log(f"Telegram error {resp.status_code}", error=True)`

6. Line 683: `print(f"[setup_detector] Telegram send failed: {e}", file=sys.stderr)`
   → `_log(f"Telegram send failed: {e}", error=True)`

7. Line 718: `print(f"[setup_detector] Alert persisted: id={alert.id}", flush=True)`
   → `_log(f"Alert persisted: id={alert.id}")`

8. Line 720: `print(f"[setup_detector] WARNING: failed to persist alert: {e}", file=sys.stderr)`
   → `_log(f"WARNING: failed to persist alert: {e}", error=True)`

9. Line 749: `print("KILL SWITCH ACTIVE — aborting.", file=sys.stderr)`
   → `_log("KILL SWITCH ACTIVE — aborting.", error=True)`

10. Line 764: `print(f"[setup_detector] {args.symbol} | dry_run={args.dry_run}")`
    → `_log(f"{args.symbol} | dry_run={args.dry_run}")`

11. Line 765: `print(f"[setup_detector] Market hours 06:25–13:05 Pacific | polling every 60s")`
    → `_log("Market hours 06:25–13:05 Pacific | polling every 60s")`

12. Line 769: `print("[setup_detector] Kill switch activated — stopping.", flush=True)`
    → `_log("Kill switch activated — stopping.")`

13. Line 775: `print(f"[setup_detector] poll #{bar_index}  {now_local.strftime('%H:%M:%S')}  bars={len(bars)}", flush=True)`
    → `_log(f"poll #{bar_index}  bars={len(bars)}")`
    (timestamp already added by _log — remove the manual strftime from the message)

14. Line 798: `print("[setup_detector] No Telegram creds — dry output:")`
    → `_log("No Telegram creds — dry output:")`

15. Line 812: `print("[setup_detector] Market hours ended — exiting.", flush=True)`
    → `_log("Market hours ended — exiting.")`

## Tests

Add `TestLogTimestamp` class to `tests/scripts/test_setup_detector.py`:

```python
class TestLogTimestamp:
    def test_log_includes_timestamp(self, capsys):
        from scripts.setup_detector import _log
        _log("test message")
        captured = capsys.readouterr()
        # Format: [setup_detector] HH:MM:SS test message
        import re
        assert re.search(r"\[setup_detector\] \d{2}:\d{2}:\d{2} test message", captured.out)

    def test_log_error_goes_to_stderr(self, capsys):
        from scripts.setup_detector import _log
        _log("error message", error=True)
        captured = capsys.readouterr()
        assert "error message" in captured.err
        assert captured.out == ""

    def test_log_stdout_by_default(self, capsys):
        from scripts.setup_detector import _log
        _log("info message")
        captured = capsys.readouterr()
        assert "info message" in captured.out
        assert captured.err == ""
```

## Commit Plan

1. Add `_log()` helper and replace all print statements — `fix(wf24): add timestamps to all setup_detector log output`
2. Add `TestLogTimestamp` tests — `test(wf24): verify _log timestamps and stderr routing`
3. Governance (project_status.md COMPLETE + career docs) — `chore(wf24): mark WF24 COMPLETE and update career docs`

## Acceptance Criteria

- [ ] All `print()` calls in `setup_detector.py` replaced with `_log()`
- [ ] Every log line includes `HH:MM:SS` timestamp
- [ ] Error lines go to stderr; info lines go to stdout
- [ ] poll log line no longer duplicates timestamp in the message body
- [ ] `TestLogTimestamp` (3 tests) pass
- [ ] Full pytest suite passes
