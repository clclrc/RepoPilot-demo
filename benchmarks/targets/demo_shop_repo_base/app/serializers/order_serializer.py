from __future__ import annotations

from app.policies.fulfillment_policy import estimate_eta_days


def serialize_order(order: dict) -> dict:
    return {
        "id": order["id"],
        "status": order["status"],
        "sku": order["sku"],
        "quantity": order["quantity"],
        "reserved_quantity": order.get("reserved_quantity", 0),
        "customer_tier": order.get("customer_tier", "standard"),
        "subtotal": f"{order['subtotal']:.2f}",
        "discount": f"{order['discount']:.2f}",
        "shipping_fee": f"{order['shipping_fee']:.2f}",
        "final_total": f"{order['final_total']:.2f}",
        "fulfillment_eta_days": estimate_eta_days(order.get("warehouse_region", "unknown")),
    }
