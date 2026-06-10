"""Tests for Schwab OAuth client."""

import time
from unittest.mock import MagicMock, patch

import pytest

from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_client(
    client_id: str = "test_id",
    client_secret: str = "test_secret",
    refresh_token: str = "test_refresh",
) -> SchwabOAuthClient:
    return SchwabOAuthClient(
        client_id=client_id,
        client_secret=client_secret,
        refresh_token=refresh_token,
    )


def _mock_token_response(access_token: str = "access_abc", expires_in: int = 1800):
    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.json.return_value = {
        "access_token": access_token,
        "expires_in": expires_in,
        "refresh_token": "new_refresh_xyz",
    }
    return mock_resp


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestGetAccessToken:

    def test_calls_refresh_endpoint(self):
        client = _make_client()
        with patch("requests.post", return_value=_mock_token_response()) as mock_post:
            token = client.get_access_token()
        assert token == "access_abc"
        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args
        assert SchwabOAuthClient.TOKEN_URL in call_kwargs[0]
        assert call_kwargs[1]["data"]["grant_type"] == "refresh_token"
        assert call_kwargs[1]["data"]["refresh_token"] == "test_refresh"

    def test_token_cached_within_ttl(self):
        client = _make_client()
        with patch("requests.post", return_value=_mock_token_response()) as mock_post:
            token1 = client.get_access_token()
            token2 = client.get_access_token()  # should NOT call requests.post again
        assert token1 == token2 == "access_abc"
        assert mock_post.call_count == 1

    def test_expired_token_triggers_refresh(self):
        client = _make_client()
        with patch("requests.post", return_value=_mock_token_response()) as mock_post:
            client.get_access_token()
            # Force expiry
            client._token_expires_at = time.time() - 1
            client.get_access_token()
        assert mock_post.call_count == 2

    def test_failed_refresh_raises_oauth_error(self):
        client = _make_client()
        mock_resp = MagicMock()
        mock_resp.ok = False
        mock_resp.status_code = 401
        mock_resp.text = "Unauthorized"
        with patch("requests.post", return_value=mock_resp):
            with pytest.raises(OAuthError, match="Token refresh failed"):
                client.get_access_token()


class TestFromEnv:

    def test_loads_from_env(self, monkeypatch):
        monkeypatch.setenv("SCHWAB_CLIENT_ID", "env_id")
        monkeypatch.setenv("SCHWAB_CLIENT_SECRET", "env_secret")
        monkeypatch.setenv("SCHWAB_REFRESH_TOKEN", "env_refresh")
        client = SchwabOAuthClient.from_env()
        assert client._client_id == "env_id"
        assert client._client_secret == "env_secret"
        assert client._refresh_token == "env_refresh"

    def test_missing_client_id_raises(self, monkeypatch):
        monkeypatch.delenv("SCHWAB_CLIENT_ID", raising=False)
        monkeypatch.setenv("SCHWAB_CLIENT_SECRET", "sec")
        monkeypatch.setenv("SCHWAB_REFRESH_TOKEN", "tok")
        with pytest.raises(OAuthError, match="SCHWAB_CLIENT_ID"):
            SchwabOAuthClient.from_env()

    def test_missing_refresh_token_raises(self, monkeypatch):
        monkeypatch.setenv("SCHWAB_CLIENT_ID", "id")
        monkeypatch.setenv("SCHWAB_CLIENT_SECRET", "sec")
        monkeypatch.delenv("SCHWAB_REFRESH_TOKEN", raising=False)
        with pytest.raises(OAuthError, match="SCHWAB_REFRESH_TOKEN"):
            SchwabOAuthClient.from_env()


class TestRefreshTokenPersistence:
    """Verify that new refresh tokens are written back to .env after each refresh."""

    def test_set_key_called_when_refresh_token_in_response(self, tmp_path):
        env_file = tmp_path / ".env"
        env_file.write_text("SCHWAB_REFRESH_TOKEN=old_refresh\n")
        client = SchwabOAuthClient(
            client_id="id",
            client_secret="secret",
            refresh_token="old_refresh",
            env_path=env_file,
        )
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "access_token": "new_acc",
            "refresh_token": "new_ref",
            "expires_in": 1800,
        }
        with patch("requests.post", return_value=mock_resp):
            with patch("dotenv.set_key") as mock_set_key:
                client.get_access_token()
        mock_set_key.assert_called_once_with(
            str(env_file), "SCHWAB_REFRESH_TOKEN", "new_ref"
        )
        assert client._refresh_token == "new_ref"

    def test_set_key_not_called_when_no_refresh_token_in_response(self, tmp_path):
        env_file = tmp_path / ".env"
        env_file.write_text("SCHWAB_REFRESH_TOKEN=old_refresh\n")
        client = SchwabOAuthClient(
            client_id="id",
            client_secret="secret",
            refresh_token="old_refresh",
            env_path=env_file,
        )
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "access_token": "new_acc",
            "expires_in": 1800,
            # No "refresh_token" key
        }
        with patch("requests.post", return_value=mock_resp):
            with patch("dotenv.set_key") as mock_set_key:
                client.get_access_token()
        mock_set_key.assert_not_called()

    def test_set_key_not_called_when_env_path_is_none(self):
        client = SchwabOAuthClient(
            client_id="id",
            client_secret="secret",
            refresh_token="old_refresh",
            env_path=None,
        )
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "access_token": "new_acc",
            "refresh_token": "new_ref",
            "expires_in": 1800,
        }
        with patch("requests.post", return_value=mock_resp):
            with patch("dotenv.set_key") as mock_set_key:
                client.get_access_token()
        mock_set_key.assert_not_called()

    def test_set_key_not_called_when_env_file_does_not_exist(self, tmp_path):
        env_file = tmp_path / ".env"
        # Intentionally do NOT create the file
        client = SchwabOAuthClient(
            client_id="id",
            client_secret="secret",
            refresh_token="old_refresh",
            env_path=env_file,
        )
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "access_token": "new_acc",
            "refresh_token": "new_ref",
            "expires_in": 1800,
        }
        with patch("requests.post", return_value=mock_resp):
            with patch("dotenv.set_key") as mock_set_key:
                client.get_access_token()
        mock_set_key.assert_not_called()

    def test_from_env_wires_env_path(self, monkeypatch, tmp_path):
        env_file = tmp_path / ".env"
        env_file.write_text("SCHWAB_REFRESH_TOKEN=env_refresh\n")
        monkeypatch.setenv("SCHWAB_CLIENT_ID", "env_id")
        monkeypatch.setenv("SCHWAB_CLIENT_SECRET", "env_secret")
        monkeypatch.setenv("SCHWAB_REFRESH_TOKEN", "env_refresh")
        client = SchwabOAuthClient.from_env(env_path=env_file)
        assert client._env_path == env_file


class TestExchangeAuthCode:

    def test_exchanges_code_for_tokens(self):
        client = _make_client()
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "access_token": "new_access",
            "refresh_token": "new_refresh",
            "expires_in": 1800,
        }
        with patch("requests.post", return_value=mock_resp):
            result = client.exchange_auth_code("auth_code_123", "https://127.0.0.1")
        assert result["refresh_token"] == "new_refresh"

    def test_failed_exchange_raises_oauth_error(self):
        client = _make_client()
        mock_resp = MagicMock()
        mock_resp.ok = False
        mock_resp.status_code = 400
        mock_resp.text = "Bad Request"
        with patch("requests.post", return_value=mock_resp):
            with pytest.raises(OAuthError, match="Auth code exchange failed"):
                client.exchange_auth_code("bad_code", "https://127.0.0.1")
