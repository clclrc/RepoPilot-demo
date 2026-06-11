from __future__ import annotations

from copy import deepcopy

from app.data.seed import ORDERS


_ORDERS = deepcopy(ORDERS)
_FAIL_NEXT_SAVE = False


def reset_orders() -> None:
    global _ORDERS, _FAIL_NEXT_SAVE
    _ORDERS = deepcopy(ORDERS)
    _FAIL_NEXT_SAVE = False


def set_fail_next_save(value: bool) -> None:
    global _FAIL_NEXT_SAVE
    _FAIL_NEXT_SAVE = value


def list_orders() -> list[dict]:
    return deepcopy(_ORDERS)


def get_order_by_id(order_id: int) -> dict:
    for order in _ORDERS:
        if order["id"] == order_id:
            return deepcopy(order)
    raise ValueError(f"Unknown order: {order_id}")


def save_order(order: dict) -> dict:
    global _FAIL_NEXT_SAVE
    if _FAIL_NEXT_SAVE:
        _FAIL_NEXT_SAVE = False
        raise ValueError("Order persistence failed.")
    _ORDERS.append(deepcopy(order))
    return deepcopy(order)


def update_order(order_id: int, changes: dict) -> dict:
    for index, order in enumerate(_ORDERS):
        if order["id"] == order_id:
            updated = deepcopy(order)
            updated.update(changes)
            _ORDERS[index] = deepcopy(updated)
            return deepcopy(updated)
    raise ValueError(f"Unknown order: {order_id}")
