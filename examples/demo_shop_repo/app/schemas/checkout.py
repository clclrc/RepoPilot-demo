from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class CheckoutQuoteRequest(BaseModel):
    sku: str
    quantity: int
    customer_tier: Optional[str] = None


class SubmitOrderRequest(BaseModel):
    sku: str
    quantity: int
    customer_tier: Optional[str] = None


class CheckoutQuoteResponse(BaseModel):
    sku: str
    quantity: int
    customer_tier: str
    subtotal: str
    discount: str
    shipping_fee: str
    final_total: str
