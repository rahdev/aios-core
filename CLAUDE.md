# Core Agent OS — Claude Code Operating Guide (CLAUDE.md)

This repository is a **governed execution engine** (Core OS) with **domain adapters** (Trading/SaaS/CRE).
Claude Code should help implement tasks **without breaking safety, determinism, or auditability**.

## Non‑negotiable invariants

1) **Advisory-only** (Trading/CRE)
- The system may generate analysis and a trade/no-trade *gate*, but must not place trades or commit capital.
- The assistant must not use prescriptive language (avoid: “you should”, “I recommend”, guarantees).

2) **Fail-closed**
- Any invalid or missing inputs/outputs must result in a safe outcome (e.g., `BLOCK` / abort) with a clear audit record.

3) **Schema-first I/O**
- All external/AI outputs MUST be validated against JSON schemas.
- If output cannot be validated, convert to `BLOCK` (do not retry with “best effort” parsing in production paths).

4) **Deterministic replay**
- Jobs must run off a saved, immutable input snapshot for that run.
- If any live data is fetched, it must be saved and then consumed from the saved snapshot.

5) **Auditability**
- Append-only audit events for each job step.
- Persist input + output artifacts keyed by a deterministic hash.

6) **Kill switch wins**
- If `config/STOP_TRADING` exists, trading jobs must abort immediately and safely.
- Kill switch check must occur near the beginning of the job lifecycle.

7) **No secrets in git**
- `.env` must never be committed.
- Never log secrets or tokens.

8) **Branching & Release Policy (Invariant)**
- New branches must be created from `develop`
- `integration` may contain unstable merged work from other in-flight feature branches
- `develop` represents stable staging and must pass tests + invariants before merging to `main`
- `main` represents production only
- Version tags are created only on `main`
- No direct commits to `develop` or `main` (PRs only)

## Repo mental model

- `core_os/` — cross-domain primitives (runner, schemas, audit, safety, utils)
- `domain/` — broker-agnostic domain models and business logic (Fill, Trade, FIFO engine)
- `adapters/` — domain-specific orchestration using Core OS primitives
- `scripts/` — entrypoints for humans/automation (CLI utilities)
- `artifacts/` — outputs and audit artifacts (**never committed**)
- `config/` — runtime config (kill switch lives here; not committed except templates)
- `context/` — governance docs, phase templates, and phase working directories

## How to run

```bash
source .venv/bin/activate
pytest -v
# Journal workflow (A-track)
python scripts/journal_import.py --file data/input/fills.csv --account <ACCOUNT>
python scripts/journal_derive_trades.py
# Higher-level runner / replay
python scripts/run_trading_daily.py --symbol TSLA --price 250.0
python scripts/replay_trading_daily.py --date 2026-02-10
```

## Definition of done (for any change)

- [ ] Tests added/updated and passing (`pytest -v`)
- [ ] Schemas updated if I/O changed
- [ ] Audit events include new step(s) if behavior changed
- [ ] Replay still works (same saved input → same decision) for deterministic paths
- [ ] No new external dependency unless explicitly requested
- [ ] No new side effects unless explicitly requested
- [ ] No secrets added; `.gitignore` protects artifacts and env files

### A-track additional requirements (enforced, not optional)

Any A-track phase that touches external data or the journal pipeline must satisfy:

- [ ] **Schema gate** — any external API response (broker, market data, AI) is validated against a JSON schema in `schemas/` before any field is accessed. Failure → explicit `MappingError` or `BLOCK`, never a silent skip or KeyError.
- [ ] **Audit event** — any step that modifies the journal or writes an artifact emits an append-only audit event via `core_os/`. The event must include: step name, input hash, output path, timestamp.
- [ ] **Kill switch check** — any script that is or could become part of an automated pipeline checks `config/STOP_TRADING` at entry and aborts immediately if present.
- [ ] **Deterministic input snapshot** — if live data is fetched (API, broker), the raw response is saved to `artifacts/` before any transformation. Downstream steps read from the saved snapshot, never re-fetch.

> **WF-track phases** (docs/scripts only): the A-track requirements above do not apply.
> WF changes must not touch `domain/`, `adapters/`, `core_os/`, or `schemas/`.

## Architect Checkpoint

Every PR must include a completed Architect Checkpoint before merge.
The checklist is embedded in `.github/PULL_REQUEST_TEMPLATE.md` and the
reusable template lives at `context/architect_checkpoint_template.md`.

## Two-machine development model

This project runs on two machines with distinct roles:

**MacBook (development)** — all file edits, commits, PRs, governance commands
(`/promote`, `/promote_done`, `/pr`). Also runs the journal_backup launchd job
(rsyncs `data/` from Mac Mini daily). Never edit files directly on Mac Mini.

**Mac Mini (production)** — runs 24/7 daemons (setup_detector, daily_update,
morning_report) and headless `run_phase.py` agent sessions.
After a headless run completes, Mac Mini does one thing: `git push`.

**Code flow:** MacBook → GitHub → Mac Mini (via `git pull`). Never the other
direction except `git push` after headless `run_phase.py` runs.

**After every headless run on Mac Mini:**
1. Mac Mini: `git push`
2. Mac Mini: run `gh pr create` with the printed command (draft lives on Mini)
3. MacBook: `git pull` to sync, review PR on GitHub, merge when ready

## Preferred workflow with Claude Code

1) **Prime**: Read `CLAUDE.md` + relevant `context/` docs; summarize constraints + current task.
2) **Plan**: Propose a small plan and the exact files/patches.
3) **Implement**: Apply minimal diffs, add tests, run tests locally.
4) **Verify**: Provide commands + expected output and confirm invariants are preserved.

### Phase governance checklist

**Phase start**
- [ ] Branch from `develop`: `git checkout -b feature/phase-<ID>-<slug>`
- [ ] Confirm scope and AC in `context/project_status.md`

**During**
- [ ] Implement, test, iterate; keep `context/project_status.md` scope current as work evolves

**Before opening PR (on the feature branch)**
- [ ] Career docs commit (separate commit, same branch, before running `/pr`):
      update `career/case_study_log.md`, `career/resume.md`,
      `career/resume_executive.md`, `career/client_proposal.md`,
      `career/client_proposal_executive.md`
- [ ] Mark phase heading `(COMPLETE)` in `context/project_status.md` and commit —
      once this PR merges, the phase is done; no follow-up commit needed
- [ ] Run `/pr --apply-status --no-tests` — validates WF paths, applies remaining
      objective AC checkboxes to `project_status.md`, generates
      `artifacts/pr_prepare/pr_draft.md`, and prints the `gh pr create` command.
      Omit `--no-tests` to run pytest inside the command instead.
- [ ] Review `artifacts/pr_prepare/pr_draft.md`; verify any `[ ]` items that need
      manual confirmation before checking off
- [ ] Run the printed `gh pr create` command when satisfied

**After merge**
- No follow-up commits needed — career docs, COMPLETE heading, and AC checkboxes
  were all included in the PR branch.

## Safety language rules (must comply)

- Do not give financial advice.
- Do not promise returns or imply certainty.
- Do not use “you should” / “I recommend”.
- Use neutral phrasing: “The system would classify…”, “The gate result is…”.
