from __future__ import annotations

from app.task_parser import (
    extract_acceptance_criteria,
    extract_relevant_files,
    has_order_audit_projection_only_surface,
    has_order_audit_projection_surface,
    has_order_detail_region_eta_surface,
    has_quote_default_bulk_surface,
    has_quote_surface,
    has_submit_order_rollback_surface,
)
from run_eval import build_task_prompt


def test_extract_relevant_files_from_task_prompt():
    task = "\n".join(
        [
            "Title: Add display_name field",
            "Acceptance criteria:",
            "- include display_name",
            "Relevant files:",
            "- app/schemas/item.py",
            "- app/services/item_service.py",
        ]
    )

    assert extract_relevant_files(task) == [
        "app/schemas/item.py",
        "app/services/item_service.py",
    ]


def test_extract_relevant_files_includes_validation_command_test_files():
    task = "\n".join(
        [
            "Title: Add cancel-order flow tests",
            "Relevant files:",
            "- tests/integration/test_order_flow.py",
            "- app/services/order_service.py",
            "Validation command test files:",
            "- tests/services/test_checkout_service.py",
            "- tests/services/test_order_service.py",
        ]
    )

    assert extract_relevant_files(task) == [
        "tests/integration/test_order_flow.py",
        "app/services/order_service.py",
        "tests/services/test_checkout_service.py",
        "tests/services/test_order_service.py",
    ]


def test_extract_acceptance_criteria_from_task_prompt():
    task = "\n".join(
        [
            "Title: Add tests",
            "Acceptance criteria:",
            "- cover default stock behavior",
            "- all tests pass",
            "Notes: keep existing style",
        ]
    )

    assert extract_acceptance_criteria(task) == [
        "cover default stock behavior",
        "all tests pass",
    ]


def test_has_quote_surface_ignores_negative_order_detail_quote_mentions():
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Description: Verify order detail exposes audit_event_count without using checkout quote patterns.",
            "Acceptance criteria:",
            "- Tests avoid quote/checkout fields and pricing assertions.",
            "Notes: avoid quote negative transfer.",
        ]
    )

    assert has_quote_surface(task) is False


def test_has_quote_surface_ignores_checkout_file_mentions_without_quote_intent():
    task = build_task_prompt(
        {
            "title": "Add cancel-order flow tests that preserve rollback guarantees",
            "task_type": "test_generation",
            "description": "Create missing tests for cancel-order behavior using existing integration and service entrypoints.",
            "recommended_command": "python -m pytest tests/integration/test_order_flow.py tests/services/test_checkout_service.py tests/services/test_order_service.py -q",
            "target_files": [
                "tests/integration/test_order_flow.py",
                "tests/services/test_order_service.py",
                "app/services/order_service.py",
            ],
        }
    )

    assert has_quote_surface(task) is False


def test_has_submit_order_rollback_surface_detects_target_files():
    task = "\n".join(
        [
            "Title: Create submit-order persistence rollback contract tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/integration/test_submit_order_rollback_contract.py",
            "- tests/services/test_submit_order_rollback_service.py",
            "- app/services/checkout_service.py",
        ]
    )

    assert has_submit_order_rollback_surface(task) is True


def test_has_submit_order_rollback_surface_detects_textual_signals():
    task = "\n".join(
        [
            "Title: Verify submit_order rollback semantics",
            "Description: Add tests that assert submit_order restores inventory when persistence fails.",
            "Acceptance criteria:",
            "- Tests use set_fail_next_save(True).",
        ]
    )

    assert has_submit_order_rollback_surface(task) is True


def test_has_order_detail_region_eta_surface_detects_target_files():
    task = "\n".join(
        [
            "Title: Create order detail region and ETA contract tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/api/test_order_detail_region_eta_api.py",
            "- tests/services/test_order_detail_region_eta_service.py",
            "- app/services/order_service.py",
        ]
    )

    assert has_order_detail_region_eta_surface(task) is True


def test_has_order_detail_region_eta_surface_does_not_match_order_audit_task():
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types from existing audit events.",
        ]
    )

    assert has_order_detail_region_eta_surface(task) is False


def test_has_order_audit_projection_surface_detects_target_files():
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/api/test_order_audit_projection_api.py",
            "- tests/services/test_order_audit_projection_service.py",
            "- app/services/order_service.py",
        ]
    )

    assert has_order_audit_projection_surface(task) is True


def test_has_order_audit_projection_only_surface_excludes_region_eta_tasks():
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Description: Add API and service tests that verify order detail exposes audit_event_count, audit_event_types, warehouse_region, and fulfillment_eta_days.",
        ]
    )

    assert has_order_audit_projection_surface(task) is True
    assert has_order_audit_projection_only_surface(task) is False


def test_has_quote_default_bulk_surface_detects_target_files():
    task = "\n".join(
        [
            "Title: Create quote default and bulk shipping contract tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/api/test_quote_default_bulk_shipping_api.py",
            "- tests/services/test_quote_default_bulk_shipping_service.py",
            "- app/services/pricing_service.py",
        ]
    )

    assert has_quote_default_bulk_surface(task) is True


def test_has_quote_default_bulk_surface_detects_textual_signals():
    task = "\n".join(
        [
            "Title: Create quote default and bulk shipping contract tests",
            "Task type: test_generation",
            "Description: Add quote tests covering default mouse quantity 1 and notebook silver quantity 3, deriving shipping_fee and final_total from pricing rules.",
        ]
    )

    assert has_quote_default_bulk_surface(task) is True
