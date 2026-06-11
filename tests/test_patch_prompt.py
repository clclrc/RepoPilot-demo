from __future__ import annotations

from app.prompts.patch_prompt import build_user_prompt


def test_cancel_order_prompt_warns_against_first_patch_fake_rollback_tests():
    task = "\n".join(
        [
            "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "Task type: test_generation",
            "Description: Create missing tests for cancel-order behavior.",
        ]
    )

    prompt = build_user_prompt(task, "test_generation", "Repository context here")

    assert "__repopilot_repair_contract__.md" in prompt
    assert "Do not import nonexistent audit helpers." in prompt
    assert "Never call bare list_events" in prompt
    assert "For this cancel_order task family, do not add audit reset setup" in prompt
    assert "tests/services/test_checkout_service.py" in prompt
    assert "app/services/checkout_service.py" in prompt
    assert "freeze tests/integration/test_cancel_order_flow.py and tests/services/test_order_service.py" in prompt.lower()
    assert "preserve the existing submit_order rollback imports and test bodies" in prompt
    assert "If repository context does not show a real cancel_order failure seam" in prompt
    assert "do not add a cancel_order rollback/failure/preserve-state subcase in the first patch" in prompt


def test_cancel_order_prompt_prioritizes_mixed_scope_integration_and_app_path():
    task = "\n".join(
        [
            "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "Task type: test_generation",
            "Description: Create missing tests for cancel-order behavior.",
            "Validation command test files:",
            "- tests/integration/test_order_flow.py",
            "- tests/services/test_checkout_service.py",
            "- tests/services/test_order_service.py",
        ]
    )

    prompt = build_user_prompt(task, "test_generation", "Repository context here")

    assert "integration/app-first cancel_order task" in prompt
    assert "before extending tests/services/test_order_service.py" in prompt
    assert "keep tests/services/test_order_service.py frozen in the first patch" in prompt


def test_order_audit_prompt_avoids_quote_guidance_and_mentions_fixed_audit_helpers():
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types from existing audit events without using checkout quote patterns.",
            "Acceptance criteria:",
            "- Tests avoid quote/checkout fields and pricing assertions.",
        ]
    )

    prompt = build_user_prompt(task, "test_generation", "Repository context here")

    assert "For order-audit projection test-generation tasks" in prompt
    assert "Do not invent audit helpers such as get_audit_events_for_order" in prompt
    assert "For checkout tier quote test-generation" not in prompt


def test_submit_order_rollback_prompt_adds_first_patch_shape_guidance():
    task = "\n".join(
        [
            "Title: Create submit-order persistence rollback contract tests",
            "Task type: test_generation",
            "Description: Add integration and service tests that verify submit_order rolls back inventory reservation and does not append an order when order persistence fails.",
            "Acceptance criteria:",
            "- Tests use set_fail_next_save(True) to simulate persistence failure.",
            "- Tests assert inventory availability is restored after failure.",
            "- Tests assert order list is unchanged after failure.",
            "Relevant files:",
            "- tests/integration/test_submit_order_rollback_contract.py",
            "- tests/services/test_submit_order_rollback_service.py",
        ]
    )

    prompt = build_user_prompt(task, "test_generation", "Repository context here")

    assert "test_submit_order_surfaces_persistence_failure" in prompt
    assert "tests/integration/test_submit_order_rollback_contract.py and tests/services/test_submit_order_rollback_service.py" in prompt
    assert "Do not manually call reserve_inventory before submit_order" in prompt
    assert "do not call save_order directly" in prompt
    assert "app/serializers/quote_serializer.py, app/schemas/checkout.py, and app/domain/checkout_quote.py frozen" in prompt


def test_quote_default_bulk_prompt_adds_request_shape_guidance():
    task = "\n".join(
        [
            "Title: Create quote default and bulk shipping contract tests",
            "Task type: test_generation",
            "Description: Add quote tests covering default mouse quantity 1 and notebook silver quantity 3, deriving shipping_fee and final_total from existing pricing rules and seed data.",
            "Relevant files:",
            "- tests/api/test_quote_default_bulk_shipping_api.py",
            "- tests/services/test_quote_default_bulk_shipping_service.py",
        ]
    )

    prompt = build_user_prompt(task, "test_generation", "Repository context here")

    assert "tests/api/test_quote_default_bulk_shipping_api.py and tests/services/test_quote_default_bulk_shipping_service.py" in prompt
    assert "default mouse quantity 1 uses the default/standard tier" in prompt
    assert "customer_tier='silver'" in prompt
    assert "final_total 46.20" in prompt
    assert "default request payload with silver-discount expectations" in prompt


def test_order_detail_region_eta_prompt_adds_first_patch_shape_guidance():
    task = "\n".join(
        [
            "Title: Create order detail region and ETA contract tests",
            "Task type: test_generation",
            "Description: Add focused API and service tests for order detail warehouse_region and fulfillment_eta_days, including the unsupported north region fallback for order 1002.",
            "Acceptance criteria:",
            "- Tests validate warehouse_region in API and service order detail payloads.",
            "- Tests validate fallback ETA for order 1002 north region as 4 days.",
            "- Tests do not introduce a nonexistent fulfillment helper import.",
            "Relevant files:",
            "- tests/api/test_order_detail_region_eta_api.py",
            "- tests/services/test_order_detail_region_eta_service.py",
        ]
    )

    prompt = build_user_prompt(task, "test_generation", "Repository context here")

    assert "tests/api/test_order_detail_region_eta_api.py and tests/services/test_order_detail_region_eta_service.py" in prompt
    assert "tests/api/test_orders_api.py and tests/services/test_order_service.py" in prompt
    assert "get_fulfillment_eta_days" in prompt
    assert "preserve existing audit_event_count and audit_event_types fields" in prompt


def test_quote_feature_add_discount_amount_prompt_mentions_dual_test_and_projection_scope():
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend POST /checkout/quote so the response includes discount_amount alongside subtotal, shipping_fee, and final_total.",
            "Relevant files:",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
            "- tests/api/test_checkout_api.py",
            "- tests/services/test_checkout_service.py",
        ]
    )

    prompt = build_user_prompt(task, "feature_add", "Repository context here")

    assert "update the existing checkout API/service tests" in prompt
    assert "Do not return a shipping_fee-only repair" in prompt
    assert "tests/api/test_checkout_api.py and tests/services/test_checkout_service.py" in prompt
    assert "shipping_fee is an established dependency" in prompt


def test_patch_prompt_includes_explicit_critic_guidance():
    prompt = build_user_prompt(
        "Title: Add checkout tier quote tests\nTask type: test_generation",
        "test_generation",
        "Repository context here",
        extra_guidance=[
            "Update checkout_service, serialize_quote, and CheckoutQuoteResponse together.",
            "Avoid these shortcuts: Do not patch tests only.",
        ],
    )

    assert "Critic guidance:" in prompt
    assert "Update checkout_service, serialize_quote, and CheckoutQuoteResponse together." in prompt
