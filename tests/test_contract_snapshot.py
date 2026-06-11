from __future__ import annotations

from pathlib import Path

from app.contract_snapshot import ContractSnapshotter


def test_contract_snapshot_extracts_schema_serializer_signature_and_response_model(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "services").mkdir(parents=True)
    (tmp_path / "app" / "api" / "routers").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        "class CheckoutQuoteResponse:\n    sku: str\n    shipping_fee: str\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "serializers" / "quote_serializer.py").write_text(
        "def serialize_quote(quote):\n    return {\"sku\": quote.sku, \"shipping_fee\": quote.shipping_fee}\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "services" / "checkout_service.py").write_text(
        "def build_quote(payload, *, include_shipping=True):\n    return {}\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "api" / "routers" / "checkout.py").write_text(
        "router = object()\n@router.post('/quote', response_model=CheckoutQuoteResponse)\ndef quote():\n    return {}\n",
        encoding="utf-8",
    )

    snapshot = ContractSnapshotter().capture(tmp_path)

    assert snapshot.schema_fields["app/schemas/checkout.py:CheckoutQuoteResponse"] == {"sku", "shipping_fee"}
    assert snapshot.serializer_keys["app/serializers/quote_serializer.py:serialize_quote"] == {"sku", "shipping_fee"}
    assert snapshot.public_functions["app/services/checkout_service.py:build_quote"] == "(payload, include_shipping)"
    assert snapshot.router_response_models["app/api/routers/checkout.py:quote"] == "CheckoutQuoteResponse"
