from __future__ import annotations

from app.repositories.audit_repository import append_event, list_events


def record_event(order_id: int, event_type: str) -> dict:
    return append_event(order_id, event_type)


def get_events() -> list[dict]:
    return list_events()
