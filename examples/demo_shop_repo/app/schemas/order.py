from __future__ import annotations

from pydantic import BaseModel


class OrderResponse(BaseModel):
    id: int
    status: str
    sku: str
    quantity: int
    reserved_quantity: int
    customer_tier: str
    subtotal: str
    discount: str
    shipping_fee: str
    final_total: str
    warehouse_region: str
    fulfillment_eta_days: int
    audit_event_count: int
    audit_event_types: list[str]


class CancelOrderResponse(BaseModel):
    id: int
    status: str
    released_quantity: int
