"""digikey — a command-line client for the DigiKey APIs.

Designed to be driven by an AI agent as well as a human. Every command
self-describes via ``--help``: what it does, the inputs it needs, and the shape
of what it returns. Add ``--json`` to any command to get the raw DigiKey JSON
on stdout (stable keys, safe to parse); omit it for a human-readable table.

AUTH MODEL
  * search, product, pricing, media, substitutions, alternatepackaging,
    recommended, categories, manufacturers work with app credentials alone.
  * list * and quote * read and write your DigiKey account, so they require a
    one-time `digikey auth login`.

PRICING OUT A PROJECT
  * `list create` → `list add <id> PART:QTY ...` → `list show <id>` gives a
    costed BOM: DigiKey prices every packaging option, including minimum order
    quantities and reel fees. Nothing is computed locally.
  * There is NO ordering API available to this app, so no command can place an
    order. `list url <id>` prints the page where a signed-in human adds the
    whole list to the cart and checks out.

ERRORS (stable contract for agents)
  * In --json mode a failure prints {"error": <msg>, "status": <http|null>} to
    stdout; a human line also goes to stderr.
  * Exit codes: 0 ok · 1 not-found/usage · 2 auth/credentials · 3 api/network.

CONFIG
  * Credentials: ~/.config/digikey/config.toml (client_id/client_secret) or env
    DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET (env wins). Never hardcoded.
  * --sandbox targets the DigiKey sandbox host instead of production.
"""

from __future__ import annotations

import httpx
import typer
from rich.console import Console

from . import auth as _auth
from . import lists, products, quotes, render
from .auth import AuthError
from .client import ApiError, DigiKeyClient
from .config import ConfigError, load_settings

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    rich_markup_mode="rich",
    help=__doc__,
)
err = Console(stderr=True)
out = Console()


@app.callback()
def main(
    ctx: typer.Context,
    sandbox: bool = typer.Option(False, "--sandbox", help="Use the DigiKey sandbox host."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw DigiKey JSON to stdout instead of a table."),
    verbose: bool = typer.Option(False, "--verbose", help="Log request detail to stderr."),
):
    ctx.obj = {"sandbox": sandbox, "json": json_out, "verbose": verbose}


def _fail(o: dict, msg: str, status, code: int):
    if o.get("json"):
        render.emit_json({"error": msg, "status": status})
    # markup=False plus render.safe(): msg can carry upstream text, which rich
    # would otherwise read as style tags or pass through as terminal escapes.
    err.print(render.safe(msg), style="red", markup=False, highlight=False)
    raise typer.Exit(code)


def _run(ctx: typer.Context, fn, table_fn=None, kv=None, token_user: bool = False, warn=None, done=None):
    """Run one API call and render it.

    ``warn`` maps the payload to a caution string printed to stderr (never
    stdout, so piped JSON stays clean). ``done`` is a plain confirmation line
    for calls that return no body, shown instead of an empty ``{}``; --json
    still gets the raw payload.
    """
    o = ctx.obj
    try:
        settings = load_settings(sandbox=o["sandbox"])
        provider = (lambda: _auth.get_user_token(settings)) if token_user else None
        client = DigiKeyClient(settings, token_provider=provider)
        data = fn(client)
    except ConfigError as e:
        _fail(o, str(e), None, 2)
    except AuthError as e:
        _fail(o, f"auth: {e}", None, 2)
    except ApiError as e:
        _fail(o, str(e), e.status, 1 if e.status == 404 else 3)
    except ValueError as e:
        # Rejected argv (a bad id or quantity) before any request went out.
        _fail(o, str(e), None, 1)

    if warn is not None and (msg := warn(data)):
        err.print(render.safe(msg), style="yellow", markup=False, highlight=False)

    if o["json"]:
        render.emit_json(data)
    elif done is not None:
        out.print(render.safe(done), markup=False, highlight=False)
    elif kv is not None:
        out.print(render.kv_pairs(kv(data)))
    elif table_fn is not None:
        out.print(table_fn(data))
    else:
        render.emit_json(data)


@app.command()
def search(
    ctx: typer.Context,
    keyword: str = typer.Argument(
        ..., help="Search text: keywords, a manufacturer part number, or a DigiKey part number."
    ),
    limit: int = typer.Option(10, help=f"Max results to return (1-{products.MAX_LIMIT}, DigiKey's cap)."),
    manufacturer: int = typer.Option(
        None, "--manufacturer", help="Restrict to a manufacturer id (see `manufacturers`)."
    ),
):
    """Search the catalog by keyword or part number.

    Returns (JSON): {ProductsCount, Products[], ExactMatches[], FilterOptions, ...}.
    Each Product has ManufacturerProductNumber, Manufacturer.Name, UnitPrice,
    QuantityAvailable, Description.ProductDescription, DatasheetUrl, and
    ProductVariations[] (DigiKey part numbers + pricing).

    Example: digikey search "10k 0603 resistor" --limit 5 --json
    """
    if not 1 <= limit <= products.MAX_LIMIT:
        _fail(ctx.obj, f"--limit must be between 1 and {products.MAX_LIMIT} (DigiKey's cap)", None, 1)
    _run(
        ctx,
        lambda c: products.keyword_search(c, keyword, limit=limit, manufacturer_id=manufacturer),
        table_fn=render.search_table,
    )


@app.command()
def product(
    ctx: typer.Context,
    part: str = typer.Argument(..., help="A DigiKey or manufacturer part number."),
):
    """Full details for one part.

    Returns (JSON): {Product: {Description, Manufacturer, ProductVariations[]
    (with StandardPricing), Parameters[], DatasheetUrl, QuantityAvailable,
    ProductStatus, ...}}. Use --json for the complete record.

    Example: digikey product 311-10.0KHRCT-ND --json
    """
    _run(ctx, lambda c: products.product_details(c, part))


@app.command()
def pricing(
    ctx: typer.Context,
    part: str = typer.Argument(..., help="A DigiKey or manufacturer part number."),
):
    """Price breaks and availability for one part.

    Table shows quantity-break / unit / total pricing. JSON is the raw pricing
    payload including every ProductVariation's StandardPricing[].

    An unknown part is NOT a 404 here: DigiKey answers 200 with
    {"ProductsCount": 0, "ProductPricings": []} and this exits 0. Use `product`
    when you need existence to be an error.

    Example: digikey pricing 311-10.0KHRCT-ND
    """
    _run(ctx, lambda c: products.product_pricing(c, part), table_fn=render.pricing_table)


@app.command()
def media(
    ctx: typer.Context,
    part: str = typer.Argument(..., help="A DigiKey or manufacturer part number."),
):
    """Datasheets, images, and videos for one part (JSON list of MediaLinks)."""
    _run(ctx, lambda c: products.product_media(c, part))


@app.command()
def substitutions(
    ctx: typer.Context,
    part: str = typer.Argument(..., help="A DigiKey or manufacturer part number."),
):
    """Substitute parts for one part (JSON list of ProductSubstitutes)."""
    _run(ctx, lambda c: products.product_substitutions(c, part))


@app.command()
def alternatepackaging(
    ctx: typer.Context,
    part: str = typer.Argument(..., help="A DigiKey or manufacturer part number."),
):
    """Other packagings of the same part (cut tape / reel / tube).

    Packaging changes the price: reels carry a fee and full reels impose a large
    minimum order quantity. Check this before committing a BOM line.
    """
    _run(ctx, lambda c: products.alternate_packaging(c, part))


@app.command()
def recommended(
    ctx: typer.Context,
    part: str = typer.Argument(..., help="A DigiKey or manufacturer part number."),
):
    """Products DigiKey recommends alongside this one (JSON)."""
    _run(ctx, lambda c: products.recommended_products(c, part))


@app.command()
def categories(ctx: typer.Context):
    """The full product category tree (JSON: {Categories[], ...})."""
    _run(ctx, lambda c: products.categories(c))


@app.command()
def manufacturers(ctx: typer.Context):
    """All product manufacturers with ids (JSON: {Manufacturers[]: {Id, Name}})."""
    _run(ctx, lambda c: products.manufacturers(c))


# ───────── quotes (account data, needs `auth login`) ─────────
quote_app = typer.Typer(help="Quotes on your DigiKey account. Requires `digikey auth login` first.")
app.add_typer(quote_app, name="quote")


@quote_app.command("list")
def quote_list(
    ctx: typer.Context,
    limit: int = typer.Option(25, help="Max quotes to return."),
    offset: int = typer.Option(0, help="Skip this many quotes (pagination)."),
):
    """List quotes on the logged-in DigiKey account.

    Returns (JSON): {TotalQuotes, Quotes[]}. Each quote carries at least a
    QuoteId — pass it to `quote show`. An account with no quotes returns
    {"TotalQuotes": 0, "Quotes": []}, which is success, not an error.

    Example: digikey --json quote list --limit 50
    """
    _run(
        ctx,
        lambda c: quotes.list_quotes(c, limit=limit, offset=offset),
        table_fn=render.quotes_table,
        token_user=True,
    )


@quote_app.command("show")
def quote_show(
    ctx: typer.Context,
    quote_id: int = typer.Argument(..., help="Numeric QuoteId from `quote list`."),
):
    """Full detail for one quote, including its line items.

    Returns (JSON): the quote record. Exits 1 with {"error": "not found",
    "status": 404} when the id does not exist on this account.

    Example: digikey --json quote show 8823
    """
    _run(ctx, lambda c: quotes.quote_details(c, quote_id), token_user=True)


# ───────── lists (account BOMs, needs `auth login`) ─────────
list_app = typer.Typer(
    help=(
        "Project BOMs on your DigiKey account (MyLists). Requires `digikey auth login`.\n\n"
        "Build a list, add parts with quantities, then `list show` prints what it "
        "costs at each packaging option. There is no ordering API — `list url` "
        "gives you the page where you add the whole list to the cart and check out."
    )
)
app.add_typer(list_app, name="list")


@list_app.command("ls")
def list_ls(ctx: typer.Context):
    """All lists on the account.

    Returns (JSON): a bare array of list objects, each with Id, ListName,
    TotalParts. Note PartsList is always empty here — use `list show <id>`.
    """
    _run(ctx, lists.all_lists, table_fn=render.lists_table, token_user=True)


@list_app.command("create")
def list_create(
    ctx: typer.Context,
    name: str = typer.Argument(..., help='Name for the new list, e.g. "treadmill-rev-c".'),
):
    """Create an empty list. Prints the new list id (a bare JSON string in --json).

    Example: digikey list create "treadmill-rev-c"
    """
    _run(ctx, lambda c: lists.create_list(c, name), kv=lambda d: [("List Id", d)], token_user=True)


@list_app.command("add")
def list_add(
    ctx: typer.Context,
    list_id: str = typer.Argument(..., help="List id from `list ls` or `list create`."),
    parts: list[str] = typer.Argument(
        ..., help="Parts as PART:QTY (bare PART means 1), e.g. LM317LIDR:250 C0603C104K4RACTU:100"
    ),
):
    """Add parts with quantities to a list.

    The quantity is what makes DigiKey price the line, so pass a real one:
    a part added without a quantity lands in the list unpriced.

    IMPORTANT: this never fails on a bad part number. MyLists accepts any
    string with a 200, and a part it cannot match is stored unpriced — it
    contributes $0 to the BOM. It also often will not resolve a manufacturer
    part number that `search` finds; prefer the DigiKey part number. Always
    run `list show` afterwards, which flags unmatched lines.

    MyLists does not deduplicate: adding the same physical part once by its
    DigiKey number and once by its manufacturer number yields two line items
    that both cost money. Pick one identifier and use it throughout a BOM.

    Returns (JSON): an array of UniqueIds, one per added part — pass one to
    `list rm`. The UniqueIds say nothing about what matched, so the reply
    alone cannot distinguish a resolved part from a silently stored typo.

    Example: digikey list add JGXZG3ZO12 LM317LIDR:250 296-20678-1-ND:50
    """
    try:
        parsed = [lists.parse_part_arg(p) for p in parts]
    except ValueError as e:
        _fail(ctx.obj, str(e), None, 1)
    _run(
        ctx,
        lambda c: lists.add_parts(c, list_id, parsed),
        token_user=True,
        # The reply is opaque UniqueIds, so success and silent non-match look
        # identical here. Point at the only command that can tell them apart.
        warn=lambda _: (
            f"added {len(parsed)} part(s) — run `digikey list show {list_id}` to see "
            f"what actually matched; unmatched parts are stored unpriced."
        ),
    )


@list_app.command("show")
def list_show(
    ctx: typer.Context,
    list_id: str = typer.Argument(..., help="List id from `list ls`."),
):
    """The costed contents of a list — what this project actually costs.

    Table shows one row per packaging option per part: DigiKey part number,
    pack type, the quantity you would actually buy, unit price, extended price,
    and a note flagging a minimum order quantity above what you asked for or a
    reel fee. The same 250 pieces can be $39.98 as cut tape or $345.53 as a
    full reel, so the options are listed rather than collapsed. The lowest
    ExtendedPrice for a part is marked `cheapest`; DigiKey's own
    SelectedPackOptionIndex is always 0 and does not mean cheapest.

    There is NO project total, here or in the JSON. DigiKey costs each line but
    never the list, and this tool does not invent one: a total is only
    meaningful once you have chosen a packaging per part. Sum the `Ext $` of
    the options you pick.

    Returns (JSON): {PartsList[], TotalParts} with full PackOptions[].
    TotalParts is a count of lines, not money.

    Example: digikey list show JGXZG3ZO12
    """
    _run(
        ctx,
        lambda c: lists.list_parts(c, list_id),
        table_fn=render.list_parts_table,
        token_user=True,
        warn=_unresolved_warning,
    )


def _unresolved_warning(data) -> str | None:
    missing = lists.unresolved_parts(data)
    if not missing:
        return None
    return (
        f"warning: {len(missing)} part(s) matched nothing at DigiKey and are NOT priced: "
        f"{', '.join(missing)}. Those lines cost $0 and are missing from your project. "
        f"Try the DigiKey part number (from `digikey search`) rather than the "
        f"manufacturer part number."
    )


@list_app.command("url")
def list_url(
    ctx: typer.Context,
    list_id: str = typer.Argument(..., help="List id from `list ls`."),
):
    """Print the digikey.com page for this list — the buy handoff.

    DigiKey exposes no ordering API to this app, so a command cannot place the
    order. Open this URL while signed in to add the list to your cart.
    """
    url = lists.web_url(list_id)
    if ctx.obj["json"]:
        render.emit_json({"url": url})
    else:
        out.print(url)


@list_app.command("rm")
def list_rm(
    ctx: typer.Context,
    list_id: str = typer.Argument(..., help="List id from `list ls`."),
    unique_id: str = typer.Argument(..., help="UniqueId of the part, from `list show --json`."),
):
    """Remove one part from a list. DigiKey returns 204, so --json prints {}."""
    _run(
        ctx,
        lambda c: lists.remove_part(c, list_id, unique_id),
        token_user=True,
        done=f"Removed part {unique_id} from list {list_id}.",
    )


@list_app.command("delete")
def list_delete(
    ctx: typer.Context,
    list_id: str = typer.Argument(..., help="List id from `list ls`."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt (for scripts and agents)."),
):
    """Delete an entire list and everything in it. This cannot be undone.

    Prompts for confirmation unless --yes is given.
    """
    if not yes:
        # Destroys work that may have taken real effort to assemble, and there is
        # no undo on DigiKey's side. err=True keeps the prompt off stdout so
        # --json stays parseable; render.safe stops a crafted id from repainting
        # the line that says what is about to be deleted.
        typer.confirm(f"Delete list {render.safe(list_id)} and all of its parts?", abort=True, err=True)
    _run(ctx, lambda c: lists.delete_list(c, list_id), token_user=True, done=f"Deleted list {list_id}.")


# ───────── auth sub-app (3-legged) ─────────
auth_app = typer.Typer(help="Account login (OAuth) for quote / list APIs. Run `login` once per device.")
app.add_typer(auth_app, name="auth")


def _auth_call(ctx: typer.Context, fn):
    """Run one auth operation under the same error contract as `_run`.

    Auth is the one place a caller cannot recover from a traceback: it runs
    before anything else works. Config parsing, the token file, and the network
    all fail with their own exception types here — a malformed config.toml
    raises TOMLDecodeError, an unreadable token file OSError, an unreachable
    host httpx.HTTPError — so catching only our own two classes let those
    escape as a stack trace with the wrong exit code.
    """
    try:
        return fn()
    except (ConfigError, AuthError) as e:
        _fail(ctx.obj, str(e), None, 2)
    except httpx.HTTPError as e:
        _fail(ctx.obj, f"network error talking to DigiKey: {e}", None, 3)
    except (OSError, ValueError) as e:
        # ValueError covers tomllib.TOMLDecodeError, which subclasses it.
        _fail(ctx.obj, f"auth: {e}", None, 2)


@auth_app.command("login")
def auth_login(
    ctx: typer.Context,
    manual: bool = typer.Option(
        False, "--manual", help="Headless: paste the redirected URL instead of using a local server."
    ),
):
    """Log in to your DigiKey account (opens a browser). Stores a refresh token.

    Register https://oauth-cli-relay.web.app/callback as the app's redirect URI first.
    """
    # _auth_call, not a bare print: it honours --json, strips terminal escapes
    # from upstream OAuth error text, and exits non-zero. load_settings is
    # inside it because a missing config otherwise escaped as a traceback with
    # exit code 0.
    _auth_call(ctx, lambda: _auth.login(load_settings(sandbox=ctx.obj["sandbox"]), manual=manual))


@auth_app.command("status")
def auth_status(ctx: typer.Context):
    """Report whether an account login is present and valid for the current env."""
    def check():
        s = load_settings(sandbox=ctx.obj["sandbox"])
        _auth.get_user_token(s)  # validates + refreshes; token intentionally not printed
        return s

    # "not logged in" is a failure a caller must be able to branch on, so it
    # exits non-zero and emits the --json error contract rather than printing a
    # yellow line and succeeding.
    settings = _auth_call(ctx, check)
    if ctx.obj["json"]:
        render.emit_json({"logged_in": True, "environment": settings.env})
    else:
        out.print(f"[green]Logged in[/green] ({settings.env}); account token is valid.")


@auth_app.command("logout")
def auth_logout(ctx: typer.Context):
    """Clear the stored account tokens for the current environment."""
    _auth_call(ctx, lambda: _auth.logout(load_settings(sandbox=ctx.obj["sandbox"])))
    if ctx.obj["json"]:
        render.emit_json({"logged_out": True})
    else:
        out.print("Logged out.")


if __name__ == "__main__":
    app()
