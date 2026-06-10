"""Schwab OAuth 2.0 token lifecycle management."""

from __future__ import annotations

import os
import time
from base64 import b64encode
from pathlib import Path

import dotenv
import requests


class OAuthError(Exception):
    """Raised when OAuth token operations fail."""


class SchwabOAuthClient:
    """Manages Schwab OAuth 2.0 token lifecycle.

    Handles token refresh automatically. access_token is cached until
    expiry so repeated calls within a run do not re-hit the token endpoint.

    When env_path is provided (or resolved via from_env), any new refresh_token
    returned by the token endpoint is persisted back to the .env file via
    dotenv.set_key(), keeping the token chain alive across pipeline runs.
    """

    TOKEN_URL = "https://api.schwabapi.com/v1/oauth/token"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        env_path: Path | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._env_path = env_path
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "SchwabOAuthClient":
        """Load credentials from environment variables.

        Reads: SCHWAB_CLIENT_ID, SCHWAB_CLIENT_SECRET, SCHWAB_REFRESH_TOKEN.
        Raises OAuthError if any required variable is missing.

        env_path defaults to the repo root .env file (three parents up from this
        file). Pass an explicit Path to override, e.g. for testing.
        """
        missing = [
            var
            for var in ("SCHWAB_CLIENT_ID", "SCHWAB_CLIENT_SECRET", "SCHWAB_REFRESH_TOKEN")
            if not os.getenv(var)
        ]
        if missing:
            raise OAuthError(
                f"Missing required environment variables: {', '.join(missing)}. "
                "Run scripts/schwab_auth.py for initial setup."
            )
        resolved_env_path = env_path or Path(__file__).resolve().parents[3] / ".env"
        return cls(
            client_id=os.environ["SCHWAB_CLIENT_ID"],
            client_secret=os.environ["SCHWAB_CLIENT_SECRET"],
            refresh_token=os.environ["SCHWAB_REFRESH_TOKEN"],
            env_path=resolved_env_path,
        )

    def _basic_auth_header(self) -> str:
        credentials = f"{self._client_id}:{self._client_secret}"
        return "Basic " + b64encode(credentials.encode()).decode()

    def get_access_token(self) -> str:
        """Return a valid access_token, refreshing if expired or not yet fetched."""
        if self._access_token and time.time() < self._token_expires_at - 30:
            return self._access_token
        self._refresh_access_token()
        return self._access_token  # type: ignore[return-value]

    def _refresh_access_token(self) -> None:
        response = requests.post(
            self.TOKEN_URL,
            headers={"Authorization": self._basic_auth_header()},
            data={
                "grant_type": "refresh_token",
                "refresh_token": self._refresh_token,
            },
            timeout=30,
        )
        if not response.ok:
            raise OAuthError(
                f"Token refresh failed ({response.status_code}): {response.text}"
            )
        data = response.json()
        self._access_token = data["access_token"]
        expires_in = data.get("expires_in", 1800)
        self._token_expires_at = time.time() + expires_in
        if "refresh_token" in data and self._env_path and self._env_path.exists():
            self._refresh_token = data["refresh_token"]
            dotenv.set_key(str(self._env_path), "SCHWAB_REFRESH_TOKEN", data["refresh_token"])

    def exchange_auth_code(self, auth_code: str, redirect_uri: str) -> dict:
        """One-time: exchange authorization code for initial tokens.

        Returns dict with access_token, refresh_token, expires_in.
        Used by scripts/schwab_auth.py for initial setup only.
        """
        response = requests.post(
            self.TOKEN_URL,
            headers={"Authorization": self._basic_auth_header()},
            data={
                "grant_type": "authorization_code",
                "code": auth_code,
                "redirect_uri": redirect_uri,
            },
            timeout=30,
        )
        if not response.ok:
            raise OAuthError(
                f"Auth code exchange failed ({response.status_code}): {response.text}"
            )
        return response.json()
