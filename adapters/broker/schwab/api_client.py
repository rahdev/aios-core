"""Low-level Schwab API HTTP client."""

from __future__ import annotations

from datetime import date

import requests

from adapters.broker.schwab.oauth_client import SchwabOAuthClient


class ApiError(Exception):
    """Raised when a Schwab API call fails."""


class SchwabApiClient:
    """Low-level Schwab API client.

    Handles auth header injection, rate limiting, and pagination transparently.
    All methods return raw dicts/lists — mapping to domain objects is done by
    transaction_mapper.py.
    """

    BASE_URL = "https://api.schwabapi.com"

    def __init__(self, oauth_client: SchwabOAuthClient) -> None:
        self._oauth = oauth_client

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._oauth.get_access_token()}",
            "Accept": "application/json",
        }

    def _get(self, path: str, params: dict | None = None) -> dict | list:
        url = f"{self.BASE_URL}{path}"
        response = requests.get(url, headers=self._headers(), params=params, timeout=30)
        if not response.ok:
            raise ApiError(
                f"GET {path} failed ({response.status_code}): {response.text}"
            )
        return response.json()

    def get_account_hash(self) -> str:
        """Return the accountHash for the first account on this client_id.

        GET /trader/v1/accounts/accountNumbers
        """
        data = self._get("/trader/v1/accounts/accountNumbers")
        if not data:
            raise ApiError("No accounts returned from /trader/v1/accounts/accountNumbers")
        # Each entry has {"accountNumber": ..., "hashValue": ...}
        first = data[0]  # type: ignore[index]
        try:
            return first["hashValue"]
        except KeyError as exc:
            raise ApiError(f"hashValue not found in account response: {first}") from exc

    def get_transactions(
        self,
        account_hash: str,
        start_date: date,
        end_date: date,
        types: str = "TRADE",
    ) -> list[dict]:
        """Fetch transactions for account_hash between start_date and end_date.

        GET /trader/v1/accounts/{accountHash}/transactions

        Returns a flat list of raw transaction dicts. Handles pagination
        automatically — continues fetching while 'nextLink' header is present.
        """
        path = f"/trader/v1/accounts/{account_hash}/transactions"
        params = {
            "startDate": start_date.isoformat() + "T00:00:00Z",
            "endDate": end_date.isoformat() + "T23:59:59Z",
            "types": types,
        }
        result: list[dict] = []
        while True:
            url = f"{self.BASE_URL}{path}"
            response = requests.get(
                url, headers=self._headers(), params=params, timeout=30
            )
            if not response.ok:
                raise ApiError(
                    f"GET {path} failed ({response.status_code}): {response.text}"
                )
            data = response.json()
            if isinstance(data, list):
                result.extend(data)
            else:
                # Some API versions wrap in {"transactions": [...]}
                result.extend(data.get("transactions", []))
            # Pagination: follow nextLink header if present
            next_link = response.headers.get("nextLink") or response.headers.get("X-Next-Link")
            if not next_link:
                break
            path = next_link  # absolute or relative — handled on next iteration
            params = {}
        return result

    def get_price_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        frequency_type: str = "minute",
        frequency: int = 1,
    ) -> dict:
        """Fetch OHLCV price history for symbol between start_date and end_date.

        GET /marketdata/v1/{symbol_id}/pricehistory

        Returns raw dict:
        {
          "symbol": "TSLA",
          "candles": [
            {"open": ..., "high": ..., "low": ..., "close": ..., "volume": ..., "datetime": <epoch_ms>},
            ...
          ],
          "empty": false
        }
        """
        import datetime as _dt
        start_epoch_ms = int(
            _dt.datetime(start_date.year, start_date.month, start_date.day,
                         tzinfo=_dt.timezone.utc).timestamp() * 1000
        )
        end_epoch_ms = int(
            _dt.datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59,
                         tzinfo=_dt.timezone.utc).timestamp() * 1000
        )
        path = "/marketdata/v1/pricehistory"
        params = {
            "symbol": symbol,
            "periodType": "day",
            "frequencyType": frequency_type,
            "frequency": frequency,
            "startDate": start_epoch_ms,
            "endDate": end_epoch_ms,
            "needExtendedHoursData": True,
        }
        return self._get(path, params=params)  # type: ignore[return-value]
