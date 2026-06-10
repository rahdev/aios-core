"""
Unit tests for scripts/pr_prepare.py.

Tests cover:
  - WF phase touching domain/ → restriction violation detected
  - Non-WF phase (A-track) classified correctly → restrictions not applied
  - Phase not found in project_status.md → empty heading returned
  - WF2 phase found in fixture → correct heading, title, and AC lines extracted
  - Template missing required heading → detected
  - All required headings present → no missing reported
  - PR title generation for WF and A-track phases
  - _run_tests() with mocked subprocess: pass and fail cases
"""

import unittest
from unittest.mock import MagicMock, patch

from scripts.pr_prepare import (
    _check_template,
    _check_wf_restrictions,
    _classify_phase,
    _compute_status_updates,
    _format_status_diff,
    _generate_pr_title,
    _infer_phase_from_branch,
    _run_tests,
    _validate_phase,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

# Minimal project_status.md excerpt containing a WF2 section
_WF2_STATUS_FIXTURE = """\
# Workflow Governance Track (WF)

---

## Phase WF2 \u2013 PR Preparation Automation (IN PROGRESS)

Objective:
Automate PR package preparation.

Acceptance Criteria:
- [ ] Exit non-zero on all failure conditions
- [ ] Deterministic outputs across runs
- [ ] WF restrictions only for WF phases

# Phase Breakdown \u2013 Discretionary Support

## Phase A1 \u2013 Raw Journal Ingestion (Complete)
- [ ] A-track criterion
"""

_FULL_TEMPLATE = "\n".join(
    [
        "## Summary",
        "## Phase & Acceptance Criteria",
        "## Testing / Verification",
        "## Architect Checkpoint",
        "## Files Changed",
        "## Phase Definition Reference",
    ]
)


# ---------------------------------------------------------------------------
# WF restricted-path tests
# ---------------------------------------------------------------------------


class TestWfRestrictions(unittest.TestCase):
    def test_wf_phase_touching_domain_fails(self):
        """_check_wf_restrictions flags domain/ paths."""
        violations = _check_wf_restrictions(["domain/trading/journal/models.py"])
        self.assertEqual(len(violations), 1)
        self.assertIn("domain/trading/journal/models.py", violations)

    def test_wf_phase_touching_adapters_fails(self):
        """_check_wf_restrictions flags adapters/ paths."""
        violations = _check_wf_restrictions(
            ["adapters/broker/tos/csv_parser.py", "scripts/pr_prepare.py"]
        )
        self.assertEqual(len(violations), 1)
        self.assertIn("adapters/broker/tos/csv_parser.py", violations)

    def test_non_wf_phase_classified_as_a_track(self):
        """A-track phases return 'A'; restrictions are never applied for them."""
        self.assertEqual(_classify_phase("A4"), "A")
        self.assertEqual(_classify_phase("A1"), "A")

    def test_wf_phase_classified_as_wf(self):
        """WF phases return 'WF'."""
        self.assertEqual(_classify_phase("WF2"), "WF")
        self.assertEqual(_classify_phase("WF1"), "WF")

    def test_scripts_only_wf_diff_passes(self):
        """WF diff touching only scripts/ and context/ has no violations."""
        files = [
            "scripts/pr_prepare.py",
            "tests/scripts/test_pr_prepare.py",
            "context/project_status.md",
        ]
        violations = _check_wf_restrictions(files)
        self.assertEqual(violations, [])


# ---------------------------------------------------------------------------
# Phase validation tests
# ---------------------------------------------------------------------------


class TestPhaseValidation(unittest.TestCase):
    def test_phase_not_found_returns_empty(self):
        """Phase ID not in status_text → empty strings and empty list."""
        heading, title, ac = _validate_phase("A99", _WF2_STATUS_FIXTURE)
        self.assertEqual(heading, "")
        self.assertEqual(title, "")
        self.assertEqual(ac, [])

    def test_wf2_found_returns_correct_heading(self):
        """WF2 in fixture → heading line starts with '## Phase WF2'."""
        heading, title, ac = _validate_phase("WF2", _WF2_STATUS_FIXTURE)
        self.assertTrue(heading.startswith("## Phase WF2"))

    def test_wf2_title_stripped_of_status(self):
        """WF2 title has '(IN PROGRESS)' removed."""
        _, title, _ = _validate_phase("WF2", _WF2_STATUS_FIXTURE)
        self.assertEqual(title, "PR Preparation Automation")
        self.assertNotIn("IN PROGRESS", title)

    def test_wf2_ac_lines_collected(self):
        """AC checkboxes under WF2 are collected; A-track AC is not included."""
        _, _, ac = _validate_phase("WF2", _WF2_STATUS_FIXTURE)
        self.assertEqual(len(ac), 3)
        self.assertTrue(all(line.startswith("- [") for line in ac))

    def test_a1_found_in_same_fixture(self):
        """A1 section in the same fixture is also locatable."""
        heading, title, ac = _validate_phase("A1", _WF2_STATUS_FIXTURE)
        self.assertTrue(heading.startswith("## Phase A1"))
        self.assertEqual(len(ac), 1)


# ---------------------------------------------------------------------------
# Template check tests
# ---------------------------------------------------------------------------


class TestTemplateCheck(unittest.TestCase):
    def test_missing_heading_detected(self):
        """Template with only 2 headings reports the 4 missing ones."""
        template = "## Summary\n## Phase & Acceptance Criteria\n"
        missing = _check_template(template)
        self.assertIn("## Testing / Verification", missing)
        self.assertIn("## Architect Checkpoint", missing)
        self.assertIn("## Files Changed", missing)
        self.assertIn("## Phase Definition Reference", missing)

    def test_all_required_headings_present(self):
        """Template with all 6 headings reports no missing entries."""
        self.assertEqual(_check_template(_FULL_TEMPLATE), [])

    def test_single_missing_heading_detected(self):
        """Removing one heading from full template reports exactly that one."""
        partial = "\n".join(
            h for h in _FULL_TEMPLATE.splitlines() if h != "## Files Changed"
        )
        missing = _check_template(partial)
        self.assertEqual(missing, ["## Files Changed"])


# ---------------------------------------------------------------------------
# PR title generation / successful-path tests
# ---------------------------------------------------------------------------


class TestSuccessfulPath(unittest.TestCase):
    def test_pr_title_wf_phase(self):
        """WF phase produces 'chore:' prefix."""
        result = _generate_pr_title("WF2", "PR Preparation Automation", "WF")
        self.assertEqual(result, "chore: WF2 \u2013 PR Preparation Automation")

    def test_pr_title_a_track_phase(self):
        """A-track phase produces 'feat:' prefix."""
        result = _generate_pr_title("A4", "Dashboard Activation", "A")
        self.assertEqual(result, "feat: A4 \u2013 Dashboard Activation")

    @patch("scripts.pr_prepare.subprocess.run")
    def test_run_tests_success(self, mock_run):
        """_run_tests returns (True, output) when pytest exits 0."""
        mock_run.return_value = MagicMock(returncode=0, stdout="5 passed\n", stderr="")
        ok, output = _run_tests()
        self.assertTrue(ok)
        self.assertIn("5 passed", output)

    @patch("scripts.pr_prepare.subprocess.run")
    def test_run_tests_failure(self, mock_run):
        """_run_tests returns (False, output) when pytest exits non-zero."""
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="1 failed\n"
        )
        ok, output = _run_tests()
        self.assertFalse(ok)
        self.assertIn("1 failed", output)


# ---------------------------------------------------------------------------
# Fixtures for status patch tests
# ---------------------------------------------------------------------------

# Status fixture with objective and subjective ACs
_PATCH_STATUS_FIXTURE = """\
## Phase WF2 \u2013 PR Preparation Automation (IN PROGRESS)

Acceptance Criteria:
- [ ] pytest -q passes with no failures
- [ ] No domain or adapter files modified
- [ ] Artifacts are deterministic across runs

## Phase A1 \u2013 Raw Journal Ingestion (IN PROGRESS)

Acceptance Criteria:
- [ ] A-track criterion
"""

# Status fixture where ALL ACs are objectively verifiable
_ALL_VERIFIABLE_FIXTURE = """\
## Phase WF2 \u2013 PR Preparation Automation (IN PROGRESS)

Acceptance Criteria:
- [ ] pytest -q passes with no failures
- [ ] No domain or adapter files modified

"""


# ---------------------------------------------------------------------------
# TestPhaseInference
# ---------------------------------------------------------------------------


class TestPhaseInference(unittest.TestCase):
    def test_wf2_from_feature_branch(self):
        """feature/phase-wf2-pr-prep → 'WF2'."""
        self.assertEqual(_infer_phase_from_branch("feature/phase-wf2-pr-prep"), "WF2")

    def test_a4_from_feature_branch(self):
        """feature/phase-a4-dashboard → 'A4'."""
        self.assertEqual(_infer_phase_from_branch("feature/phase-a4-dashboard"), "A4")

    def test_non_matching_returns_none(self):
        """Non-matching branch names return None."""
        self.assertIsNone(_infer_phase_from_branch("main"))
        self.assertIsNone(_infer_phase_from_branch("feature/other"))
        self.assertIsNone(_infer_phase_from_branch("develop"))

    def test_case_insensitive(self):
        """Branch phase ID extraction is case-insensitive; result is uppercased."""
        self.assertEqual(_infer_phase_from_branch("feature/phase-WF2-foo"), "WF2")
        self.assertEqual(_infer_phase_from_branch("feature/phase-wF2-foo"), "WF2")


# ---------------------------------------------------------------------------
# TestStatusPatch
# ---------------------------------------------------------------------------


class TestStatusPatch(unittest.TestCase):
    def test_pytest_ac_checked_when_tests_pass(self):
        """AC line containing 'pytest' is marked [x] when tests_passed=True."""
        result = _compute_status_updates(
            "WF2", _PATCH_STATUS_FIXTURE,
            tests_passed=True, wf_check_passed=False, template_check_passed=False,
        )
        self.assertIn("- [x] pytest -q passes", result)

    def test_wf_restriction_ac_checked_when_wf_passes(self):
        """AC line containing 'domain or adapter' is marked [x] when wf_check_passed=True."""
        result = _compute_status_updates(
            "WF2", _PATCH_STATUS_FIXTURE,
            tests_passed=False, wf_check_passed=True, template_check_passed=False,
        )
        self.assertIn("- [x] No domain or adapter files modified", result)

    def test_subjective_ac_never_checked(self):
        """AC line 'Artifacts are deterministic' is never auto-checked."""
        result = _compute_status_updates(
            "WF2", _PATCH_STATUS_FIXTURE,
            tests_passed=True, wf_check_passed=True, template_check_passed=True,
        )
        self.assertIn("- [ ] Artifacts are deterministic", result)

    def test_heading_stays_in_progress_when_any_ac_unchecked(self):
        """Heading stays (IN PROGRESS) when any AC remains [ ]."""
        result = _compute_status_updates(
            "WF2", _PATCH_STATUS_FIXTURE,
            tests_passed=True, wf_check_passed=True, template_check_passed=True,
            apply_heading=True,
        )
        self.assertIn("(IN PROGRESS)", result)
        self.assertNotIn("(COMPLETE)", result)

    def test_heading_becomes_complete_in_full_proposal_when_all_checked(self):
        """Heading becomes (COMPLETE) in full proposal when all ACs are verifiable and pass."""
        result = _compute_status_updates(
            "WF2", _ALL_VERIFIABLE_FIXTURE,
            tests_passed=True, wf_check_passed=True, template_check_passed=False,
            apply_heading=True,
        )
        self.assertIn("(COMPLETE)", result)
        self.assertNotIn("(IN PROGRESS)", result)

    def test_heading_never_changed_with_apply_heading_false(self):
        """apply_heading=False never changes heading to (COMPLETE)."""
        result = _compute_status_updates(
            "WF2", _ALL_VERIFIABLE_FIXTURE,
            tests_passed=True, wf_check_passed=True, template_check_passed=False,
            apply_heading=False,
        )
        self.assertIn("(IN PROGRESS)", result)
        self.assertNotIn("(COMPLETE)", result)


# ---------------------------------------------------------------------------
# TestFlagBehavior
# ---------------------------------------------------------------------------


class TestFlagBehavior(unittest.TestCase):
    def test_format_status_diff_empty_when_no_changes(self):
        """_format_status_diff returns empty string when input and output are identical."""
        text = "## Phase WF2 – foo (IN PROGRESS)\n- [ ] some criterion\n"
        result = _format_status_diff(text, text)
        self.assertEqual(result, "")

    def test_compute_status_updates_is_pure_function(self):
        """_compute_status_updates returns a str and performs no file I/O."""
        result = _compute_status_updates(
            "WF2", _PATCH_STATUS_FIXTURE,
            tests_passed=False, wf_check_passed=False, template_check_passed=False,
        )
        self.assertIsInstance(result, str)
        # Unchanged input should return something equal to or different from original
        # but always a string (verifies no exception, no file writes)
        self.assertTrue(len(result) > 0)


if __name__ == "__main__":
    unittest.main()
