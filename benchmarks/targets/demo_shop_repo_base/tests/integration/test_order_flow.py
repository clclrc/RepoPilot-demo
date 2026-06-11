from app.repositories.inventory_repository import get_inventory_by_sku
from app.repositories.order_repository import list_orders, set_fail_next_save
from app.schemas.checkout import SubmitOrderRequest
from app.services.checkout_service import submit_order


def test_submit_order_persists_new_order():
    before_orders = list_orders()
    payload = SubmitOrderRequest(sku="ms-01", quantity=2)
    created = submit_order(payload)
    assert created["status"] == "submitted"
    orders = list_orders()
    assert len(orders) == len(before_orders) + 1


def test_submit_order_surfaces_persistence_failure():
    set_fail_next_save(True)
    before = get_inventory_by_sku("ms-01")
    payload = SubmitOrderRequest(sku="ms-01", quantity=1)
    try:
        submit_order(payload)
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError when order persistence fails.")
    after = get_inventory_by_sku("ms-01")
    assert after["available"] == before["available"]


def test_submit_order_does_not_append_order_on_persistence_failure():
    set_fail_next_save(True)
    before_orders = list_orders()
    payload = SubmitOrderRequest(sku="ms-01", quantity=1)
    try:
        submit_order(payload)
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError when order persistence fails.")
    after_orders = list_orders()
    assert after_orders == before_orders
