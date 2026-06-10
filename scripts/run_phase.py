#!/usr/bin/env python3
"""
Autonomous phase orchestrator using Claude Agent SDK.

Drives the full phase lifecycle without a human at the keyboard:
  phase_start → implement (from NOTES.md) → pytest gate → phase_close

Usage:
    python scripts/run_phase.py <PHASE_ID> <slug>

Example:
    python scripts/run_phase.py WF7 daily-analysis

Prerequisites:
    pip install -e ".[dev]"        # installs claude-agent-sdk
    /phase_start <ID> <slug> [spec content]  # creates branch + writes NOTES.md

Output:
    artifacts/logs/run_phase_<ID>_<timestamp>.log   — full session transcript
    artifacts/logs/FAILED_<ID>_<timestamp>.md       — failure report (on error)
    artifacts/pr_prepare/pr_draft.md                — PR body (on success)
"""

import argparse
import asyncio
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[run_phase] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[assignment]

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, TextBlock, query

REPO = Path(__file__).parent.parent
LOG_DIR = REPO / "artifacts" / "logs"


def load_command(name: str) -> str:
    """Load a slash command file from .claude/commands/."""
    return (REPO / f".claude/commands/{name}.md").read_text()


async def run_agent(prompt: str, label: str, log, retries: int = 1) -> None:
    """Run a single agent step, streaming output to stdout and log file."""
    import datetime

    start = datetime.datetime.now()
    start_str = start.strftime("%H:%M:%S")
    print(f"\n=== {label} === [started {start_str}]", flush=True)
    log.write(f"\n=== {label} === [started {start_str}]\n")

    # Build system prompt: CLAUDE.md + persistent memory if available
    _claude_md = (REPO / "CLAUDE.md").read_text()

    # Resolve MEMORY.md path dynamically from the Claude projects directory.
    # The projects dir is named after the repo path with all slashes replaced by dashes.
    # Example: /Users/raheem/.../core-agent-os → -Users-raheem-...-core-agent-os
    _repo_encoded = str(REPO).replace("/", "-")
    _memory_path = Path.home() / f".claude/projects/{_repo_encoded}/memory/MEMORY.md"
    _memory_content = ""
    if _memory_path.exists():
        _memory_content = _memory_path.read_text().strip()
        _log(f"[memory] Loaded {len(_memory_content)} chars from {_memory_path}")
    else:
        _log(f"[memory] MEMORY.md not found at {_memory_path} — running without persistent memory")

    _system_prompt = _claude_md
    if _memory_content:
        _system_prompt += f"\n\n# Persistent Memory (MEMORY.md)\n\n{_memory_content}"

    opts = ClaudeAgentOptions(
        cwd=str(REPO),
        system_prompt=_system_prompt,
        allowed_tools=["Read", "Write", "Edit", "Bash", "Glob", "Grep", "Agent"],
        permission_mode="bypassPermissions",
    )

    for attempt in range(retries + 1):
        try:
            async for msg in query(prompt=prompt, options=opts):
                if isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            print(block.text, end="", flush=True)
                            log.write(block.text)
            elapsed = datetime.datetime.now() - start
            total_secs = int(elapsed.total_seconds())
            elapsed_str = f"{total_secs // 60}m {total_secs % 60}s"
            print(f"\n=== {label} DONE === [elapsed {elapsed_str}]", flush=True)
            log.write(f"\n=== {label} DONE === [elapsed {elapsed_str}]\n")
            return
        except Exception as e:
            if attempt < retries:
                print(f"\n[{label}] transient error (attempt {attempt + 1}), retrying: {e}")
                log.write(f"\n[{label}] transient error: {e} — retrying\n")
            else:
                raise


def _auto_gh_pr_create(phase_id: str, log) -> None:
    """Read pr_draft.md + pr_title.txt and run gh pr create automatically.

    Called when --auto-pr is set.  Failures are logged but do not abort
    the script — the PR draft remains at artifacts/pr_prepare/pr_draft.md
    so the human can open it manually if needed.
    """
    import datetime as _dt

    draft_path = REPO / "artifacts" / "pr_prepare" / "pr_draft.md"
    title_path = REPO / "artifacts" / "pr_prepare" / "pr_title.txt"

    if not draft_path.exists():
        msg = "[auto-pr] pr_draft.md not found — skipping gh pr create."
        print(msg, flush=True)
        log.write(msg + "\n")
        return

    body = draft_path.read_text()
    title = title_path.read_text().strip() if title_path.exists() else f"chore: {phase_id}"

    ts_str = _dt.datetime.now().strftime("%H:%M:%S")
    print(f"\n=== auto-pr === [started {ts_str}]", flush=True)
    log.write(f"\n=== auto-pr === [started {ts_str}]\n")

    import subprocess as _sp

    r = _sp.run(
        ["gh", "pr", "create", "--title", title, "--body", body],
        cwd=str(REPO),
        capture_output=True,
        text=True,
    )
    if r.stdout:
        print(r.stdout, end="", flush=True)
        log.write(r.stdout)
    if r.returncode != 0:
        err = r.stderr or "(no stderr)"
        msg = f"[auto-pr] gh pr create failed (exit {r.returncode}): {err}"
        print(msg, flush=True)
        log.write(msg + "\n")
    else:
        msg = "[auto-pr] PR created successfully."
        print(msg, flush=True)
        log.write(msg + "\n")

    elapsed_str = _dt.datetime.now().strftime("%H:%M:%S")
    print(f"=== auto-pr DONE === [finished {elapsed_str}]", flush=True)
    log.write(f"=== auto-pr DONE === [finished {elapsed_str}]\n")


async def main(phase_id: str, slug: str, spec_file: str | None = None, auto_pr: bool = False) -> None:
    # Load .env so ANTHROPIC_API_KEY is available for Agent SDK calls
    if load_dotenv is not None:
        load_dotenv(REPO / ".env")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    import datetime
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"run_phase_{phase_id}_{ts}.log"

    _log(f"run_phase.py — Phase {phase_id} ({slug})")
    _log(f"Log: {log_path}")

    with open(log_path, "w") as log:
        try:
            # Step 1: phase_start — creates branch, scaffolds, adds project_status stub
            # NOTES.md was already written by the human's prior interactive /phase_start call
            await run_agent(
                prompt=load_command("phase_start") + f"\n\nARGUMENTS: {phase_id} {slug}",
                label="phase_start",
                log=log,
            )

            # If --spec-file provided, write its contents to NOTES.md
            if spec_file is not None:
                spec_path_arg = Path(spec_file)
                if not spec_path_arg.exists():
                    raise FileNotFoundError(f"--spec-file not found: {spec_file}")
                slug_fs = slug.replace("-", "_")
                notes_path = REPO / f"context/phases/{phase_id.lower()}_{slug_fs}/NOTES.md"
                notes_path.parent.mkdir(parents=True, exist_ok=True)
                notes_path.write_text(spec_path_arg.read_text())
                _log(f"[spec-file] Wrote {len(spec_path_arg.read_text())} chars to {notes_path}")
                log.write(f"[spec-file] Spec loaded from {spec_file}\n")

            # Step 2: implement — read spec from NOTES.md if it has real content
            slug_fs = slug.replace("-", "_")
            spec_path = REPO / f"context/phases/{phase_id.lower()}_{slug_fs}/NOTES.md"
            if spec_path.exists() and len(spec_path.read_text().strip()) > 100:
                spec_content = spec_path.read_text()
                impl_prompt = (
                    f"You are autonomously implementing Phase {phase_id} ({slug}).\n\n"
                    "IMPORTANT: Do NOT summarize, explain, or print instructions. "
                    "Your job is to WRITE CODE, CREATE FILES, and COMMIT changes using your tools.\n\n"
                    "Work through the spec below top to bottom:\n"
                    "1. Create or modify every file listed in the Scope section\n"
                    "2. Follow all implementation details exactly as specified\n"
                    "3. Commit after each logical unit of work (follow the Commit Plan if provided)\n"
                    "4. Run pytest after all code is written to confirm tests pass\n\n"
                    "Do not stop to ask for confirmation. Do not print what you are about to do — just do it.\n\n"
                    "=== SPEC ===\n\n"
                    + spec_content
                )
            else:
                impl_prompt = (
                    f"You are autonomously implementing Phase {phase_id} ({slug}). "
                    "Do NOT summarize or explain — write the actual code, create files, and commit. "
                    "Implement only what is in scope per context/project_status.md. "
                    "Commit after each task."
                )
            await run_agent(prompt=impl_prompt, label="implement", log=log)

            # Step 3: hard pytest gate — abort on test failure
            import datetime as _dt
            _pytest_start = _dt.datetime.now()
            _pytest_start_str = _pytest_start.strftime("%H:%M:%S")
            print(f"\n=== pytest gate === [started {_pytest_start_str}]", flush=True)
            log.write(f"\n=== pytest gate === [started {_pytest_start_str}]\n")
            r = subprocess.run(
                ["python", "-m", "pytest", "-q"],
                cwd=REPO,
                capture_output=True,
                text=True,
            )
            print(r.stdout, end="")
            log.write(r.stdout)
            _pytest_elapsed = _dt.datetime.now() - _pytest_start
            _pytest_secs = int(_pytest_elapsed.total_seconds())
            _pytest_elapsed_str = f"{_pytest_secs // 60}m {_pytest_secs % 60}s"
            if r.returncode != 0:
                log.write(r.stderr)
                raise RuntimeError(f"Tests failed:\n{r.stderr}")
            print(f"=== pytest gate DONE === [elapsed {_pytest_elapsed_str}]", flush=True)
            log.write(f"=== pytest gate DONE === [elapsed {_pytest_elapsed_str}]\n")

            # Step 4: phase_close — career docs, COMPLETE heading, /pr, push
            await run_agent(
                prompt=load_command("phase_close"),
                label="phase_close",
                log=log,
            )

            # Step 5 (optional): automatically open the PR via gh
            if auto_pr:
                _auto_gh_pr_create(phase_id, log)

            next_step = (
                "PR created automatically — review on GitHub."
                if auto_pr
                else "Next: review pr_draft.md, then run gh pr create."
            )
            _log(
                f"\n{'=' * 60}\n"
                f"Phase {phase_id} complete.\n"
                f"Log:      {log_path}\n"
                f"PR draft: {REPO / 'artifacts/pr_prepare/pr_draft.md'}\n"
                f"\n{next_step}\n"
            )

        except Exception as e:
            fail_path = LOG_DIR / f"FAILED_{phase_id}_{ts}.md"
            fail_path.write_text(
                f"# Phase {phase_id} failed\n\n"
                f"**Error:** {e}\n\n"
                f"**Log:** {log_path}\n"
            )
            _log(f"FAILED — {e}\nFailure report: {fail_path}", error=True)
            sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Autonomous phase orchestrator using Claude Agent SDK.",
        usage="python scripts/run_phase.py <PHASE_ID> <slug> [--spec-file PATH] [--auto-pr]",
    )
    parser.add_argument("phase_id", help="Phase identifier (e.g. WF7, A5)")
    parser.add_argument("slug", help="Phase slug (e.g. daily-analysis)")
    parser.add_argument(
        "--spec-file",
        metavar="PATH",
        default=None,
        help="Path to spec file; contents written to NOTES.md before implement step",
    )
    parser.add_argument(
        "--auto-pr",
        action="store_true",
        default=False,
        help="Automatically run 'gh pr create' after phase_close using pr_draft.md",
    )
    args = parser.parse_args()
    asyncio.run(main(args.phase_id, args.slug, spec_file=args.spec_file, auto_pr=args.auto_pr))
