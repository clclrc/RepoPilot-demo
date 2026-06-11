from __future__ import annotations

from app.domain.order_lifecycle import can_cancel, mark_canceled
from app.repositories.inventory_repository import release_inventory
from app.repositories.order_repository import get_order_by_id, update_order
from app.serializers.order_serializer import serialize_order
from app.services.audit_service import get_events_for_order, record_event


def get_order_detail(order_id: int) -> dict:
    order = get_order_by_id(order_id)
    events = get_events_for_order(order_id)
    order["audit_event_count"] = len(events)
    order["audit_event_types"] = [event["event_type"] for event in events]
    return serialize_order(order)


def cancel_order(order_id: int) -> dict:
    order = get_order_by_id(order_id)
    if not can_cancel(order):
        raise ValueError("Order cannot be canceled.")
    release_inventory(order["sku"], order["reserved_quantity"])
    updated = update_order(order_id, mark_canceled(order))
    record_event(order_id, "order_canceled")
    return {
        "id": updated["id"],
        "status": updated["status"],
        "released_quantity": order["reserved_quantity"],
    }


def reset_order_state() -> None:
    from app.repositories.audit_repository import reset_audit_events
    from app.repositories.inventory_repository import reset_inventory
    from app.repositories.order_repository import reset_orders

    reset_inventory()
    reset_orders()
    reset_audit_events()
