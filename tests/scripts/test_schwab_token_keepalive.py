"""Unit tests for scripts/schwab_token_keepalive.py — no live API calls."""
import sys
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest

import scripts.schwab_token_keepalive as mod


class TestTokenKeepalive:
    def test_success_exits_zero(self, monkeypatch, capsys):
        """Successful token refresh prints 'token OK' and does not call sys.exit."""
        mock_client = mock.MagicMock()
        mock_client.get_access_token.return_value = "tok"

        monkeypatch.setattr(mod, "SchwabOAuthClient", mock.MagicMock(from_env=mock.MagicMock(return_value=mock_client)))

        with mock.patch.object(sys, "exit") as mock_exit:
            mod.main()
            mock_exit.assert_not_called()

        captured = capsys.readouterr()
        assert "token OK" in captured.out

    def test_oauth_error_sends_telegram_and_exits_one(self, monkeypatch):
        """OAuthError → _send_telegram called once and sys.exit(1) called."""
        from adapters.broker.schwab.oauth_client import OAuthError

        mock_client = mock.MagicMock()
        mock_client.get_access_token.side_effect = OAuthError("token expired")

        monkeypatch.setattr(mod, "SchwabOAuthClient", mock.MagicMock(from_env=mock.MagicMock(return_value=mock_client)))
        monkeypatch.setattr(mod, "OAuthError", OAuthError)
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot123")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "chat456")

        telegram_calls = []

        def fake_send(text: str) -> None:
            telegram_calls.append(text)

        monkeypatch.setattr(mod, "_send_telegram", fake_send)

        with pytest.raises(SystemExit) as exc_info:
            mod.main()

        assert exc_info.value.code == 1
        assert len(telegram_calls) == 1
        assert "OAuth Token Expired" in telegram_calls[0]

    def test_missing_telegram_creds_does_not_raise(self, monkeypatch):
        """Missing TELEGRAM creds → _send_telegram called but no exception propagates."""
        from adapters.broker.schwab.oauth_client import OAuthError

        mock_client = mock.MagicMock()
        mock_client.get_access_token.side_effect = OAuthError("token expired")

        monkeypatch.setattr(mod, "SchwabOAuthClient", mock.MagicMock(from_env=mock.MagicMock(return_value=mock_client)))
        monkeypatch.setattr(mod, "OAuthError", OAuthError)
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

        # _send_telegram should not raise even with no creds
        with pytest.raises(SystemExit) as exc_info:
            mod.main()

        # Only SystemExit(1) should propagate — not any Telegram-related exception
        assert exc_info.value.code == 1
