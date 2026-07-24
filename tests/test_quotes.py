import httpx
import pytest
import respx
from conftest import make_settings

from digikey_cli import quotes, render
from digikey_cli.client import ApiError, DigiKeyClient
from digikey_cli.config import PROD_HOST


def _client():
    return DigiKeyClient(make_settings(), token_provider=lambda: "TOK")


@respx.mock
def test_list_quotes_hits_quoting_v4():
    route = respx.get(PROD_HOST + "/quoting/v4/quotes").mock(
        return_value=httpx.Response(200, json={"TotalQuotes": 0, "Quotes": []})
    )
    assert quotes.list_quotes(_client())["TotalQuotes"] == 0
    assert route.call_count == 1
    assert dict(route.calls[0].request.url.params) == {"Limit": "25", "Offset": "0"}


@respx.mock
def test_quote_details_by_id():
    respx.get(PROD_HOST + "/quoting/v4/quotes/8823").mock(
        return_value=httpx.Response(200, json={"QuoteId": 8823, "Status": "Open"})
    )
    assert quotes.quote_details(_client(), 8823)["QuoteId"] == 8823


@respx.mock
def test_missing_quote_is_404_apierror():
    respx.get(PROD_HOST + "/quoting/v4/quotes/1").mock(
        return_value=httpx.Response(404, json={"detail": "The specified quote Id was not found."})
    )
    with pytest.raises(ApiError) as e:
        quotes.quote_details(_client(), 1)
    assert e.value.status == 404


@respx.mock
def test_unsubscribed_api_says_so_not_bad_credentials():
    """MyLists returns 401 'You are not subscribed' — the fix is a portal
    subscription, not re-authenticating, so the message must say that."""
    respx.get(PROD_HOST + "/mylists/v1/lists").mock(
        return_value=httpx.Response(
            401, json={"ErrorMessage": "Invalid Client-Id", "ErrorDetails": "You are not subscribed to this API"}
        )
    )
    with pytest.raises(ApiError) as e:
        _client().get("/mylists/v1/lists")
    assert "not subscribed" in str(e.value)


def test_quotes_table_tolerates_field_aliases():
    """DigiKey names these fields inconsistently across payloads; the table must
    find them either way and never raise on a missing one."""
    t = render.quotes_table(
        {
            "TotalQuotes": 2,
            "Quotes": [
                {"QuoteId": 1, "Name": "Prototype run", "Status": "Open", "DateCreated": "2026-07-01"},
                {"QuoteId": 2, "QuoteName": "Pilot", "TotalPrice": 412.5},
                None,
            ],
        }
    )
    assert t.row_count == 3


def test_quotes_table_empty_is_not_an_error():
    assert render.quotes_table({"TotalQuotes": 0, "Quotes": []}).row_count == 0
