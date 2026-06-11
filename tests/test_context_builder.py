from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.context_builder import ContextBuilder
from app.repair_contract import REPAIR_CONTRACT_PATH
from app.state import Plan
from run_eval import build_task_prompt


def test_context_builder_infers_related_files_for_health(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "routers").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "app" / "main.py").write_text("app = None\n", encoding="utf-8")
    (repo / "tests" / "test_health.py").write_text("def test_x():\n    pass\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="feature_add", goal="add health", search_queries=[], candidate_paths=[])
    repo_files = ["app/main.py", "tests/test_health.py"]

    _, contexts, selected = builder.collect(repo, plan, "Add GET /health endpoint", repo_files)

    assert "app/main.py" in selected
    assert "tests/test_health.py" in selected
    assert "app/main.py" in contexts
    assert "tests/test_health.py" in contexts


def test_context_builder_includes_relevant_files_from_task_prompt(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "main.py").write_text("app = None\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="feature_add", goal="add health", search_queries=[], candidate_paths=[])

    _, contexts, selected = builder.collect(
        repo,
        plan,
        "Title: Add health endpoint\nRelevant files:\n- app/main.py",
        ["app/main.py"],
    )

    assert "app/main.py" in selected
    assert "app/main.py" in contexts


def test_context_builder_keeps_validation_command_test_files_under_context_limit(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "app" / "hit_one.py").write_text("needle = 1\n", encoding="utf-8")
    (repo / "app" / "hit_two.py").write_text("needle = 2\n", encoding="utf-8")
    (repo / "tests" / "services" / "test_checkout_service.py").write_text(
        "def test_checkout():\n    assert True\n",
        encoding="utf-8",
    )

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=2,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="cancel-order tests", search_queries=["needle"], candidate_paths=[])

    _, contexts, selected = builder.collect(
        repo,
        plan,
        "\n".join(
            [
                "Title: Add cancel-order flow tests",
                "Relevant files:",
                "- app/hit_one.py",
                "Validation command test files:",
                "- tests/services/test_checkout_service.py",
            ]
        ),
        [
            "app/hit_one.py",
            "app/hit_two.py",
            "tests/services/test_checkout_service.py",
        ],
    )

    assert "tests/services/test_checkout_service.py" in selected
    assert "tests/services/test_checkout_service.py" in contexts


def test_context_builder_does_not_infer_quote_files_from_checkout_validation_test_path(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "serializers").mkdir(parents=True)
    (repo / "app" / "schemas").mkdir(parents=True)
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "tests" / "integration").mkdir(parents=True)
    for rel_path in [
        "app/services/order_service.py",
        "app/services/checkout_service.py",
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
        "tests/integration/test_order_flow.py",
        "tests/services/test_order_service.py",
        "tests/services/test_checkout_service.py",
    ]:
        file_path = repo / rel_path
        file_path.write_text("x = 1\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="cancel-order tests", search_queries=[], candidate_paths=[])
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

    _, contexts, selected = builder.collect(
        repo,
        plan,
        task,
        [
            "app/services/order_service.py",
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
            "tests/integration/test_order_flow.py",
            "tests/services/test_order_service.py",
            "tests/services/test_checkout_service.py",
        ],
    )

    assert "tests/services/test_checkout_service.py" in selected
    assert "app/services/checkout_service.py" in selected
    assert "app/serializers/quote_serializer.py" not in selected
    assert "app/schemas/checkout.py" not in selected
    assert "app/serializers/quote_serializer.py" not in contexts


def test_context_builder_does_not_infer_order_detail_projection_files_for_cancel_order(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "api" / "routers").mkdir(parents=True)
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "repositories").mkdir(parents=True)
    (repo / "app" / "serializers").mkdir(parents=True)
    (repo / "app" / "schemas").mkdir(parents=True)
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "tests" / "integration").mkdir(parents=True)
    for rel_path in [
        "app/api/routers/orders.py",
        "app/services/order_service.py",
        "app/services/checkout_service.py",
        "app/services/audit_service.py",
        "app/repositories/inventory_repository.py",
        "app/repositories/order_repository.py",
        "app/repositories/audit_repository.py",
        "app/serializers/order_serializer.py",
        "app/schemas/order.py",
        "tests/services/test_checkout_service.py",
        "tests/services/test_order_service.py",
        "tests/integration/test_order_flow.py",
        "tests/api/test_orders_api.py",
    ]:
        file_path = repo / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x = 1\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="cancel-order tests", search_queries=[], candidate_paths=[])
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
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
            ],
        }
    )

    _, contexts, selected = builder.collect(
        repo,
        plan,
        task,
        [
            "app/api/routers/orders.py",
            "app/services/order_service.py",
            "app/services/checkout_service.py",
            "app/services/audit_service.py",
            "app/repositories/inventory_repository.py",
            "app/repositories/order_repository.py",
            "app/repositories/audit_repository.py",
            "app/serializers/order_serializer.py",
            "app/schemas/order.py",
            "tests/services/test_checkout_service.py",
            "tests/services/test_order_service.py",
            "tests/integration/test_order_flow.py",
            "tests/api/test_orders_api.py",
        ],
    )

    assert "app/services/audit_service.py" in selected
    assert "app/repositories/audit_repository.py" in selected
    assert "tests/services/test_checkout_service.py" in selected
    assert "app/services/checkout_service.py" in selected
    assert "app/api/routers/orders.py" not in selected
    assert "app/serializers/order_serializer.py" not in selected
    assert "app/schemas/order.py" not in selected
    assert "tests/api/test_orders_api.py" not in contexts


def test_context_builder_infers_formatters_for_create_item_tasks(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "utils").mkdir(parents=True)
    (repo / "app" / "schemas").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "app" / "services" / "item_service.py").write_text("service = None\n", encoding="utf-8")
    (repo / "app" / "utils" / "formatters.py").write_text("def format_price(v): return str(v)\n", encoding="utf-8")
    (repo / "app" / "schemas" / "item.py").write_text("class Item: pass\n", encoding="utf-8")
    (repo / "tests" / "test_item_service.py").write_text("def test_x():\n    pass\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=10,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="create item tests", search_queries=[], candidate_paths=[])
    repo_files = [
        "app/services/item_service.py",
        "app/utils/formatters.py",
        "app/schemas/item.py",
        "tests/test_item_service.py",
    ]

    _, contexts, selected = builder.collect(repo, plan, "Add create_item service tests", repo_files)

    assert "app/utils/formatters.py" in selected
    assert "app/utils/formatters.py" in contexts


def test_context_builder_infers_v2_repository_and_seed_files(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "api" / "routers").mkdir(parents=True)
    (repo / "app" / "repositories").mkdir(parents=True)
    (repo / "app" / "data").mkdir(parents=True)
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "repositories").mkdir(parents=True)
    (repo / "app" / "api" / "routers" / "items.py").write_text("router = None\n", encoding="utf-8")
    (repo / "app" / "repositories" / "item_repository.py").write_text("repo = None\n", encoding="utf-8")
    (repo / "app" / "data" / "seed.py").write_text("ITEMS = []\n", encoding="utf-8")
    (repo / "tests" / "api" / "test_items_api.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    (repo / "tests" / "repositories" / "test_item_repository.py").write_text("def test_x():\n    pass\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=10,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="feature_add", goal="sort items", search_queries=[], candidate_paths=[])
    repo_files = [
        "app/api/routers/items.py",
        "app/repositories/item_repository.py",
        "app/data/seed.py",
        "tests/api/test_items_api.py",
        "tests/repositories/test_item_repository.py",
    ]

    _, contexts, selected = builder.collect(repo, plan, "Add sort_by support for items repository", repo_files)

    assert "app/repositories/item_repository.py" in selected
    assert "app/data/seed.py" in selected
    assert "tests/repositories/test_item_repository.py" in contexts


def test_context_builder_includes_formatter_for_v2_category_tasks(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "api" / "routers").mkdir(parents=True)
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "repositories").mkdir(parents=True)
    (repo / "app" / "utils").mkdir(parents=True)
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "repositories").mkdir(parents=True)
    (repo / "app" / "api" / "routers" / "items.py").write_text("router = None\n", encoding="utf-8")
    (repo / "app" / "services" / "item_service.py").write_text("service = None\n", encoding="utf-8")
    (repo / "app" / "repositories" / "item_repository.py").write_text("repo = None\n", encoding="utf-8")
    (repo / "app" / "utils" / "formatters.py").write_text("def format_price(v): return str(v)\n", encoding="utf-8")
    (repo / "tests" / "api" / "test_items_api.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    (repo / "tests" / "repositories" / "test_item_repository.py").write_text("def test_x():\n    pass\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=10,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="feature_add", goal="category filter", search_queries=[], candidate_paths=[])
    repo_files = [
        "app/api/routers/items.py",
        "app/services/item_service.py",
        "app/repositories/item_repository.py",
        "app/utils/formatters.py",
        "tests/api/test_items_api.py",
        "tests/repositories/test_item_repository.py",
    ]

    _, contexts, selected = builder.collect(repo, plan, "Add category filter support for items", repo_files)

    assert "app/utils/formatters.py" in selected
    assert "app/utils/formatters.py" in contexts


def test_context_builder_infers_v3_transactional_and_quote_files(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "api" / "routers").mkdir(parents=True)
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "repositories").mkdir(parents=True)
    (repo / "app" / "serializers").mkdir(parents=True)
    (repo / "app" / "domain").mkdir(parents=True)
    (repo / "app" / "data").mkdir(parents=True)
    (repo / "app" / "policies").mkdir(parents=True)
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "tests" / "integration").mkdir(parents=True)
    for rel_path in [
        "app/main.py",
        "app/api/routers/checkout.py",
        "app/services/checkout_service.py",
        "app/services/pricing_service.py",
        "app/services/order_service.py",
            "app/services/audit_service.py",
            "app/repositories/catalog_repository.py",
            "app/repositories/inventory_repository.py",
            "app/repositories/order_repository.py",
            "app/data/seed.py",
            "app/domain/checkout_quote.py",
            "app/serializers/quote_serializer.py",
            "app/serializers/order_serializer.py",
        "tests/conftest.py",
        "app/policies/fulfillment_policy.py",
        "tests/api/test_checkout_tiers_api.py",
        "tests/services/test_checkout_tier_service.py",
        "tests/services/test_order_service.py",
        "tests/integration/test_cancel_order_flow.py",
    ]:
        file_path = repo / rel_path
        file_path.write_text("x = 1\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="cancel order tests", search_queries=[], candidate_paths=[])
    repo_files = [
        "app/api/routers/checkout.py",
        "app/main.py",
        "app/services/checkout_service.py",
        "app/services/pricing_service.py",
        "app/services/order_service.py",
        "app/services/audit_service.py",
        "app/repositories/catalog_repository.py",
        "app/repositories/inventory_repository.py",
        "app/repositories/order_repository.py",
        "app/data/seed.py",
        "app/domain/checkout_quote.py",
        "app/serializers/quote_serializer.py",
        "app/serializers/order_serializer.py",
        "tests/conftest.py",
        "app/policies/fulfillment_policy.py",
        "tests/api/test_checkout_tiers_api.py",
        "tests/services/test_checkout_tier_service.py",
        "tests/services/test_order_service.py",
        "tests/integration/test_cancel_order_flow.py",
    ]

    _, contexts, selected = builder.collect(
        repo,
        plan,
        "Create cancel order tests with audit coverage and rollback checks for checkout quote regressions",
        repo_files,
    )

    assert "app/services/audit_service.py" in selected
    assert "app/domain/checkout_quote.py" in selected
    assert "app/data/seed.py" in selected
    assert "tests/conftest.py" in selected
    assert "app/repositories/inventory_repository.py" in selected
    assert "app/repositories/order_repository.py" in selected
    assert "app/serializers/quote_serializer.py" in selected
    assert REPAIR_CONTRACT_PATH in contexts
    assert "tests/integration/test_cancel_order_flow.py" in contexts


def test_context_builder_includes_existing_test_entrypoints_for_quote_generation(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "api" / "routers").mkdir(parents=True)
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "repositories").mkdir(parents=True)
    (repo / "app" / "serializers").mkdir(parents=True)
    (repo / "app" / "schemas").mkdir(parents=True)
    (repo / "app" / "domain").mkdir(parents=True)
    (repo / "app" / "data").mkdir(parents=True)
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "services").mkdir(parents=True)
    for rel_path in [
        "app/main.py",
        "app/api/routers/checkout.py",
        "app/services/checkout_service.py",
        "app/services/pricing_service.py",
        "app/repositories/catalog_repository.py",
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
        "app/domain/checkout_quote.py",
        "app/data/seed.py",
        "tests/conftest.py",
        "tests/api/test_checkout_api.py",
        "tests/services/test_checkout_service.py",
    ]:
        file_path = repo / rel_path
        file_path.write_text("x = 1\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="quote tests", search_queries=[], candidate_paths=[])
    repo_files = [
        "app/main.py",
        "app/api/routers/checkout.py",
        "app/services/checkout_service.py",
        "app/services/pricing_service.py",
        "app/repositories/catalog_repository.py",
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
        "app/domain/checkout_quote.py",
        "app/data/seed.py",
        "tests/conftest.py",
        "tests/api/test_checkout_api.py",
        "tests/services/test_checkout_service.py",
    ]

    _, contexts, selected = builder.collect(
        repo,
        plan,
        "Create tiered quote contract tests for checkout API and service behavior",
        repo_files,
    )

    assert "tests/conftest.py" in selected
    assert "app/main.py" in selected
    assert "app/data/seed.py" in selected
    assert "tests/api/test_checkout_api.py" in contexts
    assert "tests/services/test_checkout_service.py" in contexts


def test_context_builder_avoids_quote_files_for_order_audit_negative_transfer_task():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    repo_files = [
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*")
        if path.is_file()
    ]
    config = AppConfig(
        root_dir=root,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    builder = ContextBuilder(config)
    plan = Plan(task_type="test_generation", goal="order audit projection", search_queries=[], candidate_paths=[])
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

    _, contexts, selected = builder.collect(repo, plan, task, repo_files)

    assert "app/services/order_service.py" in selected
    assert "app/services/checkout_service.py" not in selected
    assert "app/serializers/quote_serializer.py" not in selected
    assert REPAIR_CONTRACT_PATH in contexts
