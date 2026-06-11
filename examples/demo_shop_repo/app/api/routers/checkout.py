from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas.checkout import CheckoutQuoteRequest, CheckoutQuoteResponse, SubmitOrderRequest
from app.schemas.order import OrderResponse
from app.services.checkout_service import build_quote, submit_order


router = APIRouter(prefix="/checkout", tags=["checkout"])


@router.post("/quote", response_model=CheckoutQuoteResponse)
def quote_checkout(payload: CheckoutQuoteRequest) -> dict:
    try:
        return build_quote(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/submit", response_model=OrderResponse, status_code=201)
def submit_checkout(payload: SubmitOrderRequest) -> dict:
    try:
        return submit_order(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
