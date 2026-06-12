# aios-core — Claude Code Operating Guide

This repository is the **domain-agnostic infrastructure layer** for the aios platform.
Domain repos (`aios-domain-*`) depend on this as a library.

---

## Non-negotiable invariants

1. **No domain logic** — `src/aios/` must contain zero business logic specific to trading,
   VA claims, real estate, or any other domain. If it belongs to a domain, it belongs in a
   domain repo.

2. **No hardcoded personal identifiers** — No `/Users/<name>`, usernames, account IDs,
   GitHub handles, or machine-specific paths in any source file, script, or doc.
   - Use `Path.home()` for the user's home directory
   - Require caller-supplied values for anything user-specific (repo owner, label prefix, etc.)
   - Use generic placeholders in docstrings: `owner/repo`, `/path/to/repo`, `com.example`

3. **No secrets in git** — `.env` must never be committed. No tokens, passwords, or API keys
   in any file.

4. **Branching policy**
   - New branches from `develop`: `git checkout -b feature/<slug>`
   - Flow: `feature/*` → `develop` → `main`
   - No direct commits to `develop` or `main` (PRs only)

5. **No new external dependencies without explicit approval** — keep the dependency surface
   minimal. Current required deps: `sqlalchemy>=2.0`.

6. **All code must be domain-agnostic and portable** — a developer on any machine with any
   username must be able to clone and run without editing source files.

---

## How to run

```bash
# From next-gen-dev/ workspace
source .venv/bin/activate
pip install -e aios-core

# Tests
pytest -v
```

## Scripts

Generator scripts in `scripts/` produce boilerplate for domain repos:

```bash
# Generate autonomous agent jobs for a domain repo
python scripts/init_agent_jobs.py \
  --repo-name   aios-domain-example \
  --repo-path   /path/to/aios-domain-example \
  --github-repo owner/aios-domain-example \
  --label-prefix com.example.myagent \
  --log-dir-name myagent-logs \
  --output-dir   /path/to/aios-domain-example/scripts

# Generate GitHub Actions CI workflow
python scripts/init_ci.py \
  --repo-name      aios-domain-example \
  --github-repo    owner/aios-domain-example \
  --aios-core-repo owner/aios-core \
  --output-dir     /path/to/aios-domain-example/.github/workflows
```

## Definition of done (for any change)

- [ ] Tests added/updated and passing (`pytest -v`)
- [ ] No domain-specific logic introduced in `src/`
- [ ] No hardcoded personal paths, usernames, or account IDs
- [ ] No new external dependency unless explicitly approved
- [ ] No secrets committed
