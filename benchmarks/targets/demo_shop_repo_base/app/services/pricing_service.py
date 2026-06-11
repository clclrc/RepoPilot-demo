from __future__ import annotations


def calculate_discount(subtotal: float, customer_tier: str | None) -> float:
    if customer_tier == "gold":
        return round(subtotal * 0.12, 2)
    if customer_tier == "silver":
        return round(subtotal * 0.05, 2)
    return 0.0


def calculate_shipping_fee(quantity: int) -> float:
    return 8.0 if quantity <= 2 else 12.0
