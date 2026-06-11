from __future__ import annotations

from app.domain.checkout_quote import build_quote_summary
from app.repositories.catalog_repository import get_product_by_sku
from app.repositories.inventory_repository import release_inventory, reserve_inventory
from app.repositories.order_repository import save_order
from app.serializers.order_serializer import serialize_order
from app.serializers.quote_serializer import serialize_quote
from app.services.audit_service import record_event
from app.services.pricing_service import calculate_discount, calculate_shipping_fee
from app.schemas.checkout import CheckoutQuoteRequest, SubmitOrderRequest


def build_quote(payload: CheckoutQuoteRequest) -> dict:
    product = get_product_by_sku(payload.sku)
    subtotal = product["price"] * payload.quantity
    discount = calculate_discount(subtotal, payload.customer_tier)
    shipping_fee = calculate_shipping_fee(payload.quantity)
    quote = build_quote_summary(
        sku=payload.sku,
        quantity=payload.quantity,
        subtotal=subtotal,
        discount=discount,
        shipping_fee=shipping_fee,
        customer_tier=payload.customer_tier,
    )
    return serialize_quote(quote)


def submit_order(payload: SubmitOrderRequest) -> dict:
    product = get_product_by_sku(payload.sku)
    inventory = reserve_inventory(payload.sku, payload.quantity)
    subtotal = product["price"] * payload.quantity
    discount = calculate_discount(subtotal, payload.customer_tier)
    shipping_fee = calculate_shipping_fee(payload.quantity)
    order = {
        "id": 2000 + payload.quantity,
        "status": "submitted",
        "sku": payload.sku,
        "quantity": payload.quantity,
        "reserved_quantity": payload.quantity,
        "customer_tier": payload.customer_tier or "standard",
        "subtotal": subtotal,
        "discount": discount,
        "shipping_fee": shipping_fee,
        "final_total": subtotal - discount + shipping_fee,
        "warehouse_region": inventory["warehouse_region"],
    }
    try:
        saved = save_order(order)
    except ValueError:
        release_inventory(payload.sku, payload.quantity)
        raise
    record_event(saved["id"], "order_submitted")
    return serialize_order(saved)
