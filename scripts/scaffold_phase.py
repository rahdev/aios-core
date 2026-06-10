#!/usr/bin/env python3
"""Scaffold a new phase working directory under context/phases/<id>_<slug>/.

Usage:
    python scripts/scaffold_phase.py --phase A4 --name "Dashboard Activation"
    python scripts/scaffold_phase.py --phase A4 --name "Dashboard Activation" --force
    python scripts/scaffold_phase.py --phase A4 --name "Dashboard Activation" --no-next-steps
        (dry run — prints target path, writes nothing)

Creates context/phases/a4_dashboard_activation/ with four template files:
    README.md       — phase objective, scope, AC, result
    DECISIONS.md    — architectural decision log
    NOTES.md        — scratch space for working notes
    TEST_PLAN.md    — test files, test cases, edge cases
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[scaffold_phase] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

_TEMPLATES = {
    "README.md": """\
# Phase {phase} – {name}

## Objective
<!-- Copy from context/project_status.md Phase {phase} section -->

## Scope
<!-- What is in scope for this phase -->

## Out of scope
<!-- What is explicitly NOT in scope -->

## Acceptance criteria
<!-- Copy AC from context/project_status.md Phase {phase} section -->
- [ ] [AC 1]
- [ ] [AC 2]

## Result
<!-- What should be true after this phase is complete -->
""",
    "DECISIONS.md": """\
# Phase {phase} – {name}: Architectural Decisions

Record significant architectural decisions and their rationale here.
Promote notes from NOTES.md to this file when a decision is stable.

---

<!-- Template for each entry:

## Decision [N] – [Short Title]
**Date:** YYYY-MM-DD
**Context:** Why this decision needed to be made.
**Options considered:** What alternatives were evaluated.
**Decision:** What was chosen.
**Rationale:** Why this option was selected.
**Consequences:** What changes or constraints follow from this decision.

-->
""",
    "NOTES.md": """\
# Phase {phase} – {name}: Working Notes

Scratch space for notes, observations, and in-progress thinking.
Promote stable decisions to DECISIONS.md.

---
""",
    "TEST_PLAN.md": """\
# Phase {phase} – {name}: Test Plan

## New / modified test files
<!-- List each test file to add or modify -->
- `tests/...`

## Test cases
<!-- Describe each test case: file, class/function name, what behavior it verifies -->

| Test | Behavior verified |
|---|---|
| `TestXxx.test_yyy` | [what it checks] |

## Edge cases and regressions
<!-- Failure modes, boundary conditions, regressions to cover -->
- [ ] [Edge case 1]
- [ ] [Edge case 2]
""",
}


def _slugify(name: str) -> str:
    """Convert a phase name to a filesystem-safe slug."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower())
    return slug.strip("_")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scaffold a phase working directory under context/phases/.",
    )
    parser.add_argument("--phase", required=True, help="Phase ID (e.g. A4)")
    parser.add_argument("--name", required=True, help="Phase name (e.g. 'Dashboard Activation')")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing files (default: abort if directory exists)",
    )
    parser.add_argument(
        "--no-next-steps",
        action="store_true",
        help="Dry run: print target path and exit without writing any files.",
    )
    args = parser.parse_args()

    slug = _slugify(args.name)
    dir_name = f"{args.phase.lower()}_{slug}"
    target = ROOT / "context" / "phases" / dir_name

    if args.no_next_steps:
        _log(f"Dry run — no files written. Would scaffold: context/phases/{dir_name}/")
        return

    if target.exists() and not args.force:
        _log(f"ERROR: {target} already exists. Use --force to overwrite.", error=True)
        sys.exit(1)

    target.mkdir(parents=True, exist_ok=True)

    created = []
    for filename, template in _TEMPLATES.items():
        path = target / filename
        if path.exists() and not args.force:
            _log(f"  SKIP  {path.relative_to(ROOT)} (already exists)")
            continue
        path.write_text(template.format(phase=args.phase, name=args.name))
        created.append(filename)
        _log(f"  WRITE {path.relative_to(ROOT)}")

    _log(f"Scaffolded {len(created)} file(s) in context/phases/{dir_name}/")
    _log("Next steps:")
    _log(f"  1. Fill in README.md from context/project_status.md Phase {args.phase} section")
    _log(f"  2. Fill in TEST_PLAN.md before implementation begins")
    _log(
        f"  3. Create branch:\n"
        f"       git checkout develop && git pull\n"
        f"       git checkout -b feature/phase-{args.phase.lower()}-{slug}"
    )


if __name__ == "__main__":
    main()
