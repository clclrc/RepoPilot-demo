PRODUCTS = [
    {"sku": "kb-01", "name": "Keyboard", "category": "electronics", "price": 99.9},
    {"sku": "ms-01", "name": "Mouse", "category": "electronics", "price": 45},
    {"sku": "nb-01", "name": "Notebook", "category": "stationery", "price": 12},
]

INVENTORY = {
    "kb-01": {"sku": "kb-01", "available": 8, "warehouse_region": "east"},
    "ms-01": {"sku": "ms-01", "available": 15, "warehouse_region": "west"},
    "nb-01": {"sku": "nb-01", "available": 50, "warehouse_region": "central"},
}

ORDERS = [
    {
        "id": 1001,
        "status": "submitted",
        "sku": "kb-01",
        "quantity": 1,
        "reserved_quantity": 1,
        "customer_tier": "standard",
        "subtotal": 99.9,
        "discount": 0.0,
        "shipping_fee": 8.0,
        "final_total": 107.9,
        "warehouse_region": "east",
    },
    {
        "id": 1002,
        "status": "submitted",
        "sku": "ms-01",
        "quantity": 2,
        "reserved_quantity": 2,
        "customer_tier": "silver",
        "subtotal": 90.0,
        "discount": 4.5,
        "shipping_fee": 8.0,
        "final_total": 93.5,
        "warehouse_region": "north",
    }
]

AUDIT_EVENTS = [
    {"order_id": 1001, "event_type": "order_submitted"},
]
