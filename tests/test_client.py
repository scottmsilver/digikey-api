import httpx
import pytest
import respx
from conftest import make_settings

from digikey_cli.client import ApiError, DigiKeyClient
from digikey_cli.config import PROD_HOST


@respx.mock
def test_get_injects_headers():
    route = respx.get(PROD_HOST + "/products/v4/manufacturers").mock(
        return_value=httpx.Response(200, json={"Manufacturers": []})
    )
    c = DigiKeyClient(make_settings(), token_provider=lambda: "TOKX")
    assert c.get("/products/v4/manufacturers") == {"Manufacturers": []}
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer TOKX"
    assert req.headers["X-DIGIKEY-Client-Id"] == "cid"
    assert req.headers["X-DIGIKEY-Locale-Currency"] == "USD"


@respx.mock
def test_404_raises_apierror():
    respx.get(PROD_HOST + "/products/v4/search/NOPE/productdetails").mock(
        return_value=httpx.Response(404, json={"detail": "not found"})
    )
    c = DigiKeyClient(make_settings(), token_provider=lambda: "T")
    with pytest.raises(ApiError) as e:
        c.get("/products/v4/search/NOPE/productdetails")
    assert e.value.status == 404


@respx.mock
def test_401_retries_once_then_raises():
    route = respx.get(PROD_HOST + "/products/v4/manufacturers").mock(
        return_value=httpx.Response(401, json={"detail": "expired"})
    )
    c = DigiKeyClient(make_settings(), token_provider=lambda: "T")
    with pytest.raises(ApiError) as e:
        c.get("/products/v4/manufacturers")
    assert e.value.status == 401
    assert route.call_count == 2  # original + one retry


@respx.mock
def test_delete_204_returns_empty_dict_not_an_error():
    """MyLists answers deletes with 204 and no body. Treating only 200 as
    success turned every successful delete into a spurious ApiError."""
    respx.delete(PROD_HOST + "/mylists/v1/lists/AB1").mock(return_value=httpx.Response(204))
    assert DigiKeyClient(make_settings(), token_provider=lambda: "T").delete("/mylists/v1/lists/AB1") == {}


@respx.mock
def test_201_with_body_is_success():
    respx.post(PROD_HOST + "/x").mock(return_value=httpx.Response(201, json={"ok": True}))
    assert DigiKeyClient(make_settings(), token_provider=lambda: "T").post("/x", {}) == {"ok": True}
