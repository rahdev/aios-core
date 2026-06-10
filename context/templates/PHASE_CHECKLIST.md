# Phase Checklist

Use this checklist at three points: before starting a phase, during active development, and before opening a PR.

---

## Before Starting a Phase

- [ ] Previous phase is **implemented, tested, merged** to `integration`
- [ ] Previous phase is **promoted** to `develop` with CI green
- [ ] `context/project_status.md` marks the previous phase **Complete**
- [ ] `pytest -q` passes locally on `integration`
- [ ] Feature branch created from `develop`:
      ```
      git checkout develop && git pull
      git checkout -b feature/phase-[ID]-[slug]
      ```
- [ ] Session kickoff prepared using `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md`

---

## During Phase

- [ ] Only files listed in the **approved plan** are modified
- [ ] Any required deviation from the plan is **reported and approved** before proceeding
- [ ] No new external dependencies added (unless explicitly requested)
- [ ] Tests added for **every new behavior**; no behavior change without a test
- [ ] Invariants preserved:
  - [ ] Determinism (same inputs → same outputs)
  - [ ] Fail-closed (invalid input → abort, not best-effort)
  - [ ] Idempotency (re-run produces no change to already-processed data)
  - [ ] No raw data mutation (original CSV values preserved verbatim)
- [ ] No secrets in code, tests, or config files

---

## End of Phase (Before Opening PR)

- [ ] `pytest -q` passes with **0 failures**
- [ ] `context/project_status.md` updated: phase marked **Complete** with results
- [ ] `context/ARCHITECT_CONTEXT.md` updated if the data flow or schema changed
- [ ] PR opened using `.github/PULL_REQUEST_TEMPLATE.md`:
  - [ ] Summary written
  - [ ] Phase & Acceptance Criteria section filled
  - [ ] Testing / Verification section filled
  - [ ] Files Changed section filled
  - [ ] Phase Definition Reference filled
  - [ ] All **Architect Checkpoint** items checked
- [ ] PR title follows convention: `feat: Phase [ID] – [Phase Name]`
- [ ] Branch CI is green before requesting review
