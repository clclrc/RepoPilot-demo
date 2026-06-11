from __future__ import annotations


def can_cancel(order: dict) -> bool:
    return order["status"] in {"submitted", "reserved"}


def mark_canceled(order: dict) -> dict:
    updated = dict(order)
    updated["status"] = "canceled"
    return updated
