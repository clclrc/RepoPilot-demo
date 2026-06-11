from __future__ import annotations

from pathlib import Path

from app.repair_contract import REPAIR_CONTRACT_PATH, RepairContractBuilder
from run_eval import build_task_prompt


def test_repair_contract_builder_extracts_cancel_order_constraints():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
    task = "\n".join(
        [
            "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "Task type: test_generation",
            "Description: Create missing tests for cancel-order behavior.",
            "Relevant files:",
            "- tests/integration/test_order_flow.py",
            "- tests/services/test_order_service.py",
            "- app/services/order_service.py",
        ]
    )

    contract = RepairContractBuilder().build(repo, task, repo_files)

    assert contract is not None
    assert contract.task_family == "cancel_order.test_generation"
    assert "tests/services/test_checkout_service.py" in contract.must_read_files
    assert "app/services/checkout_service.py" in contract.must_read_files
    assert "app.services.audit_service.get_events" in contract.approved_helpers
    assert "app.repositories.audit_repository.reset_audit_events" not in contract.approved_helpers
    assert any("tests/services/test_checkout_service.py" in item for item in contract.first_patch_priorities)
    assert any("do not add reset_audit_events setup" in item for item in contract.first_patch_priorities)
    assert any("preserve the existing submit_order rollback imports and test bodies" in item for item in contract.first_patch_priorities)
    assert any("Use before/after audit event assertions instead" in item for item in contract.forbidden_test_shapes)
    assert any("submit_order rollback tests or imports" in item for item in contract.forbidden_test_shapes)
    assert any("set_fail_next_save" in item for item in contract.invalid_failure_seams)
    assert any("rollback/failure/preserve-state" in item for item in contract.forbidden_test_shapes)
    rendered = contract.render()
    assert REPAIR_CONTRACT_PATH == "__repopilot_repair_contract__.md"
    assert "## Approved Helpers" in rendered
    assert "No valid cancel_order failure seam" in rendered


def test_repair_contract_builder_reads_validation_command_test_files_for_cancel_order():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
    task = {
        "title": "Add cancel-order flow tests that preserve rollback guarantees",
        "task_type": "test_generation",
        "description": "Create missing tests for cancel-order behavior.",
        "recommended_command": "python -m pytest tests/integration/test_order_flow.py tests/services/test_checkout_service.py tests/services/test_order_service.py -q",
        "target_files": [
            "tests/integration/test_order_flow.py",
            "tests/services/test_order_service.py",
            "app/services/order_service.py",
        ],
    }

    contract = RepairContractBuilder().build(repo, build_task_prompt(task), repo_files)

    assert contract is not None
    assert "tests/services/test_checkout_service.py" in contract.must_read_files
    assert any("tests/services/test_checkout_service.py" in item for item in contract.first_patch_priorities)
    assert any("integration/app-first signal" in item for item in contract.first_patch_priorities)
    assert any("keep tests/services/test_order_service.py on its existing order-detail and audit baseline" in item for item in contract.first_patch_priorities)


def test_repair_contract_builder_keeps_plain_cancel_order_scope_narrow():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
    task = {
        "title": "Create cancel-order flow tests",
        "task_type": "test_generation",
        "description": "Add tests for the cancel-order flow that exercise existing service behavior, inventory release, and audit event recording without bypassing the order service.",
        "recommended_command": "python -m pytest tests/integration/test_cancel_order_flow.py tests/services/test_order_service.py -q",
        "target_files": [
            "tests/integration/test_cancel_order_flow.py",
            "tests/services/test_order_service.py",
            "app/services/order_service.py",
        ],
    }

    contract = RepairContractBuilder().build(repo, build_task_prompt(task), repo_files)

    assert contract is not None
    assert "tests/integration/test_order_flow.py" not in contract.must_read_files
    assert "tests/services/test_checkout_service.py" not in contract.must_read_files
    assert "app/services/checkout_service.py" not in contract.must_read_files


def test_repair_contract_builder_prefers_order_detail_contract_over_negative_quote_mentions():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types from existing audit events without using checkout quote patterns.",
            "Acceptance criteria:",
            "- Tests avoid quote/checkout fields and pricing assertions.",
            "Relevant files:",
            "- tests/api/test_order_audit_projection_api.py",
            "- tests/services/test_order_audit_projection_service.py",
            "- app/services/order_service.py",
            "- app/services/audit_service.py",
            "- app/repositories/audit_repository.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
        ]
    )

    contract = RepairContractBuilder().build(repo, task, repo_files)

    assert contract is not None
    assert contract.task_family == "order_detail.projection"
    assert contract.required_test_files == [
        "tests/api/test_order_audit_projection_api.py",
        "tests/services/test_order_audit_projection_service.py",
    ]
    assert "app.services.audit_service.get_events" in contract.approved_helpers
    assert any("get_audit_events_for_order" in item for item in contract.forbidden_test_shapes)
    rendered = contract.render()
    assert "## Required Target Test Files" in rendered
    assert "tests/api/test_order_audit_projection_api.py" in rendered


def test_repair_contract_builder_mentions_existing_checkout_tests_for_new_quote_field():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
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

    contract = RepairContractBuilder().build(repo, task, repo_files)

    assert contract is not None
    assert contract.task_family == "quote.contract"
    assert any("tests/api/test_checkout_api.py" in item for item in contract.first_patch_priorities)
    assert any("shipping_fee and final_total assertions" in item for item in contract.first_patch_priorities)


def test_repair_contract_builder_extracts_submit_order_rollback_constraints():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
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
            "- app/services/checkout_service.py",
            "- app/repositories/inventory_repository.py",
            "- app/repositories/order_repository.py",
        ]
    )

    contract = RepairContractBuilder().build(repo, task, repo_files)

    assert contract is not None
    assert contract.task_family == "submit_order.rollback_contract"
    assert contract.required_test_files == [
        "tests/integration/test_submit_order_rollback_contract.py",
        "tests/services/test_submit_order_rollback_service.py",
    ]
    assert contract.required_app_paths == [
        "app/repositories/inventory_repository.py",
        "app/repositories/order_repository.py",
        "app/services/checkout_service.py",
    ]
    assert "app.repositories.order_repository.set_fail_next_save" in contract.approved_helpers
    assert "app.repositories.order_repository.list_orders" in contract.approved_helpers
    assert "app.repositories.inventory_repository.get_inventory_by_sku" in contract.approved_helpers
    assert any("reserve_inventory before submit_order" in item for item in contract.forbidden_test_shapes)
    assert any("set_fail_next_save(True)" in item for item in contract.first_patch_priorities)
    assert any("test_submit_order_surfaces_persistence_failure" in item for item in contract.first_patch_priorities)
    assert any("quote serializer/schema/domain files frozen" in item for item in contract.first_patch_priorities)
    assert any("First-patch shape gate" in item for item in contract.notes)
    assert "set_fail_next_save" in contract.render()


def test_repair_contract_builder_extracts_quote_default_bulk_constraints():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
    task = "\n".join(
        [
            "Title: Create quote default and bulk shipping contract tests",
            "Task type: test_generation",
            "Description: Add quote tests covering default mouse quantity 1 and notebook silver quantity 3, deriving shipping_fee and final_total from existing pricing rules and seed data.",
            "Relevant files:",
            "- tests/api/test_quote_default_bulk_shipping_api.py",
            "- tests/services/test_quote_default_bulk_shipping_service.py",
            "- app/services/checkout_service.py",
            "- app/services/pricing_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
            "- app/data/seed.py",
        ]
    )

    contract = RepairContractBuilder().build(repo, task, repo_files)

    assert contract is not None
    assert contract.task_family == "quote.default_bulk_shipping_contract"
    assert contract.required_test_files == [
        "tests/api/test_quote_default_bulk_shipping_api.py",
        "tests/services/test_quote_default_bulk_shipping_service.py",
    ]
    assert "tests/api/test_checkout_api.py" in contract.must_read_files
    assert "tests/services/test_checkout_service.py" in contract.must_read_files
    assert "app/services/pricing_service.py" in contract.must_read_files
    assert any("customer_tier='silver'" in item for item in contract.first_patch_priorities)
    assert any("46.20" in item for item in contract.first_patch_priorities)
    assert any("default request payload with silver-discount expectations" in item for item in contract.forbidden_test_shapes)
    assert any("First-patch shape gate" in item for item in contract.notes)


def test_repair_contract_builder_extracts_order_detail_region_eta_constraints():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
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
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/policies/fulfillment_policy.py",
            "- app/schemas/order.py",
        ]
    )

    contract = RepairContractBuilder().build(repo, task, repo_files)

    assert contract is not None
    assert contract.task_family == "order_detail.region_eta_contract"
    assert contract.required_test_files == [
        "tests/api/test_order_detail_region_eta_api.py",
        "tests/services/test_order_detail_region_eta_service.py",
    ]
    assert "tests/api/test_orders_api.py" in contract.must_read_files
    assert "tests/services/test_order_service.py" in contract.must_read_files
    assert "app/data/seed.py" in contract.must_read_files
    assert "app.policies.fulfillment_policy.estimate_eta_days" in contract.approved_helpers
    assert any("audit_event_count and audit_event_types contract" in item for item in contract.first_patch_priorities)
    assert any("get_fulfillment_eta_days" in item for item in contract.forbidden_test_shapes)
    assert any("First-patch shape gate" in item for item in contract.notes)
    assert "tests/api/test_order_detail_region_eta_api.py" in contract.render()
