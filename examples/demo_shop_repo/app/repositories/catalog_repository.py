from __future__ import annotations

from copy import deepcopy

from app.data.seed import PRODUCTS


def list_products() -> list[dict]:
    return deepcopy(PRODUCTS)


def get_product_by_sku(sku: str) -> dict:
    for product in PRODUCTS:
        if product["sku"] == sku:
            return deepcopy(product)
    raise ValueError(f"Unknown sku: {sku}")
