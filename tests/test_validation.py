"""Tests for aios.validation.engine."""

import json
from pathlib import Path

import pytest

from aios.validation.engine import validate_against_file, validate_against_schema


SAMPLE_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "score": {"type": "number"},
        "status": {"type": "string", "enum": ["PASS", "FAIL"]},
    },
    "required": ["name", "status"],
    "additionalProperties": False,
}


class TestValidateAgainstSchema:
    def test_valid_data(self):
        ok, err = validate_against_schema({"name": "test", "status": "PASS"}, SAMPLE_SCHEMA)
        assert ok
        assert err is None

    def test_missing_required(self):
        ok, err = validate_against_schema({"name": "test"}, SAMPLE_SCHEMA)
        assert not ok
        assert err is not None

    def test_bad_enum(self):
        ok, err = validate_against_schema({"name": "x", "status": "UNKNOWN"}, SAMPLE_SCHEMA)
        assert not ok

    def test_extra_field_blocked(self):
        ok, err = validate_against_schema(
            {"name": "x", "status": "PASS", "extra": "bad"}, SAMPLE_SCHEMA
        )
        assert not ok


class TestValidateAgainstFile:
    def test_missing_file_returns_error(self, tmp_path):
        ok, err = validate_against_file({}, tmp_path / "nonexistent.schema.json")
        assert not ok
        assert "not found" in (err or "").lower()

    def test_gate_decision_schema(self):
        schema_path = (
            Path(__file__).parent.parent
            / "src/aios/schemas/gate_decision.schema.json"
        )
        if not schema_path.exists():
            pytest.skip("schema file not present")
        valid = {
            "decision": "ALLOW",
            "confidence": 0.9,
            "reasoning": "looks good",
            "timestamp": "2026-06-09T12:00:00+00:00",
        }
        ok, err = validate_against_file(valid, schema_path)
        assert ok, err
