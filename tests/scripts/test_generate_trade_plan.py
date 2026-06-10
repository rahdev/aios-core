"""Unit tests for scripts/generate_trade_plan.py — no live DB or API calls."""

import json
import sys
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest

from scripts.generate_trade_plan import (
    DRY_RUN_FIXTURE,
    SYSTEM_PROMPT,
    _build_user_prompt,
    _format_eod_telegram,
    _format_premarket_telegram,
    _get_dry_run_plan,
    _load_schema,
    _parse_claude_response,
    _validate_trade_plan,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------


def _valid_plan(trade_date: str = "2026-05-07") -> dict:
    return _get_dry_run_plan(trade_date)


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


class TestSchemaValidation:
    def test_valid_plan_passes(self):
        schema = _load_schema()
        plan = _valid_plan()
        assert _validate_trade_plan(plan, schema) is True

    def test_missing_required_field_fails(self):
        schema = _load_schema()
        plan = _valid_plan()
        del plan["market_state"]
        assert _validate_trade_plan(plan, schema) is False

    def test_invalid_entry_type_fails(self):
        """entry_type must be Fade or Pullback — Responsive is rejected."""
        schema = _load_schema()
        plan = _valid_plan()
        plan["setups"][0]["entry_type"] = "Responsive"
        assert _validate_trade_plan(plan, schema) is False

    def test_invalid_rank_fails(self):
        schema = _load_schema()
        plan = _valid_plan()
        plan["setups"][0]["rank"] = "FIRST"
        assert _validate_trade_plan(plan, schema) is False

    def test_invalid_direction_fails(self):
        schema = _load_schema()
        plan = _valid_plan()
        plan["setups"][0]["direction"] = "NEUTRAL"
        assert _validate_trade_plan(plan, schema) is False

    def test_empty_setups_fails(self):
        schema = _load_schema()
        plan = _valid_plan()
        plan["setups"] = []
        assert _validate_trade_plan(plan, schema) is False

    def test_too_many_setups_fails(self):
        """Schema enforces maxItems: 3 on setups."""
        schema = _load_schema()
        plan = _valid_plan()
        setup = plan["setups"][0].copy()
        setup["rank"] = "TERTIARY"
        plan["setups"] = plan["setups"] + [setup, setup]  # 4 setups
        assert _validate_trade_plan(plan, schema) is False

    def test_null_optional_fields_allowed(self):
        schema = _load_schema()
        plan = _valid_plan()
        plan["no_trade_zone_low"] = None
        plan["no_trade_zone_high"] = None
        plan["no_trade_reason"] = None
        plan["key_shift"] = None
        assert _validate_trade_plan(plan, schema) is True

    def test_missing_opening_scenarios_fails(self):
        schema = _load_schema()
        plan = _valid_plan()
        del plan["opening_scenarios"]
        assert _validate_trade_plan(plan, schema) is False

    def test_additional_properties_rejected(self):
        """Schema uses additionalProperties: false at top level."""
        schema = _load_schema()
        plan = _valid_plan()
        plan["extra_field"] = "should fail"
        assert _validate_trade_plan(plan, schema) is False


# ---------------------------------------------------------------------------
# Claude response parsing
# ---------------------------------------------------------------------------


class TestParseClaudeResponse:
    def test_raw_json(self):
        plan = _valid_plan()
        raw = json.dumps(plan)
        result = _parse_claude_response(raw)
        assert result["market_state"] == plan["market_state"]

    def test_strips_json_code_fence(self):
        plan = _valid_plan()
        raw = "```json\n" + json.dumps(plan) + "\n```"
        result = _parse_claude_response(raw)
        assert result["market_state"] == plan["market_state"]

    def test_strips_plain_code_fence(self):
        plan = _valid_plan()
        raw = "```\n" + json.dumps(plan) + "\n```"
        result = _parse_claude_response(raw)
        assert result["market_state"] == plan["market_state"]

    def test_invalid_json_raises(self):
        with pytest.raises((json.JSONDecodeError, ValueError)):
            _parse_claude_response("not json at all")


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------


class TestBuildUserPrompt:
    def test_includes_symbol_and_date(self):
        levels = DRY_RUN_FIXTURE["levels"]
        signals = DRY_RUN_FIXTURE["market_state_signals"]
        prompt = _build_user_prompt("TSLA", "2026-05-07", "eod", levels, signals)
        assert "TSLA" in prompt
        assert "2026-05-07" in prompt

    def test_includes_fade_instruction(self):
        """Prompt must remind Claude to use Fade not Responsive."""
        levels = DRY_RUN_FIXTURE["levels"]
        signals = DRY_RUN_FIXTURE["market_state_signals"]
        prompt = _build_user_prompt("TSLA", "2026-05-07", "eod", levels, signals)
        assert "Fade" in prompt
        assert "Responsive" not in prompt or "Never use" in prompt

    def test_contains_market_signals(self):
        levels = DRY_RUN_FIXTURE["levels"]
        signals = DRY_RUN_FIXTURE["market_state_signals"]
        prompt = _build_user_prompt("TSLA", "2026-05-07", "eod", levels, signals)
        assert "atr_expansion_ratio" in prompt

    def test_parses_setup_types_json(self):
        """setup_types stored as JSON string should be parsed in prompt."""
        levels = DRY_RUN_FIXTURE["levels"]
        signals = DRY_RUN_FIXTURE["market_state_signals"]
        prompt = _build_user_prompt("TSLA", "2026-05-07", "eod", levels, signals)
        # Should not have raw JSON string artifacts from setup_types
        assert '"[\\"trap\\"' not in prompt


# ---------------------------------------------------------------------------
# Telegram formatting
# ---------------------------------------------------------------------------


class TestFormatEodTelegram:
    def test_includes_symbol_and_date(self):
        plan = _valid_plan()
        msg = _format_eod_telegram("TSLA", "2026-05-07", plan)
        assert "TSLA" in msg
        assert "2026-05-07" in msg

    def test_includes_primary_setup(self):
        plan = _valid_plan()
        msg = _format_eod_telegram("TSLA", "2026-05-07", plan)
        assert "PRIMARY" in msg

    def test_includes_no_trade_zone(self):
        plan = _valid_plan()
        msg = _format_eod_telegram("TSLA", "2026-05-07", plan)
        assert "No-trade" in msg
        assert "$382.00" in msg

    def test_includes_opening_scenarios(self):
        plan = _valid_plan()
        msg = _format_eod_telegram("TSLA", "2026-05-07", plan)
        assert "Open high" in msg
        assert "Open low" in msg
        assert "Gap" in msg

    def test_no_trade_zone_omitted_when_none(self):
        plan = _valid_plan()
        plan["no_trade_zone_low"] = None
        plan["no_trade_zone_high"] = None
        plan["no_trade_reason"] = None
        msg = _format_eod_telegram("TSLA", "2026-05-07", plan)
        assert "No-trade" not in msg

    def test_entry_type_shown(self):
        plan = _valid_plan()
        msg = _format_eod_telegram("TSLA", "2026-05-07", plan)
        # Both setups use Fade
        assert "Fade" in msg


class TestFormatPremarketTelegram:
    def test_includes_premarket_header(self):
        plan = _valid_plan()
        msg = _format_premarket_telegram("TSLA", "2026-05-07", plan)
        assert "Premarket Update" in msg

    def test_includes_key_shift_when_set(self):
        plan = _valid_plan()
        plan["key_shift"] = "Gap down 2% — PDL now primary level"
        msg = _format_premarket_telegram("TSLA", "2026-05-07", plan)
        assert "Key shift" in msg
        assert "Gap down" in msg

    def test_key_shift_omitted_when_none(self):
        plan = _valid_plan()
        plan["key_shift"] = None
        msg = _format_premarket_telegram("TSLA", "2026-05-07", plan)
        assert "Key shift" not in msg


# ---------------------------------------------------------------------------
# System prompt — entry type enforcement
# ---------------------------------------------------------------------------


class TestSystemPrompt:
    def test_system_prompt_forbids_responsive(self):
        assert "NEVER use" in SYSTEM_PROMPT
        assert "Responsive" in SYSTEM_PROMPT

    def test_system_prompt_defines_fade(self):
        assert "Fade" in SYSTEM_PROMPT

    def test_system_prompt_defines_pullback(self):
        assert "Pullback" in SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Kill switch
# ---------------------------------------------------------------------------


class TestKillSwitch:
    def test_kill_switch_blocks_execution(self, tmp_path, monkeypatch):
        """If kill switch is active, main() should abort."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan.is_kill_switch_active", lambda: True
        )
        with pytest.raises(SystemExit) as exc_info:
            from scripts.generate_trade_plan import main
            with mock.patch("sys.argv", ["generate_trade_plan.py", "--mode", "eod"]):
                main()
        assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# run_eod / run_premarket: fail-closed cases
# ---------------------------------------------------------------------------


class TestRunEodFailClosed:
    def test_no_levels_exits_cleanly(self, monkeypatch):
        """No levels in DB → return without exception."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels", lambda *a, **kw: []
        )
        from scripts.generate_trade_plan import run_eod
        # Should not raise
        run_eod("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)

    def test_no_market_signals_exits_cleanly(self, monkeypatch):
        """No market signals in DB → return without exception."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels",
            lambda *a, **kw: DRY_RUN_FIXTURE["levels"],
        )
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_market_state_signals",
            lambda *a, **kw: None,
        )
        from scripts.generate_trade_plan import run_eod
        run_eod("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)

    def test_claude_api_error_exits_cleanly(self, monkeypatch):
        """Claude API error → return without Telegram."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels",
            lambda *a, **kw: DRY_RUN_FIXTURE["levels"],
        )
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_market_state_signals",
            lambda *a, **kw: DRY_RUN_FIXTURE["market_state_signals"],
        )
        def _raise_api_error(*a, **kw):
            raise RuntimeError("API down")

        monkeypatch.setattr(
            "scripts.generate_trade_plan._call_claude_api",
            _raise_api_error,
        )
        telegram_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._send_telegram",
            lambda *a, **kw: telegram_calls.append(a),
        )
        from scripts.generate_trade_plan import run_eod
        run_eod("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)
        assert telegram_calls == [], "Telegram should not be sent on API error"

    def test_schema_validation_failure_blocks_telegram(self, monkeypatch):
        """Invalid Claude response → no Telegram, no DB write."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels",
            lambda *a, **kw: DRY_RUN_FIXTURE["levels"],
        )
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_market_state_signals",
            lambda *a, **kw: DRY_RUN_FIXTURE["market_state_signals"],
        )
        invalid_plan = {"market_state": "ok"}  # missing required fields
        monkeypatch.setattr(
            "scripts.generate_trade_plan._call_claude_api",
            lambda *a, **kw: json.dumps(invalid_plan),
        )
        telegram_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._send_telegram",
            lambda *a, **kw: telegram_calls.append(a),
        )
        db_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._upsert_trade_plan",
            lambda *a, **kw: db_calls.append(a),
        )
        from scripts.generate_trade_plan import run_eod
        run_eod("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)
        assert telegram_calls == [], "Telegram must not be sent on schema failure"
        assert db_calls == [], "DB must not be written on schema failure"

    def test_successful_eod_writes_db_and_sends_telegram(self, monkeypatch):
        """Happy path: valid response → DB write + Telegram."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels",
            lambda *a, **kw: DRY_RUN_FIXTURE["levels"],
        )
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_market_state_signals",
            lambda *a, **kw: DRY_RUN_FIXTURE["market_state_signals"],
        )
        plan = _valid_plan()
        monkeypatch.setattr(
            "scripts.generate_trade_plan._call_claude_api",
            lambda *a, **kw: json.dumps(plan),
        )
        db_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._upsert_trade_plan",
            lambda *a, **kw: db_calls.append(a),
        )
        telegram_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._send_telegram",
            lambda *a, **kw: telegram_calls.append(a),
        )
        from scripts.generate_trade_plan import run_eod
        run_eod("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)
        assert len(db_calls) == 1
        assert len(telegram_calls) == 1


class TestRunPremarketFailClosed:
    def test_no_levels_exits_cleanly(self, monkeypatch):
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels", lambda *a, **kw: []
        )
        from scripts.generate_trade_plan import run_premarket
        run_premarket("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)

    def test_falls_back_to_eod_signals(self, monkeypatch):
        """Premarket falls back to eod signals if premarket signals missing."""
        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_levels",
            lambda *a, **kw: DRY_RUN_FIXTURE["levels"],
        )
        call_modes = []

        def _mock_signals(symbol, trade_date, mode):
            call_modes.append(mode)
            if mode == "premarket":
                return None
            return DRY_RUN_FIXTURE["market_state_signals"]

        monkeypatch.setattr(
            "scripts.generate_trade_plan._read_market_state_signals",
            _mock_signals,
        )
        plan = _valid_plan()
        monkeypatch.setattr(
            "scripts.generate_trade_plan._call_claude_api",
            lambda *a, **kw: json.dumps(plan),
        )
        monkeypatch.setattr("scripts.generate_trade_plan._upsert_trade_plan", lambda *a, **kw: None)
        monkeypatch.setattr("scripts.generate_trade_plan._send_telegram", lambda *a, **kw: None)

        from scripts.generate_trade_plan import run_premarket
        run_premarket("TSLA", "2026-05-07", "key", "tok", "cid", dry_run=False)
        assert "premarket" in call_modes
        assert "eod" in call_modes


# ---------------------------------------------------------------------------
# Dry-run (no side effects)
# ---------------------------------------------------------------------------


class TestDryRun:
    def test_dry_run_eod_no_api_call(self, monkeypatch, capsys):
        api_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._call_claude_api",
            lambda *a, **kw: api_calls.append(a) or "{}",
        )
        from scripts.generate_trade_plan import run_eod
        run_eod("TSLA", "2026-05-07", "", "", "", dry_run=True)
        assert api_calls == [], "API must not be called in dry-run"

    def test_dry_run_eod_no_telegram(self, monkeypatch):
        telegram_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._send_telegram",
            lambda *a, **kw: telegram_calls.append(a),
        )
        from scripts.generate_trade_plan import run_eod
        run_eod("TSLA", "2026-05-07", "", "", "", dry_run=True)
        assert telegram_calls == []

    def test_dry_run_premarket_no_db_write(self, monkeypatch):
        db_calls = []
        monkeypatch.setattr(
            "scripts.generate_trade_plan._upsert_trade_plan",
            lambda *a, **kw: db_calls.append(a),
        )
        from scripts.generate_trade_plan import run_premarket
        run_premarket("TSLA", "2026-05-07", "", "", "", dry_run=True)
        assert db_calls == []
