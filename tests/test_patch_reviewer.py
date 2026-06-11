from __future__ import annotations

from pathlib import Path

from app.patch_reviewer import PatchReviewer
from app.state import PatchFile, PatchPlan


def test_patch_reviewer_rejects_checkout_schema_contract_removal(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        """
class SubmitOrderRequest:
    sku: str
    quantity: int
    customer_tier: str

class CheckoutQuoteRequest:
    sku: str
    quantity: int
    customer_tier: str = "standard"

class CheckoutQuoteResponse:
    sku: str
    quantity: int
    customer_tier: str
    subtotal: str
    discount: str
    final_total: str
""",
        encoding="utf-8",
    )
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/schemas/checkout.py",
                reason="Change schema",
                new_content="""
class SubmitOrderRequest:
    sku: str
    quantity: int

class CheckoutQuoteRequest:
    sku: str
    quantity: int
    customer_tier: str = "standard"

class CheckoutQuoteResponse:
    sku: str
    quantity: int
    customer_tier: str
    subtotal: str
    discount: str
    final_total: str
""",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Fix checkout")

    assert not result.accepted
    assert any(finding.rule_id == "schema_fields_removed" for finding in result.findings)


def test_patch_reviewer_rejects_checkout_schema_class_deletion(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        """
class CheckoutQuoteResponse:
    sku: str
    quantity: int
    customer_tier: str
    subtotal: str
    discount: str
    final_total: str
""",
        encoding="utf-8",
    )
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/schemas/checkout.py",
                reason="Rewrite schema",
                new_content="class SubmitOrderRequest:\n    sku: str\n    quantity: int\n    customer_tier: str\n",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Fix checkout")

    assert not result.accepted
    assert any("CheckoutQuoteResponse existed before" in finding.message for finding in result.findings)


def test_patch_reviewer_rejects_quote_serializer_contract_removal(tmp_path: Path):
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "serializers" / "quote_serializer.py").write_text(
        """
def serialize_quote(quote):
    return {
        "sku": quote.sku,
        "quantity": quote.quantity,
        "customer_tier": quote.customer_tier,
        "subtotal": quote.subtotal,
        "discount": quote.discount,
        "final_total": quote.final_total,
        "shipping_fee": quote.shipping_fee,
    }
""",
        encoding="utf-8",
    )
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="Change serializer",
                new_content="""
def serialize_quote(quote):
    return {
        "sku": quote.sku,
        "quantity": quote.quantity,
        "subtotal": quote.subtotal,
        "discount": quote.discount,
    }
""",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Expose quote shipping_fee", failure_context="KeyError: shipping_fee")

    assert not result.accepted
    assert any(finding.rule_id == "serializer_keys_removed" for finding in result.findings)


def test_patch_reviewer_rejects_quote_serializer_function_deletion(tmp_path: Path):
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "serializers" / "quote_serializer.py").write_text(
        "def serialize_quote(quote):\n    return {\"sku\": quote.sku}\n",
        encoding="utf-8",
    )
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="Rewrite serializer",
                new_content="def other_serializer(value):\n    return {}\n",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Expose quote shipping_fee")

    assert not result.accepted
    assert any("serialize_quote existed before" in finding.message for finding in result.findings)


def test_patch_reviewer_rejects_invented_failure_hook(tmp_path: Path):
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add rollback test",
                new_content="def test_rollback(repo):\n    repo.set_fail_next_release(True)\n",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Create cancel-order flow tests")

    assert not result.accepted
    assert any(finding.rule_id == "invented_failure_hook" for finding in result.findings)


def test_patch_reviewer_allows_existing_failure_hook(tmp_path: Path):
    (tmp_path / "app" / "repositories").mkdir(parents=True)
    (tmp_path / "app" / "repositories" / "inventory_repository.py").write_text(
        "def set_fail_next_release(value):\n    pass\n",
        encoding="utf-8",
    )
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add rollback test",
                new_content="def test_rollback(repo):\n    repo.set_fail_next_release(True)\n",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Create cancel-order flow tests")

    assert result.accepted


def test_patch_reviewer_rejects_tests_only_with_app_clusters(tmp_path: Path):
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add cancel tests",
                new_content="def test_cancel_order():\n    assert True\n",
            )
        ]
    )

    result = reviewer.review(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        active_clusters=["quote_projection", "cancel_order_flow"],
    )

    assert not result.accepted
    assert any(finding.rule_id == "tests_only_with_app_clusters" for finding in result.findings)


def test_patch_reviewer_rejects_synthetic_cancel_rollback_test(tmp_path: Path):
    reviewer = PatchReviewer()
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add cancel rollback test",
                new_content="""
def test_cancel_order_rollback(service):
    service.cancel_order("o1")
    raise ValueError("Simulate persistence failure")
""",
            )
        ]
    )

    result = reviewer.review(patch, tmp_path, "Create cancel-order flow tests")

    assert not result.accepted
    assert any(finding.rule_id == "synthetic_cancel_rollback_test" for finding in result.findings)
