#!/usr/bin/env python3
"""Validate the current git diff against phase governance rules.

Usage:
    python scripts/pr_prepare.py --phase WF2
    python scripts/pr_prepare.py --phase WF2 --base integration
    python scripts/pr_prepare.py --phase WF2 --base integration --no-tests
    python scripts/pr_prepare.py --phase WF2 --base integration --no-tests --check-template
    python scripts/pr_prepare.py --phase WF2 --base integration --no-tests --check-template --apply-status

Writes to artifacts/pr_prepare/ (or --out-dir):
    pr_title.txt                -- Convention-based PR title (chore/feat: PHASE – Title)
    validation_report.md        -- Structured validation results for downstream use
    proposed_status_patch.diff  -- Unified diff of proposed project_status.md changes

PR body generation is handled by the /pr command, which reads the validation
report and the full diff to produce a description grounded in actual code changes.

--apply-status applies only objective AC checkbox edits to project_status.md.
It does NOT mark the phase heading (COMPLETE) — that requires manual verification.

Exit non-zero on:
    - No diff detected against base branch
    - Phase not found in context/project_status.md
    - WF phase touching restricted paths (domain/, adapters/, core_os/, schemas/)
    - pytest failure (unless --no-tests)
    - Template missing required headings (when --check-template)
"""

import argparse
import difflib
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[pr_prepare] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

_WF_RESTRICTED = ("domain/", "adapters/", "core_os/schemas/", "core_os/audit/", "schemas/")

_REQUIRED_TEMPLATE_HEADINGS = [
    "## Summary",
    "## Phase & Acceptance Criteria",
    "## Testing / Verification",
    "## Architect Checkpoint",
    "## Files Changed",
    "## Phase Definition Reference",
]

# ---------------------------------------------------------------------------
# Rule table for objective AC checkbox verification.
# Each entry: (keywords_in_ac_line, validator_flag_name)
# A keyword match is case-insensitive against the full AC line text.
# ---------------------------------------------------------------------------
_AC_RULES = [
    (("pytest", "test_pr_prepare"), "tests_passed"),
    (("template", "heading"), "template_check_passed"),
    (("domain", "adapter", "restricted", "core_os", "schema"), "wf_check_passed"),
]


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def _collect_diff(base):
    """Return (sorted_file_list, full_diff_text) against base branch."""
    subprocess.run(
        ["git", "fetch"],
        capture_output=True,
        cwd=ROOT,
    )  # ignore failure — offline or no remote is fine

    files_result = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    files = sorted(f for f in files_result.stdout.splitlines() if f.strip())

    diff_result = subprocess.run(
        ["git", "diff", f"{base}...HEAD"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    return files, diff_result.stdout


# ---------------------------------------------------------------------------
# Phase validation
# ---------------------------------------------------------------------------


def _validate_phase(phase_id, status_text):
    """Return (heading_line, title, ac_lines) or ('', '', []) if not found."""
    lines = status_text.splitlines()
    pattern = re.compile(rf"^## Phase {re.escape(phase_id)}\b")

    heading_line = ""
    title = ""
    ac_lines = []
    in_phase = False

    for line in lines:
        if not in_phase:
            if pattern.match(line):
                heading_line = line
                # Extract title: text after en-dash or hyphen, strip trailing (STATUS)
                if "\u2013" in line:
                    title_part = line.split("\u2013", 1)[1].strip()
                elif " - " in line:
                    title_part = line.split(" - ", 1)[1].strip()
                else:
                    title_part = ""
                title = re.sub(r"\s*\([^)]+\)\s*$", "", title_part).strip()
                in_phase = True
        else:
            # Stop at next section heading
            if line.startswith("## ") or line.startswith("# "):
                break
            if line.startswith("- ["):
                ac_lines.append(line)

    return heading_line, title, ac_lines


# ---------------------------------------------------------------------------
# Phase classification
# ---------------------------------------------------------------------------


def _classify_phase(phase_id):
    """Return 'WF' for governance phases, 'A' for A-track (or other)."""
    return "WF" if phase_id.upper().startswith("WF") else "A"


# ---------------------------------------------------------------------------
# Phase inference from branch name (for testability; not called from main())
# ---------------------------------------------------------------------------


def _infer_phase_from_branch(branch_name):
    """Extract phase ID from feature/phase-<id>-<slug> branch names.

    Returns uppercase phase ID (e.g. 'WF2', 'A4') or None if not matched.
    Not called from main() — phase inference is the /pr command's responsibility.
    """
    m = re.search(r"feature/phase-([a-zA-Z0-9]+)-", branch_name, re.IGNORECASE)
    return m.group(1).upper() if m else None


# ---------------------------------------------------------------------------
# WF restricted-path guard
# ---------------------------------------------------------------------------


def _check_wf_restrictions(files):
    """Return files that violate WF restricted-path rules."""
    return [f for f in files if any(f.startswith(p) for p in _WF_RESTRICTED)]


# ---------------------------------------------------------------------------
# Status update helpers
# ---------------------------------------------------------------------------


def _compute_status_updates(
    phase_id, status_text, tests_passed, wf_check_passed, template_check_passed,
    apply_heading=True,
):
    """Return updated status_text with surgical, rule-based AC checkbox changes.

    Only marks checkboxes [x] for criteria objectively verified by the validator.
    Subjective ACs (e.g. "Artifacts are deterministic") are never auto-checked.

    apply_heading=True: also propose (IN PROGRESS) → (COMPLETE) if ALL ACs are [x].
    apply_heading=False: checkbox-only changes; heading is never touched.
      Use apply_heading=False when writing back to disk (--apply-status).
      Use apply_heading=True when computing the proposed diff for display.

    wf_check_passed should be False for A-track phases (restriction is N/A).
    Idempotent: already-[x] lines are not re-processed.
    Preserves trailing newline.
    """
    validator_flags = {
        "tests_passed": tests_passed,
        "wf_check_passed": wf_check_passed,
        "template_check_passed": template_check_passed,
    }

    lines = status_text.splitlines()
    pattern = re.compile(rf"^## Phase {re.escape(phase_id)}\b")

    result = []
    in_phase = False

    for line in lines:
        if not in_phase:
            if pattern.match(line):
                in_phase = True
                result.append(line)
            else:
                result.append(line)
        else:
            if line.startswith("## ") or line.startswith("# "):
                in_phase = False
                result.append(line)
            elif line.startswith("- [ ]"):
                lower = line.lower()
                checked = False
                for keywords, flag_name in _AC_RULES:
                    if any(kw in lower for kw in keywords):
                        if validator_flags.get(flag_name):
                            checked = True
                        break
                result.append("- [x]" + line[5:] if checked else line)
            else:
                result.append(line)

    updated = "\n".join(result) + ("\n" if status_text.endswith("\n") else "")

    # Optionally update heading to (COMPLETE) — only if ALL ACs under phase are [x]
    if apply_heading:
        _, _, ac_lines = _validate_phase(phase_id, updated)
        all_checked = ac_lines and all(l.startswith("- [x]") for l in ac_lines)
        if all_checked:
            updated = re.sub(
                rf"(## Phase {re.escape(phase_id)}\b.*?)\(IN PROGRESS\)",
                r"\1(COMPLETE)",
                updated,
                count=1,
            )

    return updated


def _format_status_diff(original, updated):
    """Return unified diff string between original and updated status_text.

    Returns empty string if there are no changes.
    """
    diff = difflib.unified_diff(
        original.splitlines(keepends=True),
        updated.splitlines(keepends=True),
        fromfile="context/project_status.md (original)",
        tofile="context/project_status.md (proposed)",
    )
    return "".join(diff)


# ---------------------------------------------------------------------------
# Test execution
# ---------------------------------------------------------------------------


def _run_tests():
    """Run pytest -q. Return (passed, combined_output)."""
    result = subprocess.run(
        ["python", "-m", "pytest", "-q"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    return result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------------------
# Template validation
# ---------------------------------------------------------------------------


def _check_template(template_text):
    """Return list of required headings missing from the template."""
    lines = template_text.splitlines()
    return [h for h in _REQUIRED_TEMPLATE_HEADINGS if h not in lines]


# ---------------------------------------------------------------------------
# PR title (convention-based, deterministic)
# ---------------------------------------------------------------------------


def _generate_pr_title(phase_id, title, phase_type):
    prefix = "chore" if phase_type == "WF" else "feat"
    return f"{prefix}: {phase_id} \u2013 {title}"


def _generate_validation_report(
    phase_id,
    phase_type,
    files,
    wf_violations,
    test_ok,
    no_tests,
    missing_headings,
    check_template,
):
    wf_applicable = phase_type == "WF"
    violation_text = (
        "\n".join(f"  - {f}" for f in wf_violations) if wf_violations else "  NONE"
    )
    missing_text = (
        "\n".join(f"  - {h}" for h in missing_headings)
        if missing_headings
        else "  NONE"
    )
    file_list = "\n".join(f"  {f}" for f in files)

    if no_tests:
        test_section = "## Test Execution\n- Skipped: YES"
    else:
        test_section = (
            f"## Test Execution\n"
            f"- Skipped: NO\n"
            f"- Result: {'PASSED' if test_ok else 'FAILED'}"
        )

    return (
        f"# PR Validation Report \u2014 Phase {phase_id}\n\n"
        f"## Phase\n"
        f"- Found: YES\n"
        f"- Type: {phase_type}\n\n"
        f"## WF Restriction Check\n"
        f"- Applicable: {'YES' if wf_applicable else 'NO'}\n"
        f"- Violations:\n{violation_text}\n\n"
        f"{test_section}\n\n"
        f"## Template Check\n"
        f"- Checked: {'YES' if check_template else 'NO'}\n"
        f"- Missing headings:\n{missing_text}\n\n"
        f"## Files in diff ({len(files)})\n"
        f"{file_list}\n"
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Validate the current git diff against phase governance rules.",
    )
    parser.add_argument("--phase", required=True, help="Phase ID (e.g. WF2, A4)")
    parser.add_argument(
        "--base",
        default="integration",
        help="Base branch for diff (default: integration)",
    )
    parser.add_argument(
        "--out-dir",
        default="artifacts/pr_prepare",
        help="Output directory (default: artifacts/pr_prepare)",
    )
    parser.add_argument(
        "--no-tests", action="store_true", help="Skip pytest execution"
    )
    parser.add_argument(
        "--check-template",
        action="store_true",
        help="Validate required headings in .github/PULL_REQUEST_TEMPLATE.md",
    )
    parser.add_argument(
        "--apply-status",
        action="store_true",
        help=(
            "Apply objective AC checkbox edits to project_status.md. "
            "Does NOT mark the phase heading (COMPLETE) — that requires manual verification."
        ),
    )
    parser.add_argument(
        "--bypass-wf-path",
        metavar="PATH",
        action="append",
        default=[],
        help=(
            "Exempt a specific file from the WF restricted-path check "
            "(documented exception; logged in validation report). "
            "Repeat for multiple files."
        ),
    )
    args = parser.parse_args()

    phase_id = args.phase
    out_dir = ROOT / args.out_dir

    # ── 1. Collect diff ──────────────────────────────────────────────────────
    _log(f"[1/7] Collecting diff against {args.base}...")
    files, diff_text = _collect_diff(args.base)
    if not files:
        _log(f"  FAIL  No diff detected against {args.base}.", error=True)
        sys.exit(1)
    _log(f"  OK    {len(files)} file(s) changed")

    # ── 2. Validate phase ────────────────────────────────────────────────────
    _log(f"[2/7] Validating phase {phase_id} in project_status.md...")
    status_path = ROOT / "context" / "project_status.md"
    status_text = status_path.read_text()
    heading_line, title, ac_lines = _validate_phase(phase_id, status_text)
    if not heading_line:
        _log(f"  FAIL  Phase {phase_id} not found in context/project_status.md", error=True)
        sys.exit(1)
    _log(f"  OK    Found: {heading_line}")

    # ── 3. Classify & WF restriction check ──────────────────────────────────
    phase_type = _classify_phase(phase_id)
    _log(f"[3/7] Phase type: {phase_type}")
    wf_violations = []
    if phase_type == "WF":
        wf_violations = _check_wf_restrictions(files)
        bypassed = [v for v in wf_violations if v in args.bypass_wf_path]
        hard_violations = [v for v in wf_violations if v not in args.bypass_wf_path]
        if hard_violations:
            _log("  FAIL  WF restricted-path violation(s):", error=True)
            for v in hard_violations:
                _log(f"          {v}", error=True)
            sys.exit(1)
        if bypassed:
            for v in bypassed:
                _log(f"  BYPASS (documented exception): {v}")
            wf_violations = []   # clear so AC patch sees no violations
        if not hard_violations and not bypassed:
            _log("  OK    No restricted-path violations")
    else:
        _log("  INFO  WF restriction check N/A for A-track phase")

    # ── 4. Template check ────────────────────────────────────────────────────
    template_path = ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"
    template_text = template_path.read_text()
    missing_headings = []
    if args.check_template:
        _log("[4/7] Checking PR template headings...")
        missing_headings = _check_template(template_text)
        if missing_headings:
            _log("  FAIL  Missing required headings:", error=True)
            for h in missing_headings:
                _log(f"          {h}", error=True)
            sys.exit(1)
        _log(f"  OK    All {len(_REQUIRED_TEMPLATE_HEADINGS)} required headings present")
    else:
        _log("[4/7] Template check skipped (use --check-template to enable)")

    # ── 5. Run tests ─────────────────────────────────────────────────────────
    test_ok = True
    test_output = ""
    if args.no_tests:
        _log("[5/7] Tests skipped (--no-tests)")
    else:
        _log("[5/7] Running pytest -q...")
        test_ok, test_output = _run_tests()
        status = "OK   " if test_ok else "FAIL "
        _log(f"  {status} pytest {'passed' if test_ok else 'FAILED'}")
        if not test_ok:
            _log(test_output, error=True)
            sys.exit(1)

    # ── 6. Compute proposed project_status.md patch ──────────────────────────
    _log("[6/7] Computing proposed project_status.md patch...")

    # wf_check_passed: True only for WF phases with zero violations
    wf_check_passed = phase_type == "WF" and not wf_violations
    # template_check_passed: only if --check-template was used and passed
    template_check_passed = args.check_template and not missing_headings

    # Full proposal (checkboxes + heading) → for proposed_status_patch.diff
    full_proposal = _compute_status_updates(
        phase_id, status_text, test_ok, wf_check_passed, template_check_passed,
        apply_heading=True,
    )
    # Checkbox-only (heading excluded) → for --apply-status write
    checkbox_only = _compute_status_updates(
        phase_id, status_text, test_ok, wf_check_passed, template_check_passed,
        apply_heading=False,
    )

    patch_diff = _format_status_diff(status_text, full_proposal)
    patch_content = patch_diff if patch_diff else "# No changes proposed\n"

    if args.apply_status:
        if checkbox_only != status_text:
            status_path.write_text(checkbox_only)
            _log("  OK    Applied objective AC checkbox edits to project_status.md")
            _log("        (Heading COMPLETE not applied — verify manually)")
        else:
            _log("  INFO  No objective AC checkbox changes to apply")
    else:
        _log("  INFO  Patch proposed but not applied (use --apply-status to apply)")

    # ── 7. Write artifacts ───────────────────────────────────────────────────
    _log("[7/7] Writing artifacts...")
    pr_title = _generate_pr_title(phase_id, title, phase_type)
    validation_report = _generate_validation_report(
        phase_id,
        phase_type,
        files,
        wf_violations,
        test_ok,
        args.no_tests,
        missing_headings,
        args.check_template,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pr_title.txt").write_text(pr_title + "\n")
    (out_dir / "validation_report.md").write_text(validation_report)
    (out_dir / "proposed_status_patch.diff").write_text(patch_content)

    _log(f"  WRITE {args.out_dir}/pr_title.txt")
    _log(f"  WRITE {args.out_dir}/validation_report.md")
    _log(f"  WRITE {args.out_dir}/proposed_status_patch.diff")
    _log(f"PR title: {pr_title}")
    _log("Validation complete. Run /pr to generate the PR description.")


if __name__ == "__main__":
    main()
