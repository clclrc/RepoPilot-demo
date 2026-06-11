from __future__ import annotations


def build_quote_summary(
    *,
    sku: str,
    quantity: int,
    subtotal: float,
    discount: float,
    shipping_fee: float,
    customer_tier: str | None,
) -> dict:
    return {
        "sku": sku,
        "quantity": quantity,
        "customer_tier": customer_tier or "standard",
        "subtotal": subtotal,
        "discount": discount,
        "shipping_fee": shipping_fee,
        "final_total": subtotal - discount + shipping_fee,
    }
