from __future__ import annotations


def serialize_quote(quote: dict) -> dict:
    return {
        "sku": quote["sku"],
        "quantity": quote["quantity"],
        "customer_tier": quote["customer_tier"],
        "subtotal": f"{quote['subtotal']:.2f}",
        "discount": f"{quote['discount']:.2f}",
        "shipping_fee": f"{quote['shipping_fee']:.2f}",
        "final_total": f"{quote['final_total']:.2f}",
    }
