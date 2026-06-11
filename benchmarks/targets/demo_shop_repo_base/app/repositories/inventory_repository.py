from __future__ import annotations

from copy import deepcopy

from app.data.seed import INVENTORY


_INVENTORY = deepcopy(INVENTORY)


def reset_inventory() -> None:
    global _INVENTORY
    _INVENTORY = deepcopy(INVENTORY)


def get_inventory_by_sku(sku: str) -> dict:
    item = _INVENTORY.get(sku)
    if item is None:
        raise ValueError(f"Unknown inventory sku: {sku}")
    return deepcopy(item)


def reserve_inventory(sku: str, quantity: int) -> dict:
    current = _INVENTORY.get(sku)
    if current is None:
        raise ValueError(f"Unknown inventory sku: {sku}")
    if current["available"] < quantity:
        raise ValueError("Insufficient inventory.")
    current["available"] -= quantity
    return deepcopy(current)


def release_inventory(sku: str, quantity: int) -> dict:
    current = _INVENTORY.get(sku)
    if current is None:
        raise ValueError(f"Unknown inventory sku: {sku}")
    current["available"] += quantity
    return deepcopy(current)
