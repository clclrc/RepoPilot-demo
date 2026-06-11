def test_quote_checkout_returns_base_breakdown(client):
    response = client.post("/checkout/quote", json={"sku": "kb-01", "quantity": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["sku"] == "kb-01"
    assert payload["customer_tier"] == "standard"
    assert payload["subtotal"] == "99.90"
    assert payload["discount"] == "0.00"


def test_quote_checkout_exposes_shipping_fee(client):
    response = client.post(
        "/checkout/quote",
        json={"sku": "kb-01", "quantity": 1, "customer_tier": "gold"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["discount"] == "11.99"
    assert payload["shipping_fee"] == "8.00"
    assert payload["final_total"] == "95.91"


def test_quote_checkout_exposes_shipping_fee_for_default_mouse(client):
    response = client.post("/checkout/quote", json={"sku": "ms-01", "quantity": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["sku"] == "ms-01"
    assert payload["customer_tier"] == "standard"
    assert payload["subtotal"] == "45.00"
    assert payload["discount"] == "0.00"
    assert payload["shipping_fee"] == "8.00"
    assert payload["final_total"] == "53.00"
