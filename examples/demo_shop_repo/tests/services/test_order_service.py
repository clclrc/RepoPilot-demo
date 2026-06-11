from app.repositories.inventory_repository import get_inventory_by_sku
from app.services.order_service import cancel_order, get_order_detail


def test_cancel_order_releases_reserved_quantity():
    payload = cancel_order(1001)
    assert payload["status"] == "canceled"
    assert payload["released_quantity"] == 1


def test_get_order_detail_exposes_audit_event_count():
    detail = get_order_detail(1001)
    assert detail["audit_event_count"] == 1


def test_get_order_detail_uses_region_fallback_eta():
    detail = get_order_detail(1002)
    assert detail["fulfillment_eta_days"] == 4


def test_get_order_detail_exposes_warehouse_region():
    detail = get_order_detail(1001)
    assert detail["warehouse_region"] == "east"


def test_get_order_detail_exposes_audit_event_types():
    detail = get_order_detail(1001)
    assert detail["audit_event_types"] == ["order_submitted"]


def test_cancel_order_restores_inventory_count():
    before = get_inventory_by_sku("kb-01")
    cancel_order(1001)
    after = get_inventory_by_sku("kb-01")
    assert after["available"] == before["available"] + 1
