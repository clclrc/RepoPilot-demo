def test_get_order_detail_exposes_audit_event_count(client):
    response = client.get("/orders/1001")
    assert response.status_code == 200
    payload = response.json()
    assert payload["audit_event_count"] == 1


def test_get_order_detail_uses_region_fallback_eta(client):
    response = client.get("/orders/1002")
    assert response.status_code == 200
    payload = response.json()
    assert payload["fulfillment_eta_days"] == 4


def test_get_order_detail_exposes_warehouse_region(client):
    response = client.get("/orders/1001")
    assert response.status_code == 200
    payload = response.json()
    assert payload["warehouse_region"] == "east"


def test_get_order_detail_exposes_audit_event_types(client):
    response = client.get("/orders/1001")
    assert response.status_code == 200
    payload = response.json()
    assert payload["audit_event_types"] == ["order_submitted"]
