from app.schemas.checkout import CheckoutQuoteRequest
from app.services.checkout_service import build_quote


def test_build_quote_returns_default_tier():
    payload = CheckoutQuoteRequest(sku="ms-01", quantity=1)
    quote = build_quote(payload)
    assert quote["customer_tier"] == "standard"
    assert quote["final_total"] == "53.00"


def test_build_quote_exposes_shipping_fee_for_tiered_quotes():
    payload = CheckoutQuoteRequest(sku="kb-01", quantity=1, customer_tier="gold")
    quote = build_quote(payload)
    assert quote["discount"] == "11.99"
    assert quote["shipping_fee"] == "8.00"
    assert quote["final_total"] == "95.91"


def test_build_quote_exposes_shipping_fee_for_default_mouse():
    payload = CheckoutQuoteRequest(sku="ms-01", quantity=1)
    quote = build_quote(payload)
    assert quote["customer_tier"] == "standard"
    assert quote["subtotal"] == "45.00"
    assert quote["discount"] == "0.00"
    assert quote["shipping_fee"] == "8.00"
    assert quote["final_total"] == "53.00"
