"""MyLists v1 wrappers — build and price a project BOM on your DigiKey account.

Thin passthroughs: each function is one endpoint and returns the raw payload.

The pricing lives on DigiKey's side. Adding a part *with a quantity* makes the
list return costed ``PackOptions`` (cut tape vs reel vs full reel, each with its
own unit price, extended price, and minimum order quantity), so nothing here
computes cost — it only asks the right question.

There is no reachable ordering API, so buying is a browser handoff: build the
list here, then open :func:`web_url` and add it to the cart.
"""

from __future__ import annotations

from urllib.parse import quote

from .client import DigiKeyClient
from .config import WEB_HOST

BASE = "/mylists/v1/lists"


MAX_QUANTITY = 1_000_000


def _seg(value: str) -> str:
    """Escape one path segment. Ids come from argv; interpolated raw, a value
    like ``../../quoting/v4/quotes`` is normalised away by the URL layer and
    reaches a different API with the account's bearer token attached.

    Percent-quoting alone is not enough: ``.`` is unreserved, so it survives
    escaping, and ``list rm SAFE ..`` would build ``/lists/SAFE/parts/..`` —
    which the URL layer collapses to ``/lists/SAFE``, the endpoint that deletes
    the entire list, bypassing the confirmation that guards it. A dot-only
    segment is never a real id, so refuse it.
    """
    value = str(value)
    if not value or set(value) == {"."}:
        raise ValueError(f"invalid id {value!r}: ids may not be empty or consist only of dots")
    return quote(value, safe="")


def all_lists(client: DigiKeyClient) -> list:
    """GET /mylists/v1/lists — every list on the account (a bare JSON array)."""
    return client.get(BASE)


def create_list(client: DigiKeyClient, name: str) -> str:
    """POST /mylists/v1/lists — returns the new list id (a bare JSON string)."""
    return client.post(BASE, {"ListName": name})


def add_parts(client: DigiKeyClient, list_id: str, parts: list[tuple[str, int]]) -> list:
    """POST /mylists/v1/lists/{id}/parts — returns one UniqueId per added part.

    ``parts`` is ``[(part_number, quantity), ...]``. The nested ``Quantities``
    array is what books the quantity and triggers pricing; a flat
    ``{"Quantity": n}`` is accepted with a 200 and silently ignored, leaving an
    unpriced list that looks like it worked.
    """
    body = [{"RequestedPartNumber": pn, "Quantities": [{"Quantity": qty}]} for pn, qty in parts]
    return client.post(f"{BASE}/{_seg(list_id)}/parts", body)


def list_parts(client: DigiKeyClient, list_id: str) -> dict:
    """GET /mylists/v1/lists/{id}/parts — the costed parts of one list.

    The collection endpoint reports ``TotalParts`` but always an empty
    ``PartsList``; the parts themselves only exist here.
    """
    return client.get(f"{BASE}/{_seg(list_id)}/parts")


def remove_part(client: DigiKeyClient, list_id: str, unique_id: str) -> dict:
    """DELETE /mylists/v1/lists/{id}/parts/{uniqueId} — 204, no body."""
    return client.delete(f"{BASE}/{_seg(list_id)}/parts/{_seg(unique_id)}")


def delete_list(client: DigiKeyClient, list_id: str) -> dict:
    """DELETE /mylists/v1/lists/{id} — 204, no body. Removes the whole list."""
    return client.delete(f"{BASE}/{_seg(list_id)}")


def web_url(list_id: str) -> str:
    """The digikey.com page for a list — where a person adds it to the cart."""
    return f"{WEB_HOST}/en/mylists/list/{_seg(list_id)}"


def unresolved_parts(parts_resp: dict) -> list[str]:
    """Requested part numbers MyLists stored but could not match to a product.

    MyLists accepts any string: a typo, or a manufacturer part number it cannot
    resolve (it generally wants the DigiKey part number), is saved with a 200
    and a UniqueId but no DigiKeyPartNumber and no pricing. The line then costs
    nothing, so a BOM total can look complete while quietly omitting parts.
    """
    out = []
    for p in (parts_resp or {}).get("PartsList") or []:
        if not isinstance(p, dict):
            continue
        priced = any((q or {}).get("PackOptions") for q in p.get("Quantities") or [])
        if not priced and not p.get("DigiKeyPartNumber"):
            out.append(p.get("RequestedPartNumber") or "(unnamed)")
    return out


def parse_part_arg(arg: str) -> tuple[str, int]:
    """Parse a ``PART:QTY`` CLI argument. Bare ``PART`` means quantity 1.

    Part numbers contain hyphens but never colons, so the split is unambiguous.
    """
    part, sep, qty = arg.partition(":")
    part, qty = part.strip(), qty.strip()
    if not part:
        raise ValueError(f"missing part number in {arg!r}")
    if not sep:
        return part, 1
    # str.isdigit() is true for non-ASCII digits like "٥", which int() then
    # happily accepts — a quantity that reads as one number and books another.
    if not qty.isascii() or not qty.isdigit() or int(qty) < 1:
        raise ValueError(f"quantity in {arg!r} must be a positive whole number")
    if int(qty) > MAX_QUANTITY:
        raise ValueError(f"quantity in {arg!r} exceeds the sanity limit of {MAX_QUANTITY:,}")
    return part, int(qty)
