import json

import httpx
import respx
from conftest import make_settings

from digikey_cli import products
from digikey_cli.client import DigiKeyClient
from digikey_cli.config import PROD_HOST


def _c():
    return DigiKeyClient(make_settings(), token_provider=lambda: "T")


@respx.mock
def test_keyword_search_posts_body():
    route = respx.post(PROD_HOST + "/products/v4/search/keyword").mock(
        return_value=httpx.Response(200, json={"ProductsCount": 1, "Products": []})
    )
    out = products.keyword_search(_c(), "resistor", limit=5)
    assert out["ProductsCount"] == 1
    body = json.loads(route.calls.last.request.content)
    assert body["Keywords"] == "resistor" and body["Limit"] == 5


@respx.mock
def test_keyword_search_manufacturer_filter():
    """v4 wants FilterOptionsRequest.ManufacturerFilter[{Id}]. DigiKey ignores
    unknown request keys silently, so a wrong shape returns unfiltered results
    with a 200 — pin the exact body or the filter regresses invisibly."""
    route = respx.post(PROD_HOST + "/products/v4/search/keyword").mock(
        return_value=httpx.Response(200, json={"ProductsCount": 0, "Products": []})
    )
    products.keyword_search(_c(), "cap", manufacturer_id=1855)
    body = json.loads(route.calls.last.request.content)
    assert body["FilterOptionsRequest"]["ManufacturerFilter"] == [{"Id": 1855}]
    assert "Filters" not in body


@respx.mock
def test_keyword_search_omits_filter_block_when_unfiltered():
    route = respx.post(PROD_HOST + "/products/v4/search/keyword").mock(
        return_value=httpx.Response(200, json={"ProductsCount": 0, "Products": []})
    )
    products.keyword_search(_c(), "cap")
    assert "FilterOptionsRequest" not in json.loads(route.calls.last.request.content)


@respx.mock
def test_product_details_encodes_part():
    respx.get(PROD_HOST + "/products/v4/search/A%2FB/productdetails").mock(
        return_value=httpx.Response(200, json={"Product": {}})
    )
    assert "Product" in products.product_details(_c(), "A/B")


@respx.mock
def test_alternate_packaging_path():
    respx.get(PROD_HOST + "/products/v4/search/LM317LIDR/alternatepackaging").mock(
        return_value=httpx.Response(200, json={"ProductsCount": 3})
    )
    assert products.alternate_packaging(_c(), "LM317LIDR")["ProductsCount"] == 3


@respx.mock
def test_recommended_products_path():
    respx.get(PROD_HOST + "/products/v4/search/LM317LIDR/recommendedproducts").mock(
        return_value=httpx.Response(200, json={"RecommendedProducts": []})
    )
    assert products.recommended_products(_c(), "LM317LIDR") == {"RecommendedProducts": []}
