from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas.order import CancelOrderResponse, OrderResponse
from app.services.order_service import cancel_order, get_order_detail


router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(order_id: int) -> dict:
    try:
        return get_order_detail(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{order_id}/cancel", response_model=CancelOrderResponse)
def cancel_existing_order(order_id: int) -> dict:
    try:
        return cancel_order(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
