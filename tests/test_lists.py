import json

import httpx
import pytest
import respx
from conftest import make_settings

from digikey_cli import lists, render
from digikey_cli.client import ApiError, DigiKeyClient
from digikey_cli.config import PROD_HOST

BASE = PROD_HOST + "/mylists/v1/lists"


def _client():
    return DigiKeyClient(make_settings(), token_provider=lambda: "TOK")


@respx.mock
def test_list_all():
    respx.get(BASE).mock(return_value=httpx.Response(200, json=[{"Id": "AB1", "ListName": "proto"}]))
    assert lists.all_lists(_client())[0]["Id"] == "AB1"


@respx.mock
def test_create_returns_bare_id_string():
    """DigiKey answers the create with a bare JSON string, not an object."""
    route = respx.post(BASE).mock(return_value=httpx.Response(200, json="JGXZG3ZO12"))
    assert lists.create_list(_client(), "treadmill-rev-c") == "JGXZG3ZO12"
    assert json.loads(route.calls[0].request.content) == {"ListName": "treadmill-rev-c"}


@respx.mock
def test_add_parts_sends_the_quantities_array():
    """Load-bearing shape. `{"Quantity": N}` is accepted with 200 and silently
    ignored — the part lands in the list with Quantities: [] and no pricing at
    all. Only the nested Quantities[] array actually books the quantity, so the
    exact body is pinned here."""
    route = respx.post(BASE + "/AB1/parts").mock(return_value=httpx.Response(200, json=["UID1", "UID2"]))
    uids = lists.add_parts(_client(), "AB1", [("LM317LIDR", 250), ("C0603C104K4RACTU", 100)])
    assert uids == ["UID1", "UID2"]
    assert json.loads(route.calls[0].request.content) == [
        {"RequestedPartNumber": "LM317LIDR", "Quantities": [{"Quantity": 250}]},
        {"RequestedPartNumber": "C0603C104K4RACTU", "Quantities": [{"Quantity": 100}]},
    ]


@respx.mock
def test_list_parts_uses_the_parts_subpath():
    """The collection view reports TotalParts but always an empty PartsList;
    the costed parts only exist under /parts."""
    respx.get(BASE + "/AB1/parts").mock(
        return_value=httpx.Response(200, json={"PartsList": [{"UniqueId": "U1"}], "TotalParts": 1})
    )
    assert lists.list_parts(_client(), "AB1")["TotalParts"] == 1


@respx.mock
def test_remove_part_and_delete_list_handle_204_no_body():
    respx.delete(BASE + "/AB1/parts/U1").mock(return_value=httpx.Response(204))
    respx.delete(BASE + "/AB1").mock(return_value=httpx.Response(204))
    assert lists.remove_part(_client(), "AB1", "U1") == {}
    assert lists.delete_list(_client(), "AB1") == {}


def test_parse_part_arg_splits_qty():
    assert lists.parse_part_arg("LM317LIDR:250") == ("LM317LIDR", 250)


def test_parse_part_arg_defaults_to_one():
    assert lists.parse_part_arg("LM317LIDR") == ("LM317LIDR", 1)


def test_parse_part_arg_keeps_hyphens_in_part_numbers():
    assert lists.parse_part_arg("296-20678-1-ND:50") == ("296-20678-1-ND", 50)


@pytest.mark.parametrize("bad", ["LM317LIDR:0", "LM317LIDR:-5", "LM317LIDR:abc", ":10", "LM317LIDR:1:2"])
def test_parse_part_arg_rejects_bad_quantities(bad):
    with pytest.raises(ValueError):
        lists.parse_part_arg(bad)


def test_web_url_is_built_from_config_not_hardcoded_inline():
    assert lists.web_url("JGXZG3ZO12").endswith("/mylists/list/JGXZG3ZO12")


@respx.mock
def test_missing_list_is_404():
    respx.get(BASE + "/NOPE/parts").mock(return_value=httpx.Response(404, json={"ErrorDetails": "no such list"}))
    with pytest.raises(ApiError) as e:
        lists.list_parts(_client(), "NOPE")
    assert e.value.status == 404


# ───────── rendering ─────────
PARTS = {
    "TotalParts": 1,
    "PartsList": [
        {
            "UniqueId": "H8Y",
            "ManufacturerPartNumber": "LM317LIDR",
            "Manufacturer": "Texas Instruments",
            "QuantityAvailable": 45644,
            "Quantities": [
                {
                    "QuantityRequested": 250,
                    "PackOptions": [
                        {
                            "DigiKeyPartNumber": "296-20678-1-ND",
                            "PackType": "CT",
                            "Quantity": 250,
                            "MinimumOrderQuantity": 1,
                            "CalculatedUnitPrice": 0.15992,
                            "ExtendedPrice": 39.98,
                        },
                        {
                            "DigiKeyPartNumber": "296-20678-2-ND",
                            "PackType": "TR",
                            "Quantity": 2500,
                            "MinimumOrderQuantity": 2500,
                            "CalculatedUnitPrice": 0.13821,
                            "ExtendedPrice": 345.53,
                        },
                    ],
                }
            ],
        }
    ],
}


def test_parts_table_shows_every_pack_option():
    """Pack choice is the whole point: the same 250 pieces cost $39.98 as cut
    tape or $345.53 as a full reel (MOQ 2500). Collapsing to one row hides it."""
    t = render.list_parts_table(PARTS)
    assert t.row_count == 2


def test_parts_table_flags_moq_overbuy():
    from rich.console import Console

    con = Console(width=200, no_color=True)
    with con.capture() as cap:
        con.print(render.list_parts_table(PARTS))
    assert "MOQ 2500" in cap.get()


def test_parts_table_survives_unpriced_part():
    """A part added without the Quantities[] shape has no pricing at all. It
    must still render — silently dropping it would hide the mistake."""
    t = render.list_parts_table({"TotalParts": 1, "PartsList": [{"ManufacturerPartNumber": "X", "Quantities": []}]})
    assert t.row_count == 1


def test_parts_table_empty_list_is_not_an_error():
    assert render.list_parts_table({"TotalParts": 0, "PartsList": []}).row_count == 0


def test_lists_table_null_safe():
    t = render.lists_table([{"Id": "A", "ListName": "x", "TotalParts": 3}, {"Id": "B"}, None])
    assert t.row_count == 3


# ───────── unresolved parts ─────────
# MyLists accepts ANY string with a 200 and a UniqueId. A part it cannot match
# is stored with an empty DigiKeyPartNumber and no pricing, so a BOM can look
# complete while silently costing $0 for that line. Worse, a real manufacturer
# part number that `search` finds (ESP32-WROOM-32E-N4) is not necessarily
# resolvable here — MyLists wants the DigiKey part number.
UNRESOLVED = {
    "TotalParts": 2,
    "PartsList": [
        {
            "RequestedPartNumber": "TOTALLY-NOT-A-PART",
            "DigiKeyPartNumber": "",
            "ManufacturerPartNumber": "",
            "Quantities": [{"QuantityRequested": 5, "PackOptions": []}],
        },
        {
            "RequestedPartNumber": "LM317LIDR",
            "DigiKeyPartNumber": "296-20678-1-ND",
            "ManufacturerPartNumber": "LM317LIDR",
            "Quantities": [
                {
                    "QuantityRequested": 10,
                    "PackOptions": [{"DigiKeyPartNumber": "296-20678-1-ND", "PackType": "CT", "Quantity": 10}],
                }
            ],
        },
    ],
}


def test_unresolved_parts_are_reported():
    assert lists.unresolved_parts(UNRESOLVED) == ["TOTALLY-NOT-A-PART"]


def test_unresolved_parts_empty_when_all_resolved():
    assert lists.unresolved_parts(PARTS) == []


def test_unresolved_parts_tolerates_junk():
    assert lists.unresolved_parts({}) == []
    assert lists.unresolved_parts({"PartsList": [None]}) == []


def test_parts_table_marks_unresolved_line_loudly():
    from rich.console import Console

    con = Console(width=200, no_color=True)
    with con.capture() as cap:
        con.print(render.list_parts_table(UNRESOLVED))
    assert "NOT FOUND" in cap.get()


@respx.mock
def test_list_id_is_url_quoted_so_it_cannot_traverse_to_another_endpoint():
    """list_id reaches us from argv. Interpolated raw, "../../quoting/v4/quotes"
    would walk out of /mylists and hit a different API with the account token."""
    route = respx.get(BASE + "/..%2F..%2Fquoting%2Fv4%2Fquotes/parts").mock(
        return_value=httpx.Response(200, json={"PartsList": [], "TotalParts": 0})
    )
    lists.list_parts(_client(), "../../quoting/v4/quotes")
    assert route.called


@respx.mock
def test_unique_id_is_url_quoted_too():
    route = respx.delete(BASE + "/AB1/parts/a%2Fb").mock(return_value=httpx.Response(204))
    lists.remove_part(_client(), "AB1", "a/b")
    assert route.called


# ───────── audit regressions (codex Track 2) ─────────


def test_dot_segment_id_is_rejected_not_normalised_into_another_endpoint():
    """`list rm SAFE ..` built /lists/SAFE/parts/.. — which httpx normalises to
    /lists/SAFE, the *delete the whole list* endpoint, skipping the confirmation
    prompt that guards it. Percent-quoting does not encode dots, so the segment
    has to be refused outright."""
    for evil in (".", "..", "...", ""):
        with pytest.raises(ValueError):
            lists._seg(evil)


@respx.mock
def test_remove_part_with_dotdot_uniqueid_never_reaches_the_wire():
    route = respx.delete(BASE + "/SAFE").mock(return_value=httpx.Response(204))
    with pytest.raises(ValueError):
        lists.remove_part(_client(), "SAFE", "..")
    assert not route.called


def test_ids_containing_a_dot_still_work():
    """Only *dot-only* segments are dangerous; a real id may contain one."""
    assert lists._seg("a.b") == "a.b"


@pytest.mark.parametrize("arg", ["   :5", " ", ":", "R1:٥", "R1:0"])
def test_parse_part_arg_rejects_junk(arg):
    with pytest.raises(ValueError):
        lists.parse_part_arg(arg)


def test_parse_part_arg_rejects_absurd_quantity():
    """An unbounded quantity is a typo amplifier: one stray digit turns a $40
    line into a five-figure one on a real account."""
    with pytest.raises(ValueError):
        lists.parse_part_arg(f"LM317LIDR:{lists.MAX_QUANTITY + 1}")


def test_parse_part_arg_trims_surrounding_space():
    assert lists.parse_part_arg("  LM317LIDR : 250 ") == ("LM317LIDR", 250)


# ───────── dogfooding regressions (real Esp32Tap BOM) ─────────


def test_unresolved_warning_does_not_promise_a_total_that_does_not_exist():
    """The warning used to end "The total below excludes them." There is no
    total anywhere — not in the table, not in the JSON. An agent trusting that
    sentence would treat the remaining lines as a validated grand total."""
    from digikey_cli.cli import _unresolved_warning

    msg = _unresolved_warning(UNRESOLVED)
    assert "the total" not in msg.lower()
    assert "TOTALLY-NOT-A-PART" in msg


def test_parts_table_flags_the_cheapest_pack_option_for_a_part():
    """Every part renders one row per pack option with no ranking, so picking
    the cheapest means eyeballing N rows. The same 250 pieces run $39.98 as cut
    tape or $345.53 as a full reel; the min of DigiKey's own ExtendedPrice
    values is worth marking."""
    from rich.console import Console

    con = Console(width=250, no_color=True)
    with con.capture() as cap:
        con.print(render.list_parts_table(PARTS))
    lines = [ln for ln in cap.get().splitlines() if "cheapest" in ln]
    assert len(lines) == 1, f"expected exactly one cheapest row, got {len(lines)}"
    cheapest_ext = min(
        o["ExtendedPrice"] for p in PARTS["PartsList"] for q in p["Quantities"] for o in q["PackOptions"]
    )
    assert str(cheapest_ext) in lines[0]
