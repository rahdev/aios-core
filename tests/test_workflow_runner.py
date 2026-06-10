"""Tests for aios.workflows.runner — the core workflow executor."""

from pathlib import Path
from typing import Any

import pytest

from aios.safety.kill_switch import activate, deactivate
from aios.workflows.runner import WorkflowRunner
from aios.workflows.result import WorkflowResult


def _allow_fn(data: dict[str, Any]) -> dict[str, Any]:
    from aios.utils.dates import utc_now_iso
    return {"decision": "ALLOW", "confidence": 0.9, "reasoning": "ok", "timestamp": utc_now_iso()}


def _block_fn(data: dict[str, Any]) -> dict[str, Any]:
    from aios.utils.dates import utc_now_iso
    return {"decision": "BLOCK", "confidence": 1.0, "reasoning": "no", "timestamp": utc_now_iso()}


def _error_fn(data: dict[str, Any]) -> dict[str, Any]:
    raise RuntimeError("agent exploded")


def _none_fn(data: dict[str, Any]) -> None:
    return None


class TestWorkflowRunner:
    def test_successful_allow(self, tmp_path):
        runner = WorkflowRunner("test", artifacts_base=tmp_path)
        result = runner.run({"x": 1}, _allow_fn)
        assert result.success
        assert result.is_allowed
        assert not result.is_blocked

    def test_fail_closed_on_agent_error(self, tmp_path):
        runner = WorkflowRunner("test", artifacts_base=tmp_path)
        result = runner.run({"x": 1}, _error_fn)
        assert not result.success
        assert result.is_blocked
        assert "agent exploded" in (result.error or "")

    def test_fail_closed_on_none_return(self, tmp_path):
        runner = WorkflowRunner("test", artifacts_base=tmp_path)
        result = runner.run({"x": 1}, _none_fn)
        assert not result.success
        assert result.is_blocked

    def test_kill_switch_aborts(self, tmp_path):
        sentinel = tmp_path / "STOP"
        activate(sentinel)
        try:
            runner = WorkflowRunner("test", kill_switch_path=sentinel, artifacts_base=tmp_path)
            result = runner.run({"x": 1}, _allow_fn)
            assert result.aborted
            assert not result.success
        finally:
            deactivate(sentinel)

    def test_input_hash_is_deterministic(self, tmp_path):
        runner = WorkflowRunner("test", artifacts_base=tmp_path)
        r1 = runner.run({"a": 1, "b": 2}, _allow_fn)
        r2 = runner.run({"b": 2, "a": 1}, _allow_fn)
        assert r1.input_hash == r2.input_hash

    def test_schema_validation_blocks_bad_output(self, tmp_path):
        schema_path = (
            Path(__file__).parent.parent
            / "src/aios/schemas/gate_decision.schema.json"
        )
        if not schema_path.exists():
            pytest.skip("schema file not present")

        def bad_fn(data):
            return {"wrong_key": "oops"}

        runner = WorkflowRunner("test", output_schema_path=schema_path, artifacts_base=tmp_path)
        result = runner.run({"x": 1}, bad_fn)
        assert not result.success
        assert result.is_blocked
