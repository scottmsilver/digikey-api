"""Quoting V4 wrappers (account data — requires ``digikey auth login``).

Paths confirmed against the live production API:
``GET /quoting/v4/quotes`` returns ``{TotalQuotes, Quotes[]}`` and
``GET /quoting/v4/quotes/{quoteId}`` returns one quote (404 with
"The specified quote Id was not found." when the id is unknown). There is no
``/items`` sub-resource — line items come back inside the quote detail.
"""

from __future__ import annotations

from .client import DigiKeyClient


def list_quotes(client: DigiKeyClient, limit: int = 25, offset: int = 0) -> dict:
    """GET /quoting/v4/quotes — quotes belonging to the logged-in account."""
    return client.get("/quoting/v4/quotes", params={"Limit": limit, "Offset": offset})


def quote_details(client: DigiKeyClient, quote_id: int) -> dict:
    """GET /quoting/v4/quotes/{quoteId} — one quote with its line items."""
    return client.get(f"/quoting/v4/quotes/{int(quote_id)}")
