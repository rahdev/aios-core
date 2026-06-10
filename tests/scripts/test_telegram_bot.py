"""Unit tests for scripts/telegram_bot.py."""
import sys
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.telegram_bot import _format_status, _handle_command


def _pnl_data(realized=340.0, trades=12, wins=8, losses=4,
              avg_w=62.5, avg_l=-28.0, open_positions=None, fills=130, symbols=None):
    return {
        "date": "2026-04-29",
        "realized_pnl": realized,
        "trade_count": trades,
        "win_count": wins,
        "loss_count": losses,
        "avg_winner": avg_w,
        "avg_loser": avg_l,
        "open_positions": open_positions or [],
        "fill_count": fills,
        "symbols": symbols or ["TSLA"],
    }


class TestFormatStatus:
    def test_green_day_shows_positive_pnl(self):
        text = _format_status(_pnl_data(realized=340.0))
        assert "+$340.00" in text

    def test_red_day_shows_negative_pnl(self):
        text = _format_status(_pnl_data(realized=-215.50))
        assert "-$215.50" in text

    def test_open_position_shown_when_present(self):
        op = [{"symbol": "TSLA", "side": "LONG", "quantity": 200, "avg_entry": 371.20}]
        text = _format_status(_pnl_data(open_positions=op))
        assert "TSLA LONG 200sh" in text
        assert "371.20" in text

    def test_flat_shown_when_no_open_position(self):
        text = _format_status(_pnl_data(open_positions=[]))
        assert "flat" in text.lower()

    def test_no_fills_pre_market(self):
        text = _format_status(_pnl_data(realized=0, trades=0, wins=0, losses=0,
                                         avg_w=0, avg_l=0, fills=0, symbols=[]))
        assert "$0.00" in text
        assert "Fills: 0" in text


class TestHandleCommand:
    def test_status_returns_scorecard(self):
        data = _pnl_data()
        with mock.patch("scripts.telegram_bot.is_kill_switch_active", return_value=False), \
             mock.patch("scripts.telegram_bot._compute_intraday_pnl", return_value=data):
            reply = _handle_command("/status")
        assert "P&L" in reply
        assert "Trades" in reply

    def test_status_blocked_when_kill_switch_active(self):
        with mock.patch("scripts.telegram_bot.is_kill_switch_active", return_value=True):
            reply = _handle_command("/status")
        assert "kill switch" in reply.lower() or "STOP_TRADING" in reply

    def test_kills_inactive(self):
        with mock.patch("scripts.telegram_bot.is_kill_switch_active", return_value=False):
            reply = _handle_command("/kills")
        assert "inactive" in reply.lower() or "✅" in reply

    def test_kills_active(self):
        with mock.patch("scripts.telegram_bot.is_kill_switch_active", return_value=True):
            reply = _handle_command("/kills")
        assert "ACTIVE" in reply or "active" in reply.lower()

    def test_help_lists_commands(self):
        reply = _handle_command("/help")
        assert "/status" in reply
        assert "/kills" in reply

    def test_unknown_command(self):
        reply = _handle_command("/bogus")
        assert "Unknown" in reply or "unknown" in reply
