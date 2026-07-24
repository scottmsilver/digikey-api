# DigiKey CLI — Design Spec

**Date:** 2026-07-24
**Status:** Implemented and live-verified — 2-legged core, reference endpoints, 3-legged auth, read-only quotes, and MyLists BOM pricing (create/add/show/rm/delete, all exercised against a real account). Ordering is not reachable by this app; buying is a browser handoff.
**Location:** its own repository. It began inside the Precor treadmill repo and
was moved out before publication — it shares no code with it.

## Purpose

A command-line tool, `digikey`, for querying the DigiKey APIs from the terminal:
product search, product details, live pricing/availability, reference data
(categories, manufacturers, media, substitutions), and account-based
quotes/lists. Human-readable tables by default, `--json` on every command for
scripting.

## Scope

**In scope**
- 2-legged (client-credentials) access: Product Information V4 + reference endpoints.
- 3-legged (authorization-code) access: account quotes / MyLists.
- Sandbox + Production hosts, Production default, `--sandbox` to switch.
- Config-file + env credential loading; on-disk token cache with refresh.

**Out of scope (YAGNI)**
- Order placement / checkout.
- Bulk/CSV BOM upload pricing (can be a later addition; single-part and
  keyword flows first).
- Any GUI or long-running service. This is a one-shot CLI.

## API facts (verified against developer.digikey.com, 2026-07-24)

**Hosts**
- Production: `https://api.digikey.com`
- Sandbox: `https://sandbox-api.digikey.com`

**OAuth 2.0**
- Authorize (3-legged): `GET https://api.digikey.com/v1/oauth2/authorize`
  params `response_type=code`, `client_id`, `redirect_uri`, `state`.
- Token: `POST https://api.digikey.com/v1/oauth2/token` (x-www-form-urlencoded)
  - Client credentials (2-legged): `grant_type=client_credentials`, `client_id`, `client_secret`.
  - Code exchange (3-legged): `grant_type=authorization_code`, `code`, `client_id`, `client_secret`, `redirect_uri`.
  - Refresh: `grant_type=refresh_token`, `refresh_token`, `client_id`, `client_secret`.
- Token lifetimes: authorization code ~1 min; 2-legged access token ~10 min;
  3-legged access token ~30 min; **refresh token does not expire**.
- **Redirect URI must be HTTPS** and match the registered value exactly
  (including any trailing `/`). Plain `http://` is rejected with `invalid_request`.

**Required request headers**
- `Authorization: Bearer <access_token>`
- `X-DIGIKEY-Client-Id: <client_id>`
- Optional locale headers: `X-DIGIKEY-Locale-Site` (e.g. `US`),
  `X-DIGIKEY-Locale-Language` (`en`), `X-DIGIKEY-Locale-Currency` (`USD`) —
  defaulted, overridable via config.

**Product Information V4 endpoints** (base `/products/v4`)
- `POST /products/v4/search/keyword` — KeywordSearch (parameters/keywords/part number).
- `GET  /products/v4/search/{productNumber}/productdetails` — ProductDetails (expanded, MyPricing if applicable).
- `GET  /products/v4/search/{productNumber}/pricing` — ProductPricing (price breaks, MyPricing).
- `GET  /products/v4/search/{productNumber}/media` — Media (datasheets/images).
- `GET  /products/v4/search/{productNumber}/substitutions` — Substitutions.
- `GET  /products/v4/search/{productNumber}/associations` — Associations.
- `GET  /products/v4/search/{productNumber}/recommendedproducts` — RecommendedProducts.
- `GET  /products/v4/search/{productNumber}/digireelpricing` — DigiReelPricing.
- `GET  /products/v4/search/{productNumber}/alternatepackaging` — AlternatePackaging.
- `GET  /products/v4/categories` and `/products/v4/categories/{id}` — Categories.
- `GET  /products/v4/manufacturers` — Manufacturers.

> Exact path segments and JSON field names are pinned during implementation by
> hitting each endpoint (sandbox) and asserting the response shape in tests.
> The design below does not depend on any specific field name.

**Account quotes / lists (3-legged)**
Confirmed live: Quoting V4 serves `GET /quoting/v4/quotes` →
`{TotalQuotes, Quotes[]}` and `GET /quoting/v4/quotes/{quoteId}` → one quote
with its line items (no `/items` sub-resource). Quote field names vary across
payloads, so the table resolves each column through an alias list.

**MyLists (3-legged) — the BOM pricer.** Now subscribed and live. Paths
confirmed by probing a throwaway list: `GET|POST /mylists/v1/lists`,
`GET|POST /mylists/v1/lists/{id}/parts`, `DELETE /mylists/v1/lists/{id}` and
`DELETE .../parts/{uniqueId}` (both 204, no body). Create returns a bare JSON
string, and the collection view always reports an empty `PartsList` — the parts
live only under `/parts`.

Two API behaviours drive the design, both discovered by probing rather than
from docs:

1. *Quantity booking is shape-sensitive.* `{"Quantity": n}` is accepted with a
   200 and silently discarded; only `Quantities: [{"Quantity": n}]` books the
   quantity and returns costed `PackOptions`. A near-miss body yields a list
   that looks fine and prices nothing, so the exact body is pinned in a test.
2. *Unmatched parts are stored, not rejected.* Any string is accepted with a
   UniqueId and saved with an empty `DigiKeyPartNumber` and no pricing, so it
   contributes $0 to a BOM that still looks complete. Manufacturer part numbers
   that `search` resolves often fail here; DigiKey part numbers work. The CLI
   therefore flags these lines in the table and warns on stderr.

Because DigiKey returns per-packaging pricing (cut tape vs reel vs full reel,
each with its own unit price, minimum order quantity, and fees), the CLI
computes no cost of its own — `list show` renders one row per pack option so
the MOQ and fee traps are visible.

**Ordering: out of reach.** Every order/cart path 404s for this app
(`/ordering/*`, `/orderstatus/*`, list→cart). Buying is therefore a documented
browser handoff via `list url`, not a command.

## Command surface

```
digikey auth login [--manual]      # 3-legged browser login -> cached refresh token
digikey auth status                # env, token validity, subscribed scope check
digikey auth logout                # clear cached tokens

digikey search <keyword> [--limit N] [--manufacturer M] [--json]
digikey product <part-number> [--json]      # full details + params + datasheet
digikey pricing <part-number> [--qty N] [--json]   # price breaks + availability
digikey media <part-number> [--json]        # datasheet / image URLs
digikey substitutions <part-number> [--json]
digikey alternatepackaging <part-number> [--json]  # cut tape / reel / tube
digikey recommended <part-number> [--json]

digikey categories [--json]        # reference: category tree
digikey manufacturers [--json]     # reference: manufacturer list

digikey quote list [--limit N] [--offset N] [--json]   # 3-legged account quotes
digikey quote show <quote-id> [--json]                 # one quote + line items

digikey list ls [--json]                       # BOMs on the account
digikey list create <name> [--json]            # -> new list id
digikey list add <id> PART:QTY ... [--json]    # quantity is what triggers pricing
digikey list show <id> [--json]                # costed BOM, one row per pack option
digikey list url <id>                          # buy handoff (no ordering API)
digikey list rm <id> <unique-id>               # remove one part
digikey list delete <id> [--yes]               # destructive; prompts without --yes

# Global options (all commands):
--sandbox        # target sandbox-api host instead of production
--json           # raw JSON output instead of tables
--verbose        # log requests/timing to stderr
```

Human output uses `rich` tables; `--json` prints the raw API response to stdout
(so it pipes to `jq`). Errors and logs go to stderr, never stdout, so `--json`
piping stays clean.

## Architecture

Small modules, each one job, testable with mocked HTTP (no network):

- **`config.py`** — Load `~/.config/digikey/config.toml`; env vars
  (`DIGIKEY_CLIENT_ID`, `DIGIKEY_CLIENT_SECRET`, `DIGIKEY_ENV`, ...) override
  file values. Resolves host (prod/sandbox), locale defaults, callback port.
  No secret ever hardcoded.
- **`auth.py`** — Token acquisition and caching:
  - 2-legged: fetch/cache client-credentials token, refetch on expiry.
  - 3-legged: run the authorization-code flow (local HTTPS callback server by
    default; `--manual` paste fallback), exchange code, store refresh token,
    silently refresh access tokens.
  - Token cache: `~/.config/digikey/token.json`, `chmod 600`, holds access
    token + expiry + refresh token, keyed per environment.
- **`client.py`** — Thin HTTP wrapper (httpx): injects `Authorization` +
  `X-DIGIKEY-Client-Id` + locale headers; auto-refresh once on `401`; maps
  errors (401/403/404/429/5xx) to clean messages; honors `Retry-After` on 429;
  sensible timeouts.
- **`products.py`** — Product Information + reference endpoint wrappers
  (keyword, details, pricing, media, substitutions, categories, manufacturers).
- **`quotes.py`** — Account quote endpoints (3-legged).
- **`lists.py`** — MyLists BOM endpoints (3-legged); pricing comes from DigiKey.
- **`render.py`** — Table formatting vs `--json` passthrough.
- **`cli.py`** — `typer` command definitions; thin, delegates to the modules.

**Dependencies:** `typer`, `httpx`, `rich`, `tomli` (or stdlib `tomllib` on
3.11+). Packaged via `pyproject.toml`, exposing the `digikey` console script.

## 3-legged callback handling

DigiKey requires an HTTPS redirect URI, and a CLI has no HTTPS endpoint. We
solve this with a **static Firebase Hosting relay** (its own minimal project,
`oauth-cli-relay`, deployed at `https://oauth-cli-relay.web.app`) rather than a
self-signed local cert. The relay is a single static page — no functions, no
secrets, no database — that forwards the OAuth redirect to a loopback server.
Source + replication docs live in `oauth-cli-relay/` (sibling repo).

**Registered redirect URI:** `https://oauth-cli-relay.web.app/callback`

Two modes:

1. **Relay + loopback (default).** `auth login` starts a short-lived **plain
   HTTP** server on `127.0.0.1:<port>` (default 8139 — no cert needed, since
   DigiKey only ever sees the HTTPS relay URL). It opens the browser to the
   authorize URL with `redirect_uri=https://oauth-cli-relay.web.app/callback`
   and `state="<port>:<nonce>"`. DigiKey redirects the browser to the relay;
   the relay reads `<port>` from `state` and navigates to
   `http://127.0.0.1:<port>/callback?code=…&state=…`. The CLI captures the code.
2. **Manual (`--manual`).** Prints the authorize URL; user opens it, authorizes,
   and pastes the full redirected URL (or just the `code`) back into the CLI.
   Works headless.

`state` carries `"<port>:<nonce>"`: the relay uses `<port>` (integer-validated,
loopback host hard-coded — no open-redirect), and the CLI verifies `<nonce>`
on return (CSRF protection). **The CLI performs the token exchange itself** —
the DigiKey client secret never touches the relay; only the local machine and
DigiKey see it.

## Error handling

Clear, actionable messages for:
- Missing/invalid credentials → "Set DIGIKEY_CLIENT_ID / _SECRET or add them to ~/.config/digikey/config.toml".
- No 3-legged token when required → "Run `digikey auth login` first".
- `403` scope/subscription → "Your DigiKey app isn't subscribed to <API>".
- `404` part not found → friendly not-found, exit non-zero.
- `429` → respect `Retry-After`, one automatic retry, then report.
- Sandbox/prod mismatch (401 from wrong host) → hint to check `--sandbox`.

Exit codes: `0` success, `1` usage/not-found, `2` auth error, `3` API/network error.

## Untrusted input reaching the URL and the terminal

Two boundaries carry text the CLI does not control, and both were found leaky
during the security audit.

**Path segments.** List and part ids come from argv and are interpolated into
the request path. Percent-quoting them is necessary but not sufficient: `.` is
unreserved, so it survives `quote(safe="")`, and `list rm SAFE ..` built
`/mylists/v1/lists/SAFE/parts/..` — which the URL layer collapses to
`/mylists/v1/lists/SAFE`, the endpoint that deletes the whole list, reached
without the confirmation prompt that guards `list delete`. `_seg()` therefore
rejects empty and dot-only segments outright; a dot *within* an id is fine.

**Terminal output.** Part numbers, list names, and upstream error strings are
printed back. rich neutralises `[markup]` only inside table cells, and passes
ANSI and OSC escapes through everywhere. `render.safe()` strips C0 and DEL from
every non-table line — errors, warnings, confirmations, and especially the
destructive prompt, where a crafted id could otherwise repaint the sentence
saying what is about to be deleted. `_cell()` is `safe()` plus markup escaping.

The confirmation prompt writes to **stderr**, like every other human line, so
`--json list delete` stays parseable when a caller declines.

## Testing

- **Unit (mocked httpx, <1s):** token acquisition + refresh (both flows),
  401-refresh-retry, error mapping for each status, config precedence
  (env over file), table vs `--json` rendering, `state` verification.
- **Live smoke (`@live`, opt-in, real credentials):** keyword search + product
  details + pricing against **sandbox**; skipped unless creds present.
- Bug fixes: regression test first, then fix.

## What the user must provide

1. **Client ID** + **Client Secret** (DigiKey dev-portal app credentials).
2. A **registered HTTPS redirect URI** — add `https://oauth-cli-relay.web.app/callback`
   to the app's allowed redirect URIs. (The relay is already built + deployed;
   you just register the URL in the DigiKey portal.)
3. Confirmation the app is **subscribed** to Product Information V4 and the
   quotes/MyLists product group (else 403s).
4. Whether **sandbox** credentials exist/differ, so `--sandbox` is testable.

Secrets are never pasted into code; they go in the gitignored config file or
env. For me to run the `@live` sandbox smoke tests during the build, the
Client ID/Secret must be available in this environment.

## Deliverables / repo layout

```
digikey-api/
  pyproject.toml
  digikey_cli/
    __init__.py
    config.py  auth.py  client.py  products.py  quotes.py  lists.py  render.py  cli.py
  tests/
    test_auth.py  test_client.py  test_products.py  test_render.py
    test_live.py            # @live, opt-in
  docs/superpowers/specs/2026-07-24-digikey-cli-design.md   # this file
  .gitignore                # ~/.config path is external, but ignore any local .env/token
  README.md
```
