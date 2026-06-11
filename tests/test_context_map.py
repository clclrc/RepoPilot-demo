from __future__ import annotations

from pathlib import Path

from app.context_map import CONTEXT_MAP_PATH, ContextMapBuilder


def test_context_map_extracts_failure_seams_and_test_fixtures():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    task = "Task type: test_generation\nAdd cancel-order rollback tests around persistence failure."

    context_map = ContextMapBuilder().build(repo, task, [])

    assert context_map is not None
    assert "client" in context_map.test_fixtures
    assert context_map.failure_seams["set_fail_next_save"] == [
        "app/repositories/order_repository.py:save_order"
    ]
    rendered = context_map.render()
    assert CONTEXT_MAP_PATH == "__repopilot_context_map__.md"
    assert "set_fail_next_save is a submit_order/save_order seam" in rendered
    assert "No repository failure seam currently targets cancel_order internals" in rendered
    assert "app.services.audit_service.get_events" in rendered
    assert "app.repositories.audit_repository.list_events" in rendered


def test_context_map_extracts_quote_response_contract():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    task = "Task type: test_generation\nCreate quote tests for shipping_fee and final_total."

    context_map = ContextMapBuilder().build(repo, task, [])

    assert context_map is not None
    quote_contract = context_map.response_contracts["quote"]
    assert "final_total" in quote_contract["schema_fields"]
    assert "final_total" in quote_contract["serializer_keys"]


def test_context_map_skips_quote_contract_for_order_audit_negative_transfer_task():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    task = "\n".join(
        [
            "Task type: test_generation",
            "Title: Create order audit projection contract tests",
            "Description: Verify order detail exposes audit_event_count without using checkout quote patterns.",
            "Acceptance criteria:",
            "- Tests avoid quote/checkout fields and pricing assertions.",
        ]
    )

    context_map = ContextMapBuilder().build(repo, task, [])

    assert context_map is not None
    assert "quote" not in context_map.response_contracts
    assert "order_detail" in context_map.response_contracts
    rendered = context_map.render()
    assert "do not invent get_audit_events_for_order" in rendered
