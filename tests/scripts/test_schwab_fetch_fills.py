"""Unit tests for OAuth failure alerting in scripts/schwab_fetch_fills.py."""
import sys
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest


class TestOAuthFailureTelegram:
    def test_oauth_error_sends_telegram_before_exit(self, monkeypatch):
        """OAuthError in from_env → _send_telegram_alert called once with correct message and sys.exit(1)."""
        from adapters.broker.schwab.oauth_client import OAuthError
        import scripts.schwab_fetch_fills as mod

        telegram_calls = []

        def fake_alert(text: str) -> None:
            telegram_calls.append(text)

        monkeypatch.setattr(mod, "_send_telegram_alert", fake_alert)
        monkeypatch.setattr(
            mod.SchwabOAuthClient,
            "from_env",
            mock.MagicMock(side_effect=OAuthError("refresh token expired")),
        )
        # Provide a default --date arg so argparse doesn't read sys.argv
        monkeypatch.setattr(sys, "argv", ["schwab_fetch_fills.py", "--date", "2026-01-15"])

        with pytest.raises(SystemExit) as exc_info:
            mod.main()

        assert exc_info.value.code == 1
        assert len(telegram_calls) == 1
        assert "schwab_fetch_fills" in telegram_calls[0]

    def test_missing_telegram_creds_does_not_raise(self, monkeypatch):
        """Missing TELEGRAM creds → _send_telegram_alert runs without raising."""
        from adapters.broker.schwab.oauth_client import OAuthError
        import scripts.schwab_fetch_fills as mod

        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
        monkeypatch.setattr(
            mod.SchwabOAuthClient,
            "from_env",
            mock.MagicMock(side_effect=OAuthError("refresh token expired")),
        )
        monkeypatch.setattr(sys, "argv", ["schwab_fetch_fills.py", "--date", "2026-01-15"])

        # Should exit 1 without any Telegram-related exception propagating
        with pytest.raises(SystemExit) as exc_info:
            mod.main()

        assert exc_info.value.code == 1
