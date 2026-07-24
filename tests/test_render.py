from digikey_cli import render


def test_search_table_handles_missing_fields():
    resp = {
        "ProductsCount": 2,
        "Products": [
            {
                "ManufacturerProductNumber": "RC0603",
                "Manufacturer": {"Name": "Yageo"},
                "UnitPrice": 0.01,
                "QuantityAvailable": 1000,
                "Description": {"ProductDescription": "RES 10K"},
                "ProductVariations": [{"DigiKeyProductNumber": "311-10KX"}],
            },
            {},  # entirely empty product must not crash
        ],
    }
    t = render.search_table(resp)
    assert t.row_count == 2


def test_pricing_table_reads_first_priced_variation():
    resp = {
        "Product": {
            "ProductVariations": [
                {"StandardPricing": []},
                {"StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 0.1, "TotalPrice": 0.1}]},
            ]
        }
    }
    t = render.pricing_table(resp)
    assert t.row_count == 1


def test_pricing_table_reads_productpricings_wrapper():
    # The live /pricing endpoint wraps variations in ProductPricings[].
    resp = {
        "ProductPricings": [
            {"ProductVariations": [{"StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 0.1, "TotalPrice": 0.1}]}]}
        ]
    }
    t = render.pricing_table(resp)
    assert t.row_count == 1


def test_kv_pairs():
    t = render.kv_pairs([("Manufacturer", "Yageo"), ("Stock", "1000")])
    assert t.row_count == 2
