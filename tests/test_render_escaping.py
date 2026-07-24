"""Table cells carry text we do not control — DigiKey catalog descriptions and
manufacturer names come from suppliers, quote names from whoever touched the
account. rich interprets ``[markup]`` in cells and lets raw ANSI escapes through,
so every cell must be neutralised before it reaches the table.
"""

import io

from rich.console import Console

from digikey_cli import render


def _render(table) -> str:
    c = Console(file=io.StringIO(), force_terminal=True, width=200)
    c.print(table)
    return c.file.getvalue()


def test_markup_in_catalog_text_is_not_interpreted():
    out = _render(
        render.search_table(
            {
                "ProductsCount": 1,
                "Products": [{"Description": {"ProductDescription": "[bold red]NOT A STYLE[/bold red]"}}],
            }
        )
    )
    assert "[bold red]NOT A STYLE[/bold red]" in out


def test_ansi_escapes_in_catalog_text_are_stripped():
    out = _render(
        render.search_table({"ProductsCount": 1, "Products": [{"ManufacturerProductNumber": "AB\x1b[31mCD\x1b[0m"}]})
    )
    assert "\x1b[31m" not in out  # rich never emits red here; this one came from the data
    assert "AB[31mCD[0m" in out  # residue survives as inert literal text


def test_quote_name_markup_is_not_interpreted():
    out = _render(render.quotes_table({"TotalQuotes": 1, "Quotes": [{"Name": "[blink]urgent[/blink]"}]}))
    assert "[blink]urgent[/blink]" in out


def test_kv_pairs_escapes_values():
    out = _render(render.kv_pairs([("k", "[red]v[/red]")]))
    assert "[red]v[/red]" in out


# ───────── second-pass audit findings ─────────


def test_safe_strips_unicode_bidi_overrides():
    """C0 stripping is not enough for the delete prompt: U+202E (RLO) reorders
    the rendered text, so a crafted list id can make the confirmation name a
    different list than the one about to be deleted."""
    from digikey_cli.render import safe

    for ch in ("‮", "‭", "⁦", "⁩", "‏", "؜"):
        assert ch not in safe(f"LIST{ch}EVIL")
    assert "EVIL" in safe("LIST‮EVIL")


def test_table_captions_are_escaped_like_cells():
    """ProductsCount/TotalQuotes land in the caption straight from the payload;
    rich interprets markup and passes CSI/OSC through in captions too."""
    from rich.console import Console

    from digikey_cli import render

    evil = "3\x1b[2J[bold red]X"
    con = Console(width=200, no_color=True)
    for table in (
        render.search_table({"ProductsCount": evil, "Products": []}),
        render.quotes_table({"TotalQuotes": evil, "Quotes": []}),
        render.list_parts_table({"TotalParts": evil, "PartsList": []}),
    ):
        with con.capture() as cap:
            con.print(table)
        assert "\x1b[2J" not in cap.get()


def test_cheapest_marker_ignores_junk_prices_and_never_crashes():
    """A bool passes isinstance(x, int) and would beat every real price; a NaN
    wins min() by comparison rules; a string option is not a dict at all."""
    from digikey_cli.render import _cheapest_option

    assert _cheapest_option([{"PackOptions": ["not-a-dict", None]}]) is None
    assert _cheapest_option([{"PackOptions": [{"ExtendedPrice": False}, {"ExtendedPrice": 5.0}]}]) is None
    nan = float("nan")
    opts = [{"ExtendedPrice": nan}, {"ExtendedPrice": 9.0}, {"ExtendedPrice": 2.0}]
    assert _cheapest_option([{"PackOptions": opts}])["ExtendedPrice"] == 2.0
