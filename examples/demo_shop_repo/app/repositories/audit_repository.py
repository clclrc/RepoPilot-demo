from __future__ import annotations

from copy import deepcopy

from app.data.seed import AUDIT_EVENTS


_AUDIT_EVENTS = deepcopy(AUDIT_EVENTS)


def reset_audit_events() -> None:
    global _AUDIT_EVENTS
    _AUDIT_EVENTS = deepcopy(AUDIT_EVENTS)


def append_event(order_id: int, event_type: str) -> dict:
    event = {"order_id": order_id, "event_type": event_type}
    _AUDIT_EVENTS.append(deepcopy(event))
    return deepcopy(event)


def list_events() -> list[dict]:
    return deepcopy(_AUDIT_EVENTS)


def list_events_for_order(order_id: int) -> list[dict]:
    return [deepcopy(event) for event in _AUDIT_EVENTS if event["order_id"] == order_id]
