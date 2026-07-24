"""Output rendering: raw JSON (for agents/piping) or rich tables (for humans).

All table builders are null-safe (Postel's law): a missing or empty field
renders as an em dash rather than raising.
"""

from __future__ import annotations

import json
from typing import Any

from rich.markup import escape
from rich.table import Table

DASH = "—"

# Strip C0 controls and DEL, keeping nothing: catalog text has no legitimate use
# for them, and they reach the terminal verbatim through rich. The bidi
# formatting characters go too — they print as nothing but reorder what follows,
# which is enough to make a confirmation prompt name a different list than the
# one it is about to delete.
_BIDI = [0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]
_CONTROL = {c: None for c in [*range(0x20), 0x7F, *_BIDI]}


def safe(value: Any) -> str:
    """Neutralise text we do not control before it reaches a terminal.

    Product descriptions and manufacturer names come from supplier-supplied
    catalog data; part numbers and list names come from the account or argv.
    rich passes ANSI and OSC escapes straight through, so an unstripped value
    can repaint the screen — around a destructive confirmation prompt, that
    misrepresents what is about to be deleted. Callers that print through rich
    must also pass ``markup=False``, or use :func:`_cell` inside tables.
    """
    return str(value).translate(_CONTROL)


def _cell(value: Any) -> str:
    """Render one table cell from text we do not control.

    Same hazard as :func:`safe`, plus rich's ``[markup]`` tags, which cells
    interpret. Both are neutralised here rather than at each call site.
    """
    return escape(safe(value))


def _g(obj: Any, *path, default=DASH):
    """Safely walk a nested dict/list path; return ``default`` on any miss."""
    cur = obj
    for key in path:
        if isinstance(cur, list):
            cur = cur[key] if isinstance(key, int) and -len(cur) <= key < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(key)
        else:
            cur = None
        if cur is None:
            return default
    return cur if cur not in (None, "") else default


def emit_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2))


def _dk_number(p: dict) -> str:
    return _g(p, "ProductVariations", 0, "DigiKeyProductNumber")


def search_table(resp: dict) -> Table:
    t = Table(show_lines=False, caption=_cell(f"{resp.get('ProductsCount', '?')} total matches"))
    for c in ("DK #", "Mfr Part", "Manufacturer", "Unit $", "Stock", "Description"):
        t.add_column(c, overflow="fold")
    for p in resp.get("Products") or []:
        p = p or {}
        t.add_row(
            _cell(_dk_number(p)),
            _cell(_g(p, "ManufacturerProductNumber")),
            _cell(_g(p, "Manufacturer", "Name")),
            _cell(_g(p, "UnitPrice")),
            _cell(_g(p, "QuantityAvailable")),
            _cell(_g(p, "Description", "ProductDescription")),
        )
    return t


def _pricing_variations(resp: dict) -> list:
    """Locate ProductVariations across the shapes the API returns:
    the /pricing endpoint wraps them in ProductPricings[]; /productdetails uses
    Product; some payloads expose ProductVariations at the top level.
    """
    pp = resp.get("ProductPricings")
    if isinstance(pp, list) and pp:
        return pp[0].get("ProductVariations") or []
    prod = resp.get("Product", resp)
    return prod.get("ProductVariations") or []


def pricing_table(resp: dict) -> Table:
    t = Table(caption="first priced variation — use --json for all packaging")
    for c in ("Qty Break", "Unit $", "Total $"):
        t.add_column(c)
    pricing: list = []
    for v in _pricing_variations(resp):
        if v.get("StandardPricing"):
            pricing = v["StandardPricing"]
            break
    for row in pricing:
        t.add_row(_cell(_g(row, "BreakQuantity")), _cell(_g(row, "UnitPrice")), _cell(_g(row, "TotalPrice")))
    return t


def _alias(obj: Any, *keys, default=DASH):
    """First present key among ``keys`` — DigiKey names the same field
    differently across quote payloads (Name vs QuoteName, and so on)."""
    for k in keys:
        v = _g(obj, k, default=None)
        if v is not None:
            return v
    return default


def quotes_table(resp: dict) -> Table:
    t = Table(caption=_cell(f"{resp.get('TotalQuotes', '?')} total quotes"))
    for c in ("Quote #", "Name", "Status", "Created", "Total"):
        t.add_column(c, overflow="fold")
    for q in resp.get("Quotes") or []:
        q = q or {}
        t.add_row(
            _cell(_alias(q, "QuoteId", "Id")),
            _cell(_alias(q, "Name", "QuoteName", "Description")),
            _cell(_alias(q, "Status", "QuoteStatus")),
            _cell(_alias(q, "DateCreated", "CreatedDateTime", "DateEntered")),
            _cell(_alias(q, "TotalPrice", "QuoteTotal", "Total")),
        )
    return t


def lists_table(resp: Any) -> Table:
    """The account's lists. DigiKey returns a bare array here, not an object."""
    rows = resp if isinstance(resp, list) else (resp or {}).get("Lists") or []
    t = Table(caption=f"{len(rows)} list(s)")
    for c in ("List Id", "Name", "Parts", "Created"):
        t.add_column(c, overflow="fold")
    for lst in rows:
        lst = lst or {}
        t.add_row(
            _cell(_g(lst, "Id")),
            _cell(_g(lst, "ListName")),
            _cell(_g(lst, "TotalParts")),
            _cell(_g(lst, "DateCreated")),
        )
    return t


def _cheapest_option(quantities: list) -> Any:
    """The pack option with the lowest ``ExtendedPrice``, when there is a choice.

    DigiKey's own ``SelectedPackOptionIndex`` is always 0 — first in the array,
    not cheapest — so a reader comparing packagings has to scan every row. This
    only ranks numbers DigiKey computed; it never derives a price. Returns None
    when fewer than two options are comparable, because then there is nothing
    to choose and the marker would be noise.
    """
    priced = []
    for q in quantities:
        if not isinstance(q, dict):
            continue
        for opt in q.get("PackOptions") or []:
            if not isinstance(opt, dict):
                continue
            ext = opt.get("ExtendedPrice")
            # bool is an int subclass, so False would undercut every real
            # price; NaN wins min() outright by comparison rules. Neither is a
            # price, and a wrong `cheapest` marker is worse than none.
            if isinstance(ext, bool) or not isinstance(ext, (int, float)):
                continue
            if ext != ext:  # NaN
                continue
            priced.append((ext, opt))
    if len(priced) < 2:
        return None
    return min(priced, key=lambda pair: pair[0])[1]


def list_parts_table(resp: dict) -> Table:
    """One row per *pack option*, not per part.

    The same quantity of the same part can differ by an order of magnitude
    depending on packaging — 250 pieces as cut tape versus a 2500-piece reel you
    are forced to buy whole. Showing a single "the" price for a part would hide
    exactly the decision this table exists to inform.
    """
    parts = (resp or {}).get("PartsList") or []
    t = Table(caption=_cell(f"{(resp or {}).get('TotalParts', '?')} part(s)"))
    for c in ("Part", "Qty", "DK #", "Pack", "Buy Qty", "Unit $", "Ext $", "Note"):
        t.add_column(c, overflow="fold")
    for p in parts:
        p = p or {}
        part = _alias(p, "ManufacturerPartNumber", "RequestedPartNumber", "DigiKeyPartNumber")
        quantities = p.get("Quantities") or []
        priced = any((q or {}).get("PackOptions") for q in quantities)
        if not priced and not p.get("DigiKeyPartNumber"):
            # DigiKey stored the string but matched no product, so this line
            # contributes nothing to the total. Never let that pass quietly.
            t.add_row(
                _cell(_g(p, "RequestedPartNumber")),
                _cell(_g(p, "Quantities", 0, "QuantityRequested")),
                DASH,
                DASH,
                DASH,
                DASH,
                DASH,
                _cell("NOT FOUND — not priced"),
            )
            continue
        if not quantities:
            # No quantity was booked, so DigiKey priced nothing. Say so loudly:
            # this is what a wrong add-request shape looks like from the outside.
            t.add_row(_cell(part), DASH, DASH, DASH, DASH, DASH, DASH, _cell("no qty — unpriced"))
            continue
        cheapest = _cheapest_option(quantities)
        for q in quantities:
            q = q or {}
            want = _g(q, "QuantityRequested")
            options = q.get("PackOptions") or []
            if not options:
                t.add_row(_cell(part), _cell(want), DASH, DASH, DASH, DASH, DASH, _cell("no pack options"))
            for opt in options:
                opt = opt or {}
                moq = _g(opt, "MinimumOrderQuantity", default=None)
                buy = _g(opt, "Quantity", default=None)
                note = ""
                if isinstance(moq, int) and isinstance(want, int) and moq > want:
                    note = f"MOQ {moq}"
                fee = _g(opt, "ValueAdditionalFee", default=None)
                if isinstance(fee, (int, float)) and fee > 0:
                    note = f"{note}  +${fee:.2f} fee".strip()
                if opt is cheapest:
                    note = f"{note}  cheapest".strip()
                t.add_row(
                    _cell(part),
                    _cell(want),
                    _cell(_g(opt, "DigiKeyPartNumber")),
                    _cell(_g(opt, "PackType")),
                    _cell(buy if buy is not None else DASH),
                    _cell(_g(opt, "CalculatedUnitPrice")),
                    _cell(_g(opt, "ExtendedPrice")),
                    _cell(note or DASH),
                )
    return t


def kv_pairs(rows: list[tuple[str, str]]) -> Table:
    t = Table(show_header=False)
    t.add_column("k", style="bold")
    t.add_column("v")
    for k, v in rows:
        t.add_row(_cell(k), _cell(v))
    return t
