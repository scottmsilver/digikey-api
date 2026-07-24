"""Product Information V4 + reference endpoint wrappers.

Each function takes a :class:`~digikey_cli.client.DigiKeyClient` and returns the
raw DigiKey JSON payload unchanged (so callers/agents get a stable shape).
"""

from __future__ import annotations

from urllib.parse import quote

from .client import DigiKeyClient

# DigiKey rejects anything outside this range with a 400; checking locally turns
# a wasted round-trip into an actionable message.
MAX_LIMIT = 50


def _pn(part: str) -> str:
    return quote(part, safe="")


def keyword_search(
    client: DigiKeyClient,
    keywords: str,
    limit: int = 10,
    offset: int = 0,
    manufacturer_id: int | None = None,
) -> dict:
    """POST /products/v4/search/keyword — search by keyword / part number."""
    body: dict = {"Keywords": keywords, "Limit": limit, "Offset": offset}
    if manufacturer_id is not None:
        # v4 expects this exact nesting. DigiKey ignores request keys it does not
        # recognise and answers 200 with unfiltered results, so a near-miss shape
        # fails silently rather than erroring.
        body["FilterOptionsRequest"] = {"ManufacturerFilter": [{"Id": manufacturer_id}]}
    return client.post("/products/v4/search/keyword", body)


def product_details(client: DigiKeyClient, part: str) -> dict:
    """GET /products/v4/search/{part}/productdetails — expanded single-product info."""
    return client.get(f"/products/v4/search/{_pn(part)}/productdetails")


def product_pricing(client: DigiKeyClient, part: str) -> dict:
    """GET /products/v4/search/{part}/pricing — price breaks + availability."""
    return client.get(f"/products/v4/search/{_pn(part)}/pricing")


def product_media(client: DigiKeyClient, part: str) -> dict:
    """GET /products/v4/search/{part}/media — datasheets, images, videos."""
    return client.get(f"/products/v4/search/{_pn(part)}/media")


def product_substitutions(client: DigiKeyClient, part: str) -> dict:
    """GET /products/v4/search/{part}/substitutions — substitute parts."""
    return client.get(f"/products/v4/search/{_pn(part)}/substitutions")


def alternate_packaging(client: DigiKeyClient, part: str) -> dict:
    """GET /products/v4/search/{part}/alternatepackaging — same die, other packaging.

    Worth checking before ordering: cut tape, reel, and tube carry different
    unit prices, minimum order quantities, and reel fees.
    """
    return client.get(f"/products/v4/search/{_pn(part)}/alternatepackaging")


def recommended_products(client: DigiKeyClient, part: str) -> dict:
    """GET /products/v4/search/{part}/recommendedproducts — related parts."""
    return client.get(f"/products/v4/search/{_pn(part)}/recommendedproducts")


def categories(client: DigiKeyClient) -> dict:
    """GET /products/v4/search/categories — the product category tree."""
    return client.get("/products/v4/search/categories")


def manufacturers(client: DigiKeyClient) -> dict:
    """GET /products/v4/search/manufacturers — all product manufacturers."""
    return client.get("/products/v4/search/manufacturers")
