from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.context_builder import ContextBuilder
import json

import pytest

from app.memory import MemoryCatalog, MemoryCatalogError, MemoryStore
from app.planner import Planner


class FakeLLMClient:
    def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
        return {
            "task_type": "test_generation",
            "goal": "Create quote tests",
            "search_queries": [],
            "candidate_paths": [],
            "validation_command": "pytest",
        }


def test_memory_catalog_loads_layered_entries():
    root = Path(__file__).resolve().parents[1]
    catalog = MemoryCatalog(root)

    entry_ids = {entry.id for entry in catalog.entries}
    assert "memory_quote_contract_repair" in entry_ids
    assert "memory_test_generation_entrypoints" in entry_ids
    assert "memory_failure_quote_test_generation_regression" in entry_ids
    assert "memory_profile_test_generation_repo_entrypoint_reuse" in entry_ids
    layers = {entry.layer for entry in catalog.entries}
    assert "repo_conventions" in layers


def test_memory_catalog_rejects_unknown_stage_and_risk(tmp_path: Path):
    memory_dir = tmp_path / "memory" / "repo_conventions"
    memory_dir.mkdir(parents=True)
    payload = {
        "entries": [
            {
                "id": "bad",
                "layer": "repo_conventions",
                "title": "Bad",
                "trigger": {"any_keywords": ["bad"]},
                "activation_stage": "always",
            }
        ]
    }
    (memory_dir / "bad.json").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(MemoryCatalogError):
        MemoryCatalog(tmp_path)

    payload["entries"][0]["activation_stage"] = "planner"
    payload["entries"][0]["risk_level"] = "danger"
    (memory_dir / "bad.json").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(MemoryCatalogError):
        MemoryCatalog(tmp_path)


def test_memory_router_matches_quote_and_testing_layers():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Create notebook silver quote contract tests",
            "Task type: test_generation",
            "Description: Create API and service tests for an nb-01 silver quote.",
            "Validation scope: mixed",
            "Relevant files:",
            "- tests/conftest.py",
            "- tests/api/test_checkout_notebook_tiers_api.py",
            "- tests/services/test_checkout_notebook_tier_service.py",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        ["tests/conftest.py", "app/main.py", "app/serializers/quote_serializer.py"],
    )
    decision = store.route(task, signals)

    assert decision.task_family == "test_generation.repo_entrypoint_reuse"
    assert "memory_test_generation_entrypoints" in decision.candidate_entries
    assert "memory_test_generation_entrypoints" not in decision.allowed_entries
    assert "memory_quote_contract_repair" in decision.matched_pattern_ids
    assert "memory_quote_contract_repair" not in decision.allowed_entries
    assert "repo_conventions" not in decision.enabled_layers
    assert "repo_patterns" not in decision.enabled_layers


def test_memory_store_oracle_mode_uses_task_entry_ids():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend quote response projection.",
            "Relevant files:",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        ["app/serializers/quote_serializer.py", "app/schemas/checkout.py"],
    )

    decision = store.route_for_mode(
        task,
        signals,
        mode="oracle",
        oracle_entry_ids=["memory_quote_contract_repair"],
    )

    assert decision.matched_entries == ["memory_quote_contract_repair"]
    assert "memory_quote_contract_repair" in decision.matched_pattern_ids
    assert "app/serializers/quote_serializer.py" in decision.suggested_files
    assert decision.evidence_by_entry["memory_quote_contract_repair"] == ["oracle"]


def test_memory_store_oracle_compact_limits_planner_and_context():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Add warehouse_region to order detail response",
            "Task type: feature_add",
            "Description: Expose warehouse_region on order detail.",
            "Relevant files:",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/order_service.py",
            "app/serializers/order_serializer.py",
            "app/schemas/order.py",
            "tests/api/test_orders_api.py",
        ],
    )

    decision = store.route_for_mode(
        task,
        signals,
        mode="oracle_compact",
        oracle_entry_ids=[
            "memory_profile_feature_add_order_projection",
            "memory_convention_order_projection_locations",
            "memory_response_projection_order_detail",
        ],
    )
    planner_payload = store.build_planner_payload(decision)

    assert decision.candidate_entries == [
        "memory_profile_feature_add_order_projection",
        "memory_convention_order_projection_locations",
        "memory_response_projection_order_detail",
    ]
    assert decision.allowed_entries == [
        "memory_profile_feature_add_order_projection",
        "memory_convention_order_projection_locations",
    ]
    assert decision.suppressed_entries == ["memory_response_projection_order_detail"]
    assert decision.task_family == "feature_add.order_detail_projection"
    assert decision.planner_entry_ids == [
        "memory_profile_feature_add_order_projection",
        "memory_convention_order_projection_locations",
    ]
    assert decision.context_entry_ids == ["memory_convention_order_projection_locations"]
    assert decision.suggested_search_queries == ["get_order_detail", "serialize_order"]
    assert decision.suggested_files == [
        "app/services/order_service.py",
        "app/serializers/order_serializer.py",
    ]
    assert planner_payload["planner_hints"] == []
    assert planner_payload["suggested_search_queries"] == ["get_order_detail", "serialize_order"]


def test_memory_store_oracle_compact_keeps_retry_only_guidance_out_of_planner_and_limits_retry_hints():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend POST /checkout/quote so the response includes discount_amount.",
            "Relevant files:",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
            "tests/api/test_checkout_api.py",
        ],
    )

    decision = store.route_for_mode(
        task,
        signals,
        mode="oracle_compact",
        oracle_entry_ids=["memory_quote_contract_repair"],
    )
    planner_payload = store.build_planner_payload(decision)

    assert decision.allowed_entries == ["memory_quote_contract_repair"]
    assert decision.planner_entry_ids == []
    assert decision.context_entry_ids == []
    assert decision.retry_entry_ids == ["memory_quote_contract_repair"]
    assert planner_payload["task_family"] == ""
    assert planner_payload["planner_hints"] == []
    assert planner_payload["suggested_search_queries"] == []
    assert decision.retry_hints_by_entry["memory_quote_contract_repair"] == [
        "Apply quote_contract_repair only when failure evidence points to serializer/schema/service quote drift.",
        "For missing quote response fields, update checkout_service output, serialize_quote, and CheckoutQuoteResponse schema; do not touch pricing constants or domain helpers unless validation explicitly names those layers.",
    ]

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="assert 1 == 2",
        modified_files=["app/services/checkout_service.py"],
        related_files=["tests/api/test_checkout_api.py"],
    )

    assert retry_hints == []
    assert used_layers == []
    assert used_entries == []
    assert any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="KeyError: 'shipping_fee' in quote_serializer",
        modified_files=[
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
        ],
        related_files=["tests/api/test_checkout_api.py"],
    )

    assert len(retry_hints) == 2
    assert used_layers == ["repo_patterns"]
    assert used_entries == ["memory_quote_contract_repair"]
    assert not any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)


def test_memory_store_router_mode_compacts_quote_feature_memory():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend POST /checkout/quote so the response includes discount_amount.",
            "Cross subsystems: checkout, pricing, serialization",
            "Relevant files:",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
            "- tests/api/test_checkout_api.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
            "tests/api/test_checkout_api.py",
        ],
    )

    decision = store.route_for_mode(task, signals, mode="router")
    planner_payload = store.build_planner_payload(decision)

    assert "memory_profile_feature_add_quote_projection" in decision.candidate_entries
    assert "memory_quote_contract_repair" in decision.candidate_entries
    assert decision.allowed_entries == [
        "memory_profile_feature_add_quote_projection",
        "memory_quote_contract_repair",
    ]
    assert decision.planner_entry_ids == ["memory_profile_feature_add_quote_projection"]
    assert decision.context_entry_ids == []
    assert decision.retry_entry_ids == ["memory_quote_contract_repair"]
    assert decision.task_family == "feature_add.quote_projection"
    assert planner_payload["task_family"] == "feature_add.quote_projection"
    assert planner_payload["planner_hints"] == []
    assert planner_payload["suggested_search_queries"] == []


def test_memory_store_router_mode_compacts_order_projection_memory():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Add warehouse_region to order detail response",
            "Task type: feature_add",
            "Description: Expose warehouse_region on order detail.",
            "Cross subsystems: orders, audit, serialization",
            "Relevant files:",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
            "- tests/api/test_orders_api.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/order_service.py",
            "app/serializers/order_serializer.py",
            "app/schemas/order.py",
            "tests/api/test_orders_api.py",
        ],
    )

    decision = store.route_for_mode(task, signals, mode="router")
    planner_payload = store.build_planner_payload(decision)

    assert decision.allowed_entries == [
        "memory_profile_feature_add_order_projection",
        "memory_convention_order_projection_locations",
    ]
    assert decision.planner_entry_ids == [
        "memory_profile_feature_add_order_projection",
        "memory_convention_order_projection_locations",
    ]
    assert decision.context_entry_ids == ["memory_convention_order_projection_locations"]
    assert decision.retry_entry_ids == []
    assert decision.suggested_search_queries == ["get_order_detail", "serialize_order"]
    assert decision.suggested_files == [
        "app/services/order_service.py",
        "app/serializers/order_serializer.py",
    ]
    assert planner_payload["task_family"] == "feature_add.order_detail_projection"
    assert planner_payload["suggested_search_queries"] == ["get_order_detail", "serialize_order"]


def test_memory_store_conventions_mode_drops_repair_patterns():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Add cancel-order flow tests",
            "Task type: test_generation",
            "Description: Add tests around cancel order behavior without inventing failure hooks.",
            "Relevant files:",
            "- tests/integration/test_cancel_order_flow.py",
            "- app/services/order_service.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        ["tests/conftest.py", "app/main.py", "app/services/order_service.py"],
    )

    decision = store.route_for_mode(task, signals, mode="conventions")

    assert "memory_convention_failure_seams" in decision.matched_entries
    assert all(
        entry_id.startswith("memory_convention_") or entry_id.startswith("memory_test_")
        for entry_id in decision.matched_entries
    )
    assert "memory_transactional_state_repair" not in decision.matched_entries


def test_memory_store_random_mode_is_deterministic():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "Title: Random memory\nTask type: feature_add\nDescription: quote feature"
    signals = store.build_task_signals(task, ["app/serializers/quote_serializer.py"])

    first = store.route_for_mode(task, signals, mode="random", random_seed=7, random_count=2)
    second = store.route_for_mode(task, signals, mode="random", random_seed=7, random_count=2)

    assert first.matched_entries == second.matched_entries
    assert len(first.matched_entries) == 2


def test_planner_merges_memory_queries_and_candidate_paths():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    planner = Planner(FakeLLMClient(), store)
    repo_files = [
        "app/data/seed.py",
        "app/serializers/quote_serializer.py",
        "tests/conftest.py",
    ]
    task = "\n".join(
        [
            "Title: Create customer_tier quote tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/conftest.py",
        ]
    )
    decision = store.route(task, store.build_task_signals(task, repo_files))

    plan = planner.build_plan(task, "/tmp/repo", repo_files, decision)

    assert plan.search_queries == []
    assert plan.candidate_paths == []


def test_context_builder_prioritizes_relevant_then_memory_files():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    config = AppConfig(
        root_dir=root,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=10,
        command_timeout=5,
    )
    builder = ContextBuilder(config, store)
    repo = root / "tmp_memory_repo"
    repo.mkdir(exist_ok=True)
    try:
        for rel in [
            "tests/conftest.py",
            "app/data/seed.py",
            "app/serializers/quote_serializer.py",
            "app/misc.py",
        ]:
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x = 1\n", encoding="utf-8")
        task = "\n".join(
            [
                "Title: Create quote tests",
                "Task type: test_generation",
                "Relevant files:",
                "- tests/conftest.py",
            ]
        )
        plan = type(
            "Plan",
            (),
            {
                "task_type": "test_generation",
                "search_queries": [],
                "candidate_paths": ["app/misc.py"],
            },
        )()
        decision = store.route(
            task,
            store.build_task_signals(
                task,
                ["tests/conftest.py", "app/data/seed.py", "app/serializers/quote_serializer.py", "app/misc.py"],
            ),
        )
        _, _, selected = builder.collect(
            repo,
            plan,  # type: ignore[arg-type]
            task,
            ["tests/conftest.py", "app/data/seed.py", "app/serializers/quote_serializer.py", "app/misc.py"],
            decision,
        )
        assert selected.index("tests/conftest.py") == 0
        assert selected.index("app/serializers/quote_serializer.py") < selected.index("app/misc.py")
    finally:
        for path in sorted(repo.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        repo.rmdir()


def test_retry_guidance_suppresses_quote_repair_without_non_test_patch():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Create notebook silver quote contract tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/api/test_checkout_notebook_tiers_api.py",
            "- tests/services/test_checkout_notebook_tier_service.py",
        ]
    )
    decision = store.route(task, store.build_task_signals(task, ["tests/conftest.py", "app/main.py"]))

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="test_generation",
        command_output="KeyError: 'shipping_fee'\n",
        modified_files=["tests/api/test_checkout_notebook_tiers_api.py"],
        related_files=["tests/api/test_checkout_notebook_tiers_api.py"],
    )

    assert retry_hints == []
    assert used_entries == []
    assert "failure_lessons" not in used_layers
    assert any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)
    assert any(item.entry_id == "memory_failure_quote_test_generation_regression" for item in suppressions)


def test_retry_guidance_suppresses_quote_test_generation_lessons_even_with_failure_evidence():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Create notebook silver quote contract tests",
            "Task type: test_generation",
            "Relevant files:",
            "- tests/api/test_checkout_notebook_tiers_api.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    decision = store.route(task, store.build_task_signals(task, ["tests/conftest.py", "app/main.py"]))

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="test_generation",
        command_output="KeyError: 'shipping_fee' in quote_serializer\n",
        modified_files=["tests/api/test_checkout_notebook_tiers_api.py", "app/serializers/quote_serializer.py"],
        related_files=["tests/api/test_checkout_notebook_tiers_api.py"],
    )

    assert retry_hints == []
    assert used_entries == []
    assert "failure_lessons" not in used_layers
    assert "repo_patterns" not in used_layers
    assert any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)
    assert any(item.entry_id == "memory_failure_quote_test_generation_regression" for item in suppressions)


def test_retry_guidance_suppresses_transactional_memory_for_cancel_order_test_generation():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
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
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            ["tests/conftest.py", "app/main.py", "app/services/order_service.py"],
        ),
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="test_generation",
        command_output="cancel_order inventory rollback failure",
        modified_files=["app/services/order_service.py"],
        related_files=["tests/integration/test_order_flow.py"],
    )

    assert retry_hints == []
    assert used_entries == []
    assert "repo_patterns" not in used_layers
    assert any(item.entry_id == "memory_transactional_state_repair" for item in suppressions)


def test_router_ignores_false_transactional_metadata_for_quote_bug_fix():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Fix quote tier policy without rewriting the response contract",
            "Task type: bug_fix",
            "Description: Fix a tier-selection bug in quote pricing while preserving the existing response projection path.",
            "Validation scope: mixed",
            "Cross subsystems: checkout, pricing",
            "Risk points:",
            "- contract overreach",
            "- wrong root cause",
            "Transactional: False",
            "Requires state rollback: False",
            "Relevant files:",
            "- app/services/pricing_service.py",
            "- app/services/checkout_service.py",
            "- tests/api/test_checkout_api.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/pricing_service.py",
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "tests/api/test_checkout_api.py",
        ],
    )
    decision = store.route(task, signals)

    assert "memory_transactional_state_repair" not in decision.matched_pattern_ids
    assert "memory_eval_projection_transfer" not in decision.matched_failure_lesson_ids
    assert "memory_quote_contract_repair" not in decision.allowed_entries


def test_router_allows_low_risk_failure_seam_convention_for_cancel_order_tests():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Add cancel-order flow tests",
            "Task type: test_generation",
            "Description: Add tests around cancel order behavior without inventing failure hooks.",
            "Relevant files:",
            "- tests/integration/test_cancel_order_flow.py",
            "- app/services/order_service.py",
            "- app/repositories/order_repository.py",
        ]
    )
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "tests/conftest.py",
                "app/main.py",
                "app/services/order_service.py",
                "app/repositories/order_repository.py",
            ],
        ),
    )

    assert "memory_convention_failure_seams" in decision.candidate_entries
    assert "memory_convention_failure_seams" in decision.allowed_entries
    assert "Use existing failure seams only." not in " ".join(decision.planner_hints)
    assert decision.suggested_files == []


def test_router_keeps_retry_only_transactional_pattern_out_of_cancel_order_context():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Create cancel-order flow tests",
            "Task type: test_generation",
            "Description: Add tests around cancel order behavior, inventory release, and audit event recording without bypassing the order service.",
            "Relevant files:",
            "- tests/integration/test_cancel_order_flow.py",
            "- tests/services/test_order_service.py",
            "- app/services/order_service.py",
        ]
    )
    decision = store.route_for_mode(
        task,
        store.build_task_signals(
            task,
            [
                "tests/conftest.py",
                "app/main.py",
                "app/services/order_service.py",
                "app/services/checkout_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
                "tests/integration/test_order_flow.py",
                "tests/services/test_checkout_service.py",
                "tests/integration/test_cancel_order_flow.py",
                "tests/services/test_order_service.py",
            ],
        ),
        mode="router",
    )

    assert "memory_transactional_state_repair" in decision.allowed_entries
    assert "memory_transactional_state_repair" not in decision.context_entry_ids
    assert "memory_transactional_state_repair" in decision.retry_entry_ids
    assert "app/services/checkout_service.py" not in decision.suggested_files
    assert "tests/integration/test_order_flow.py" not in decision.suggested_files
    assert "tests/services/test_checkout_service.py" not in decision.suggested_files


def test_retry_guidance_suppresses_quote_repair_for_feature_add_discount_when_patch_touched_domain():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend POST /checkout/quote so the response includes discount_amount.",
            "Relevant files:",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "app/domain/checkout_quote.py",
                "app/services/checkout_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
            ],
        ),
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="KeyError: 'shipping_fee'",
        modified_files=[
            "app/domain/checkout_quote.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
        ],
        related_files=["tests/api/test_checkout_api.py"],
    )

    assert retry_hints == []
    assert used_layers == []
    assert used_entries == []
    assert any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)


def test_retry_guidance_allows_quote_repair_for_feature_add_projection_only_patch():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend POST /checkout/quote so the response includes discount_amount.",
            "Relevant files:",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "app/services/checkout_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
            ],
        ),
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="KeyError: 'shipping_fee'",
        modified_files=[
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
        ],
        related_files=["tests/api/test_checkout_api.py"],
    )

    assert retry_hints
    assert "repo_patterns" in used_layers
    assert used_entries == ["memory_quote_contract_repair"]
    assert not any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)


def test_retry_guidance_suppresses_order_projection_while_fulfillment_policy_root_cause_active():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Fix fulfillment region fallback without breaking order detail projection",
            "Task type: bug_fix",
            "Description: Fix unsupported warehouse-region ETA fallback.",
            "Relevant files:",
            "- app/policies/fulfillment_policy.py",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
        ]
    )
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "app/policies/fulfillment_policy.py",
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
            ],
        ),
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="bug_fix",
        command_output='assert payload["fulfillment_eta_days"] == 4\nE       assert 5 == 4',
        modified_files=["app/policies/fulfillment_policy.py", "app/serializers/order_serializer.py"],
        related_files=["tests/api/test_orders_api.py"],
    )

    assert retry_hints == []
    assert used_layers == []
    assert used_entries == []
    assert any(item.entry_id == "memory_response_projection_order_detail" for item in suppressions)


def test_router_suppresses_order_projection_convention_for_fulfillment_policy_bug_fix():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Fix fulfillment region fallback without breaking order detail projection",
            "Task type: bug_fix",
            "Description: Fix unsupported warehouse-region ETA fallback.",
            "Cross subsystems: orders, policy, serialization",
            "Relevant files:",
            "- app/policies/fulfillment_policy.py",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
        ]
    )

    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "app/policies/fulfillment_policy.py",
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
            ],
        ),
    )

    assert "memory_convention_order_projection_locations" in decision.candidate_entries
    assert "memory_convention_order_projection_locations" not in decision.allowed_entries


def test_retry_guidance_suppresses_order_projection_for_fulfillment_even_with_schema_drift():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Fix fulfillment region fallback without breaking order detail projection",
            "Task type: bug_fix",
            "Description: Fix unsupported warehouse-region ETA fallback.",
            "Relevant files:",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
        ]
    )
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
            ],
        ),
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="bug_fix",
        command_output="serializer_schema_mismatch: serialize_order returns fields missing from OrderResponse: warehouse_region",
        modified_files=["app/serializers/order_serializer.py", "app/schemas/order.py"],
        related_files=["tests/api/test_orders_api.py"],
    )

    assert retry_hints == []
    assert used_layers == []
    assert used_entries == []
    assert any(item.entry_id == "memory_response_projection_order_detail" for item in suppressions)


def test_retry_guidance_allows_order_projection_for_non_fulfillment_schema_drift():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Add warehouse_region to order detail response",
            "Task type: feature_add",
            "Description: Expose warehouse_region on order detail.",
            "Relevant files:",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
        ]
    )
    decision = store.route(
        task,
        store.build_task_signals(
            task,
            [
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
            ],
        ),
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="serializer_schema_mismatch: serialize_order returns fields missing from OrderResponse: warehouse_region",
        modified_files=["app/serializers/order_serializer.py", "app/schemas/order.py"],
        related_files=["tests/api/test_orders_api.py"],
    )

    assert retry_hints
    assert "repo_patterns" in used_layers or "failure_lessons" in used_layers
    assert "memory_response_projection_order_detail" in used_entries
    assert not any(item.entry_id == "memory_response_projection_order_detail" for item in suppressions)


def test_retry_guidance_suppresses_quote_memory_when_active_cluster_is_order_detail():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Add warehouse_region to order detail response",
            "Task type: feature_add",
            "Description: Expose warehouse_region on order detail.",
            "Relevant files:",
            "- app/services/order_service.py",
            "- app/serializers/order_serializer.py",
            "- app/schemas/order.py",
            "- app/services/checkout_service.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/order_service.py",
            "app/serializers/order_serializer.py",
            "app/schemas/order.py",
            "app/services/checkout_service.py",
        ],
    )
    decision = store.route_for_mode(
        task,
        signals,
        mode="oracle",
        oracle_entry_ids=["memory_quote_contract_repair"],
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="KeyError: 'shipping_fee'\nKeyError: 'warehouse_region'",
        modified_files=["app/services/order_service.py", "app/serializers/order_serializer.py"],
        related_files=["app/services/checkout_service.py", "tests/api/test_orders_api.py"],
        active_clusters=["order_detail_projection"],
    )

    assert retry_hints == []
    assert used_layers == []
    assert used_entries == []
    assert any(
        item.entry_id == "memory_quote_contract_repair"
        and "repair-contract alignment gate" in item.reason
        for item in suppressions
    )


def test_retry_guidance_allows_quote_memory_when_active_cluster_is_quote_projection():
    root = Path(__file__).resolve().parents[1]
    store = MemoryStore(root)
    task = "\n".join(
        [
            "Title: Expose discount_amount in quote breakdown",
            "Task type: feature_add",
            "Description: Extend POST /checkout/quote so the response includes discount_amount.",
            "Relevant files:",
            "- app/services/checkout_service.py",
            "- app/serializers/quote_serializer.py",
            "- app/schemas/checkout.py",
        ]
    )
    signals = store.build_task_signals(
        task,
        [
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
        ],
    )
    decision = store.route_for_mode(
        task,
        signals,
        mode="oracle",
        oracle_entry_ids=["memory_quote_contract_repair"],
    )

    retry_hints, used_layers, suppressions, used_entries = store.build_retry_guidance(
        decision,
        task=task,
        task_type="feature_add",
        command_output="KeyError: 'shipping_fee'",
        modified_files=["app/services/checkout_service.py", "app/serializers/quote_serializer.py"],
        related_files=["tests/api/test_checkout_api.py"],
        active_clusters=["quote_projection"],
    )

    assert retry_hints
    assert used_entries == ["memory_quote_contract_repair"]
    assert not any(item.entry_id == "memory_quote_contract_repair" for item in suppressions)
