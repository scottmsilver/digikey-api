"""Thin HTTP wrapper around the DigiKey API.

Injects the bearer token and required DigiKey headers, retries once on 401 and
429, and maps error statuses to a clean :class:`ApiError`.
"""

from __future__ import annotations

import time
from typing import Callable

import httpx

from .auth import get_client_credentials_token, summarize_error
from .config import Settings


class ApiError(Exception):
    """A non-success response from the DigiKey API. ``.status`` is the HTTP code."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class DigiKeyClient:
    def __init__(self, settings: Settings, token_provider: Callable[[], str] | None = None):
        self.s = settings
        self._token = token_provider or (lambda: get_client_credentials_token(settings))
        self._http = httpx.Client(base_url=settings.api_host, timeout=30)

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token()}",
            "X-DIGIKEY-Client-Id": self.s.client_id,
            "X-DIGIKEY-Locale-Site": self.s.locale_site,
            "X-DIGIKEY-Locale-Language": self.s.locale_language,
            "X-DIGIKEY-Locale-Currency": self.s.locale_currency,
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, *, params=None, json_body=None):
        r = None
        for attempt in range(2):
            r = self._http.request(method, path, params=params, json=json_body, headers=self._headers())
            if 200 <= r.status_code < 300:
                # Deletes answer 204 with no body; creates answer with a bare
                # JSON string. Neither is a dict, so callers get what came back.
                return r.json() if r.content else {}
            if attempt == 0 and r.status_code == 401:
                continue  # token provider re-invoked on retry
            if attempt == 0 and r.status_code == 429:
                time.sleep(min(float(r.headers.get("Retry-After", 1)), 10))
                continue
            break
        self._raise(r)

    @staticmethod
    def _raise(r: httpx.Response):
        # DigiKey returns 401 (not 403) for an API the app isn't subscribed to.
        # Saying "check your credentials" there sends the user down the wrong path.
        if r.status_code == 401 and "not subscribed" in r.text:
            raise ApiError(
                401, "your DigiKey app is not subscribed to this API — add the subscription at developer.digikey.com"
            )
        msgs = {
            401: "authentication failed — check credentials or run `digikey auth login`",
            403: "forbidden — your DigiKey app may not be subscribed to this API",
            404: "not found",
            429: "rate limited — try again shortly",
        }
        if r.status_code in msgs:
            raise ApiError(r.status_code, msgs[r.status_code])
        raise ApiError(r.status_code, f"API error {r.status_code}: {summarize_error(r)}")

    def get(self, path: str, params: dict | None = None):
        return self._request("GET", path, params=params)

    def post(self, path: str, json_body):
        return self._request("POST", path, json_body=json_body)

    def delete(self, path: str):
        return self._request("DELETE", path)
