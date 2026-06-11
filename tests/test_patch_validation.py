from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.patch_validation import PatchValidationPipeline
from app.state import PatchFile, PatchPlan


def build_config(root: Path) -> AppConfig:
    return AppConfig(
        root_dir=root,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )


def write_submit_order_rollback_repo(tmp_path: Path) -> None:
    (tmp_path / "tests" / "integration").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "services").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "services").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "serializers").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "schemas").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "domain").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "integration" / "test_submit_order_rollback_contract.py").write_text(
        "def test_placeholder_integration():\n    assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "services" / "test_submit_order_rollback_service.py").write_text(
        "def test_placeholder_service():\n    assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "serializers" / "quote_serializer.py").write_text(
        "def serialize_quote(quote):\n    return {'sku': quote['sku'], 'shipping_fee': quote['shipping_fee']}\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        "class CheckoutQuoteResponse:\n    sku: str\n    shipping_fee: str\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "domain" / "checkout_quote.py").write_text(
        "def build_quote_summary(**kwargs):\n    return kwargs\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "services" / "checkout_service.py").write_text(
        (
            "from app.domain.checkout_quote import build_quote_summary\n"
            "from app.serializers.quote_serializer import serialize_quote\n\n"
            "def build_quote(payload):\n"
            "    quote = build_quote_summary(sku=payload['sku'], shipping_fee='8.00')\n"
            "    return serialize_quote(quote)\n\n"
            "def submit_order(payload):\n"
            "    return {'status': 'submitted', 'sku': payload['sku']}\n"
        ),
        encoding="utf-8",
    )


def test_patch_validation_rejects_serializer_schema_mismatch(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        "class CheckoutQuoteResponse:\n    sku: str\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "serializers" / "quote_serializer.py").write_text(
        "def serialize_quote(quote):\n    return {\"sku\": quote.sku}\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="Expose shipping",
                new_content=(
                    "def serialize_quote(quote):\n"
                    "    return {\"sku\": quote.sku, \"shipping_fee\": quote.shipping_fee}\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Expose quote shipping_fee",
        task_type="feature_add",
    )

    assert not result.accepted
    assert any(finding.rule_id == "serializer_schema_mismatch" for finding in result.findings)


def test_patch_validation_rejects_inconsistent_quote_test_arithmetic(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/api/test_checkout_api.py",
                reason="Add notebook quote test.",
                new_content=(
                    "def test_quote_checkout_for_notebook_silver_tier(client):\n"
                    "    response = client.post('/checkout/quote', json={'sku': 'nb-01', 'quantity': 1, 'customer_tier': 'silver'})\n"
                    "    payload = response.json()\n"
                    "    assert payload['subtotal'] == '12.00'\n"
                    "    assert payload['discount'] == '0.60'\n"
                    "    assert payload['shipping_fee'] == '8.00'\n"
                    "    assert payload['final_total'] == '20.40'\n"
                ),
            )
        ],
        reason="Add quote test.",
        summary="Add quote test.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create quote contract tests",
        task_type="test_generation",
    )

    assert result.accepted is False
    assert any(finding.rule_id == "quote_test_arithmetic_mismatch" for finding in result.findings)


def test_patch_validation_rejects_missing_required_test_file(tmp_path: Path):
    (tmp_path / "tests" / "integration").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/order_service.py",
                reason="App-only patch",
                new_content="def cancel_order(order_id):\n    return {}\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
        validation_command="python -m pytest tests/integration/test_cancel_order_flow.py -q",
    )

    assert not result.accepted
    assert any(finding.rule_id == "missing_required_test_file" for finding in result.findings)
    assert any("tests/integration/test_cancel_order_flow.py" in finding.message for finding in result.findings)


def test_patch_validation_missing_required_test_file_feedback_keeps_target_file_set(tmp_path: Path):
    (tmp_path / "tests" / "api").mkdir(parents=True)
    (tmp_path / "tests" / "services").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/api/test_checkout_tiers_api.py",
                reason="Create API tier quote tests",
                new_content="def test_checkout_tier_api_contract():\n    assert True\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create checkout tier quote tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/api/test_checkout_tiers_api.py "
            "tests/services/test_checkout_tier_service.py -q"
        ),
    )

    assert not result.accepted
    service_findings = [
        finding
        for finding in result.findings
        if finding.rule_id == "missing_required_test_file"
        and finding.path == "tests/services/test_checkout_tier_service.py"
    ]
    assert service_findings
    assert "tests/api/test_checkout_tiers_api.py" in service_findings[0].message
    assert "tests/services/test_checkout_tier_service.py" in service_findings[0].message
    assert "same JSON files list" in service_findings[0].message


def test_patch_validation_allows_creating_required_test_file(tmp_path: Path):
    (tmp_path / "tests" / "integration").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/integration/test_cancel_order_flow.py",
                reason="Create required test file",
                new_content="def test_cancel_order_flow():\n    assert True\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
        validation_command="python -m pytest tests/integration/test_cancel_order_flow.py -q",
    )

    assert result.accepted


def test_patch_validation_rejects_submit_order_double_reserve_test(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_submit_order_rollback_service.py",
                reason="Add rollback test",
                new_content=(
                    "from app.repositories.inventory_repository import get_inventory_by_sku, reserve_inventory\n"
                    "from app.repositories.order_repository import set_fail_next_save\n"
                    "from app.services.checkout_service import submit_order\n"
                    "from app.schemas.checkout import SubmitOrderRequest\n\n"
                    "def test_submit_order_rolls_back_inventory():\n"
                    "    initial_inventory = get_inventory_by_sku('kb-01')\n"
                    "    reserve_inventory('kb-01', 2)\n"
                    "    set_fail_next_save(True)\n"
                    "    payload = SubmitOrderRequest(sku='kb-01', quantity=2)\n"
                    "    try:\n"
                    "        submit_order(payload)\n"
                    "    except ValueError:\n"
                    "        pass\n"
                    "    inventory_after = get_inventory_by_sku('kb-01')\n"
                    "    assert inventory_after['available'] == initial_inventory['available']\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "submit_order_double_reserve_test" for finding in result.findings)


def test_patch_validation_rejects_submit_order_bypass_test(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_submit_order_rollback_service.py",
                reason="Add rollback test",
                new_content=(
                    "from app.repositories.inventory_repository import get_inventory_by_sku\n"
                    "from app.repositories.order_repository import list_orders, save_order, set_fail_next_save\n\n"
                    "def test_submit_order_service_rollback_on_persistence_failure():\n"
                    "    initial_inventory = get_inventory_by_sku('kb-01')\n"
                    "    initial_orders = list_orders()\n"
                    "    set_fail_next_save(True)\n"
                    "    try:\n"
                    "        save_order({'id': 1, 'sku': 'kb-01', 'quantity': 1})\n"
                    "    except ValueError:\n"
                    "        pass\n"
                    "    assert get_inventory_by_sku('kb-01')['available'] == initial_inventory['available']\n"
                    "    assert list_orders() == initial_orders\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "submit_order_bypass_test" for finding in result.findings)


def test_patch_validation_rejects_quote_path_touch_for_submit_order_rollback_task(tmp_path: Path):
    write_submit_order_rollback_repo(tmp_path)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="Touch quote serializer during rollback task",
                new_content="def serialize_quote(quote):\n    return {'sku': quote['sku']}\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        (
            "Create submit-order persistence rollback contract tests\n"
            "Cross subsystems: checkout, orders, inventory, tests\n"
            "Relevant files:\n"
            "- tests/integration/test_submit_order_rollback_contract.py\n"
            "- tests/services/test_submit_order_rollback_service.py\n"
            "- app/services/checkout_service.py\n"
            "- app/repositories/inventory_repository.py\n"
            "- app/repositories/order_repository.py\n"
        ),
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/integration/test_submit_order_rollback_contract.py "
            "tests/services/test_submit_order_rollback_service.py -q"
        ),
    )

    assert not result.accepted
    assert any(finding.rule_id == "submit_order_quote_path_touched" for finding in result.findings)


def test_patch_validation_rejects_checkout_service_changes_outside_submit_order_for_rollback_task(tmp_path: Path):
    write_submit_order_rollback_repo(tmp_path)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/checkout_service.py",
                reason="Change build_quote during rollback task",
                new_content=(
                    "from app.domain.checkout_quote import build_quote_summary\n"
                    "from app.serializers.quote_serializer import serialize_quote\n\n"
                    "def build_quote(payload):\n"
                    "    quote = build_quote_summary(sku=payload['sku'], shipping_fee='12.00')\n"
                    "    return serialize_quote(quote)\n\n"
                    "def submit_order(payload):\n"
                    "    return {'status': 'submitted', 'sku': payload['sku']}\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/integration/test_submit_order_rollback_contract.py "
            "tests/services/test_submit_order_rollback_service.py -q"
        ),
    )

    assert not result.accepted
    assert any(finding.rule_id == "submit_order_quote_isolation_breach" for finding in result.findings)


def test_patch_validation_allows_submit_order_only_change_for_rollback_task(tmp_path: Path):
    write_submit_order_rollback_repo(tmp_path)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/checkout_service.py",
                reason="Change submit_order only",
                new_content=(
                    "from app.domain.checkout_quote import build_quote_summary\n"
                    "from app.serializers.quote_serializer import serialize_quote\n\n"
                    "def build_quote(payload):\n"
                    "    quote = build_quote_summary(sku=payload['sku'], shipping_fee='8.00')\n"
                    "    return serialize_quote(quote)\n\n"
                    "def submit_order(payload):\n"
                    "    return {'status': 'rolled_back', 'sku': payload['sku']}\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/integration/test_submit_order_rollback_contract.py "
            "tests/services/test_submit_order_rollback_service.py -q"
        ),
    )

    assert not any(
        finding.rule_id in {"submit_order_quote_path_touched", "submit_order_quote_isolation_breach"}
        for finding in result.findings
    )
    assert not any(finding.rule_id == "task_response_field_missing" for finding in result.findings)


def test_patch_validation_allows_submit_order_change_with_import_update_for_rollback_task(tmp_path: Path):
    write_submit_order_rollback_repo(tmp_path)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/checkout_service.py",
                reason="Add release_inventory import and rollback handling",
                new_content=(
                    "from app.domain.checkout_quote import build_quote_summary\n"
                    "from app.repositories.inventory_repository import release_inventory\n"
                    "from app.serializers.quote_serializer import serialize_quote\n\n"
                    "def build_quote(payload):\n"
                    "    quote = build_quote_summary(sku=payload['sku'], shipping_fee='8.00')\n"
                    "    return serialize_quote(quote)\n\n"
                    "def submit_order(payload):\n"
                    "    release_inventory(payload['sku'], 1)\n"
                    "    return {'status': 'rolled_back', 'sku': payload['sku']}\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/integration/test_submit_order_rollback_contract.py "
            "tests/services/test_submit_order_rollback_service.py -q"
        ),
    )

    assert not any(
        finding.rule_id in {"submit_order_quote_path_touched", "submit_order_quote_isolation_breach"}
        for finding in result.findings
    )


def test_patch_validation_does_not_pull_quote_required_fields_into_rollback_retry_feedback(tmp_path: Path):
    write_submit_order_rollback_repo(tmp_path)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/checkout_service.py",
                reason="Change submit_order only",
                new_content=(
                    "from app.domain.checkout_quote import build_quote_summary\n"
                    "from app.serializers.quote_serializer import serialize_quote\n\n"
                    "def build_quote(payload):\n"
                    "    quote = build_quote_summary(sku=payload['sku'], shipping_fee='8.00')\n"
                    "    return serialize_quote(quote)\n\n"
                    "def submit_order(payload):\n"
                    "    return {'status': 'rolled_back', 'sku': payload['sku']}\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/integration/test_submit_order_rollback_contract.py "
            "tests/services/test_submit_order_rollback_service.py -q"
        ),
        failure_context=(
            "Patch rejected: keep quote path frozen.\n"
            "Do not edit quote_serializer or shipping_fee projection while fixing submit_order rollback.\n"
        ),
        active_clusters=["quote_projection", "submit_order_rollback"],
    )

    assert not any(finding.rule_id == "task_response_field_missing" for finding in result.findings)


def test_patch_validation_allows_quote_path_touch_when_real_quote_evidence_exists(tmp_path: Path):
    write_submit_order_rollback_repo(tmp_path)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="Touch quote serializer with real quote evidence",
                new_content="def serialize_quote(quote):\n    return {'sku': quote['sku']}\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create submit-order persistence rollback contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/integration/test_submit_order_rollback_contract.py "
            "tests/services/test_submit_order_rollback_service.py -q"
        ),
        failure_context="KeyError: 'shipping_fee' in tests/services/test_checkout_service.py",
        active_clusters=["quote_projection"],
    )

    assert not any(finding.rule_id == "submit_order_quote_path_touched" for finding in result.findings)


def test_patch_validation_rejects_quote_shipping_fee_mismatch_against_pricing_rule(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    (tmp_path / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_shipping_fee(quantity):\n"
        "    return 8.0 if quantity <= 2 else 12.0\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/api/test_checkout_api.py",
                reason="Add notebook quote test.",
                new_content=(
                    "def test_quote_checkout_for_notebook_multiple_silver_tier(client):\n"
                    "    response = client.post(\n"
                    "        '/checkout/quote',\n"
                    "        json={'sku': 'nb-01', 'quantity': 3, 'customer_tier': 'silver'},\n"
                    "    )\n"
                    "    payload = response.json()\n"
                    "    assert payload['subtotal'] == '36.00'\n"
                    "    assert payload['discount'] == '1.80'\n"
                    "    assert payload['shipping_fee'] == '8.00'\n"
                    "    assert payload['final_total'] == '42.20'\n"
                ),
            )
        ],
        reason="Add quote test.",
        summary="Add quote test.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create quote contract tests",
        task_type="test_generation",
    )

    assert result.accepted is False
    assert any(finding.rule_id == "quote_shipping_fee_rule_mismatch" for finding in result.findings)


def test_patch_validation_quote_shipping_fee_feedback_mentions_low_quantity_rule(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    (tmp_path / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_shipping_fee(quantity):\n"
        "    return 8.0 if quantity <= 2 else 12.0\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_checkout_tier_service.py",
                reason="Add service tier quote test.",
                new_content=(
                    "def test_build_quote_handles_tiered_pricing_for_silver():\n"
                    "    quote = build_quote({'sku': 'ms-01', 'quantity': 2, 'customer_tier': 'silver'})\n"
                    "    assert quote['subtotal'] == '90.00'\n"
                    "    assert quote['discount'] == '4.50'\n"
                    "    assert quote['shipping_fee'] == '12.00'\n"
                    "    assert quote['final_total'] == '97.50'\n"
                ),
            )
        ],
        reason="Add quote test.",
        summary="Add quote test.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create checkout tier quote tests",
        task_type="test_generation",
    )

    assert result.accepted is False
    messages = "\n".join(finding.message for finding in result.findings)
    assert "quantity 1 or 2 should use shipping_fee=8.00" in messages
    assert "quantity greater than 2" in messages


def test_patch_validation_rejects_quote_discount_mismatch_against_pricing_rule(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    (tmp_path / "app" / "data").mkdir(parents=True)
    (tmp_path / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_discount(subtotal, customer_tier):\n"
        "    if customer_tier == 'gold':\n"
        "        return round(subtotal * 0.12, 2)\n"
        "    if customer_tier == 'silver':\n"
        "        return round(subtotal * 0.05, 2)\n"
        "    return 0.0\n\n"
        "def calculate_shipping_fee(quantity):\n"
        "    return 8.0 if quantity <= 2 else 12.0\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "data" / "seed.py").write_text(
        "PRODUCTS = [\n"
        "    {'sku': 'kb-01', 'price': 99.9},\n"
        "    {'sku': 'ms-01', 'price': 45},\n"
        "]\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_checkout_tier_service.py",
                reason="Add service tier quote test.",
                new_content=(
                    "from app.schemas.checkout import CheckoutQuoteRequest\n"
                    "from app.services.checkout_service import build_quote\n\n"
                    "def test_build_quote_handles_tiered_pricing_for_silver():\n"
                    "    payload = CheckoutQuoteRequest(sku='kb-01', quantity=3, customer_tier='silver')\n"
                    "    quote = build_quote(payload)\n"
                    "    assert quote['subtotal'] == '299.70'\n"
                    "    assert quote['discount'] == '15.00'\n"
                    "    assert quote['shipping_fee'] == '12.00'\n"
                    "    assert quote['final_total'] == '296.70'\n"
                ),
            )
        ],
        reason="Add quote test.",
        summary="Add quote test.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create checkout tier quote tests",
        task_type="test_generation",
    )

    assert result.accepted is False
    messages = "\n".join(finding.message for finding in result.findings)
    assert any(finding.rule_id == "quote_discount_rule_mismatch" for finding in result.findings)
    assert "pricing_service.py calculates discount=14.99" in messages
    assert "do not change pricing_service just to satisfy an invented test expectation" in messages


def test_patch_validation_allows_multiple_correct_quote_cases_in_one_test(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "data").mkdir(parents=True)
    (tmp_path / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_discount(subtotal, customer_tier):\n"
        "    if customer_tier == 'gold':\n"
        "        return round(subtotal * 0.12, 2)\n"
        "    if customer_tier == 'silver':\n"
        "        return round(subtotal * 0.05, 2)\n"
        "    return 0.0\n\n"
        "def calculate_shipping_fee(quantity):\n"
        "    return 8.0 if quantity <= 2 else 12.0\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "services" / "checkout_service.py").write_text(
        "def build_quote(payload):\n"
        "    return {}\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        "class CheckoutQuoteRequest:\n"
        "    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "data" / "seed.py").write_text(
        "PRODUCTS = [\n"
        "    {'sku': 'kb-01', 'price': 99.9},\n"
        "    {'sku': 'ms-01', 'price': 45},\n"
        "    {'sku': 'nb-01', 'price': 12},\n"
        "]\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/api/test_checkout_tiers_api.py",
                reason="Add API tier quote test.",
                new_content=(
                    "def test_quote_checkout_tiered_discounts_and_shipping(client):\n"
                    "    response = client.post('/checkout/quote', json={'sku': 'kb-01', 'quantity': 1, 'customer_tier': 'gold'})\n"
                    "    payload = response.json()\n"
                    "    assert payload['subtotal'] == '99.90'\n"
                    "    assert payload['discount'] == '11.99'\n"
                    "    assert payload['shipping_fee'] == '8.00'\n"
                    "    assert payload['final_total'] == '95.91'\n\n"
                    "    response = client.post('/checkout/quote', json={'sku': 'ms-01', 'quantity': 3, 'customer_tier': 'silver'})\n"
                    "    payload = response.json()\n"
                    "    assert payload['subtotal'] == '135.00'\n"
                    "    assert payload['discount'] == '6.75'\n"
                    "    assert payload['shipping_fee'] == '12.00'\n"
                    "    assert payload['final_total'] == '140.25'\n\n"
                    "    response = client.post('/checkout/quote', json={'sku': 'nb-01', 'quantity': 2, 'customer_tier': 'standard'})\n"
                    "    payload = response.json()\n"
                    "    assert payload['subtotal'] == '24.00'\n"
                    "    assert payload['discount'] == '0.00'\n"
                    "    assert payload['shipping_fee'] == '8.00'\n"
                    "    assert payload['final_total'] == '32.00'\n"
                ),
            )
        ],
        reason="Add quote test.",
        summary="Add quote test.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create checkout tier quote tests",
        task_type="test_generation",
    )

    assert not any(finding.rule_id == "quote_shipping_fee_rule_mismatch" for finding in result.findings)
    assert not any(finding.rule_id == "quote_discount_rule_mismatch" for finding in result.findings)


def test_patch_validation_rejects_retry_pricing_patch_that_breaks_existing_quote_test(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    (tmp_path / "tests" / "api").mkdir(parents=True)
    (tmp_path / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_shipping_fee(quantity):\n"
        "    return 8.0\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "api" / "test_checkout_api.py").write_text(
        "def test_quote_checkout_for_notebook_multiple_silver_tier(client):\n"
        "    response = client.post(\n"
        "        '/checkout/quote',\n"
        "        json={'sku': 'nb-01', 'quantity': 3, 'customer_tier': 'silver'},\n"
        "    )\n"
        "    payload = response.json()\n"
        "    assert payload['subtotal'] == '36.00'\n"
        "    assert payload['discount'] == '1.80'\n"
        "    assert payload['shipping_fee'] == '8.00'\n"
        "    assert payload['final_total'] == '42.20'\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/pricing_service.py",
                reason="Change shipping tiers.",
                new_content=(
                    "def calculate_shipping_fee(quantity):\n"
                    "    return 8.0 if quantity <= 2 else 12.0\n"
                ),
            )
        ],
        reason="Change shipping tiers.",
        summary="Change shipping tiers.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create quote contract tests",
        task_type="test_generation",
    )

    assert result.accepted is False
    assert any(finding.rule_id == "quote_shipping_fee_rule_mismatch" for finding in result.findings)


def test_patch_validation_rejects_order_serializer_schema_mismatch(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "order.py").write_text(
        "class OrderResponse:\n    id: int\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "serializers" / "order_serializer.py").write_text(
        "def serialize_order(order):\n    return {\"id\": order[\"id\"]}\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/order_serializer.py",
                reason="Expose audit count",
                new_content=(
                    "def serialize_order(order):\n"
                    "    return {\"id\": order[\"id\"], \"audit_event_count\": order[\"audit_event_count\"]}\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Expose order audit_event_count",
        task_type="feature_add",
    )

    assert not result.accepted
    assert any(finding.rule_id == "serializer_schema_mismatch" for finding in result.findings)


def test_patch_validation_rejects_missing_task_declared_quote_field(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "checkout.py").write_text(
        "class CheckoutQuoteResponse:\n"
        "    subtotal: str\n"
        "    discount_amount: str\n"
        "    final_total: str\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "serializers" / "quote_serializer.py").write_text(
        "def serialize_quote(quote):\n    return {\"subtotal\": quote.subtotal}\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="Expose discount amount",
                new_content=(
                    "def serialize_quote(quote):\n"
                    "    return {\n"
                    "        \"subtotal\": quote.subtotal,\n"
                    "        \"discount_amount\": quote.discount_amount,\n"
                    "        \"final_total\": quote.final_total,\n"
                    "    }\n"
                ),
            ),
            PatchFile(
                path="app/schemas/checkout.py",
                reason="Expose discount amount",
                new_content=(
                    "class CheckoutQuoteResponse:\n"
                    "    subtotal: str\n"
                    "    discount_amount: str\n"
                    "    final_total: str\n"
                ),
            ),
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Extend checkout quote response to include discount_amount alongside subtotal, shipping_fee, and final_total.",
        task_type="feature_add",
    )

    assert not result.accepted
    assert any(finding.rule_id == "task_response_field_missing" for finding in result.findings)
    assert any("shipping_fee" in finding.message for finding in result.findings)


def test_patch_validation_order_detail_missing_field_feedback_mentions_service_chain(tmp_path: Path):
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "order.py").write_text(
        "class OrderResponse:\n"
        "    id: int\n"
        "    warehouse_region: str\n"
        "    fulfillment_eta_days: int\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "serializers" / "order_serializer.py").write_text(
        "def serialize_order(order):\n"
        "    return {\n"
        "        'id': order['id'],\n"
        "        'warehouse_region': order['warehouse_region'],\n"
        "        'fulfillment_eta_days': order['fulfillment_eta_days'],\n"
        "    }\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/order_serializer.py",
                reason="Expose partial order detail fields",
                new_content=(
                    "def serialize_order(order):\n"
                    "    return {\n"
                    "        'id': order['id'],\n"
                    "        'warehouse_region': order['warehouse_region'],\n"
                    "        'fulfillment_eta_days': order['fulfillment_eta_days'],\n"
                    "    }\n"
                ),
            ),
            PatchFile(
                path="app/schemas/order.py",
                reason="Expose partial order detail fields",
                new_content=(
                    "class OrderResponse:\n"
                    "    id: int\n"
                    "    warehouse_region: str\n"
                    "    fulfillment_eta_days: int\n"
                ),
            ),
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create order detail tests that expose audit_event_count, audit_event_types, warehouse_region, and fulfillment_eta_days through get_order_detail.",
        task_type="test_generation",
    )

    findings = [finding for finding in result.findings if finding.rule_id == "task_response_field_missing"]
    assert findings
    assert any("patch get_order_detail in app/services/order_service.py together with serialize_order and OrderResponse" in finding.message for finding in findings)


def test_patch_validation_requires_fulfillment_policy_for_eta_fallback_failure(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/order_service.py",
                reason="Adjust order detail",
                new_content="def get_order_detail(order_id):\n    return {}\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Expose warehouse_region on order detail",
        task_type="feature_add",
        failure_context=(
            "assert payload[\"fulfillment_eta_days\"] == 4\n"
            "E       assert 5 == 4\n"
        ),
    )

    assert not result.accepted
    assert any(finding.rule_id == "missing_fulfillment_policy_fix" for finding in result.findings)


def test_patch_validation_requires_order_detail_projection_chain_for_warehouse_region(tmp_path: Path):
    (tmp_path / "tests" / "api").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/api/test_order_detail_region_eta_api.py",
                reason="Only add tests",
                new_content=(
                    "def test_get_order_detail_exposes_warehouse_region(client):\n"
                    "    response = client.get('/orders/1001')\n"
                    "    assert response.json()['warehouse_region'] == 'east'\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create order detail region ETA tests",
        task_type="test_generation",
        failure_context=(
            "KeyError: 'warehouse_region'\n"
            "tests/api/test_order_detail_region_eta_api.py:7: KeyError\n"
        ),
    )

    assert not result.accepted
    assert any(finding.rule_id == "missing_order_detail_projection_chain" for finding in result.findings)
    assert any("serialize_order and OrderResponse together" in finding.message for finding in result.findings)


def test_patch_validation_allows_complete_order_detail_projection_chain_for_warehouse_region(tmp_path: Path):
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/order_serializer.py",
                reason="Serialize warehouse region",
                new_content="def serialize_order(order):\n    return {'warehouse_region': order['warehouse_region']}\n",
            ),
            PatchFile(
                path="app/schemas/order.py",
                reason="Declare warehouse region",
                new_content="class OrderResponse:\n    warehouse_region: str\n",
            ),
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create order detail region ETA tests",
        task_type="test_generation",
        failure_context="KeyError: 'warehouse_region'\n",
    )

    assert result.accepted


def test_patch_validation_defers_eta_policy_gate_when_stage_disallows_policy(tmp_path: Path):
    (tmp_path / "app" / "services").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/checkout_service.py",
                reason="Repair quote stage",
                new_content="def build_quote(payload):\n    return {}\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Add cancel-order flow tests",
        task_type="test_generation",
        failure_context=(
            "assert payload[\"fulfillment_eta_days\"] == 4\n"
            "E       assert 5 == 4\n"
        ),
        active_clusters=["quote_projection", "order_detail_projection"],
        allowed_paths={
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
        },
    )

    assert result.accepted


def test_patch_validation_rejects_wrong_fulfillment_policy_fallback(tmp_path: Path):
    (tmp_path / "app" / "policies").mkdir(parents=True)
    (tmp_path / "app" / "policies" / "fulfillment_policy.py").write_text(
        "def estimate_eta_days(region):\n"
        "    mapping = {\"east\": 2}\n"
        "    return mapping.get(region, 5)\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/policies/fulfillment_policy.py",
                reason="Adjust fallback ETA",
                new_content=(
                    "def estimate_eta_days(region):\n"
                    "    mapping = {\"east\": 2}\n"
                    "    return mapping.get(region, 6)\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Expose warehouse_region on order detail",
        task_type="feature_add",
        failure_context=(
            "assert payload[\"fulfillment_eta_days\"] == 4\n"
            "E       assert 5 == 4\n"
        ),
    )

    assert not result.accepted
    assert any(finding.rule_id == "incorrect_fulfillment_policy_fallback" for finding in result.findings)


def test_patch_validation_does_not_require_eta_policy_from_generic_order_detail_digest(tmp_path: Path):
    (tmp_path / "tests" / "api").mkdir(parents=True)
    (tmp_path / "tests" / "services").mkdir(parents=True)
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/api/test_order_audit_projection_api.py",
                reason="Create API audit projection tests",
                new_content="def test_order_audit_projection_api_placeholder():\n    assert True\n",
            ),
            PatchFile(
                path="tests/services/test_order_audit_projection_service.py",
                reason="Create service audit projection tests",
                new_content="def test_order_audit_projection_service_placeholder():\n    assert True\n",
            ),
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create order audit projection contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/api/test_order_audit_projection_api.py "
            "tests/services/test_order_audit_projection_service.py -q"
        ),
        failure_context=(
            "Typed experience digest:\n"
            "- [order_detail_projection_chain] Repeated validation shows order-detail projection fixes "
            "are incomplete. Patch get_order_detail, serialize_order, OrderResponse, and fulfillment "
            "fallback together instead of changing a single layer.\n"
            "Runtime evidence:\n"
            "- OrderResponse fields: customer_tier, discount, final_total, fulfillment_eta_days, id\n"
            "- serialize_order keys: customer_tier, discount, final_total, fulfillment_eta_days, id\n"
        ),
    )

    assert result.accepted
    assert not any(finding.rule_id == "missing_fulfillment_policy_fix" for finding in result.findings)


def test_patch_validation_keeps_order_audit_task_narrow_when_feedback_mentions_warehouse_region(tmp_path: Path):
    (tmp_path / "app" / "serializers").mkdir(parents=True)
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "tests" / "api").mkdir(parents=True)
    (tmp_path / "tests" / "services").mkdir(parents=True)
    (tmp_path / "tests" / "api" / "test_order_audit_projection_api.py").write_text("", encoding="utf-8")
    (tmp_path / "tests" / "services" / "test_order_audit_projection_service.py").write_text(
        "",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/order_serializer.py",
                reason="Serialize audit projection",
                new_content=(
                    "def serialize_order(order):\n"
                    "    return {\n"
                    "        'audit_event_count': order['audit_event_count'],\n"
                    "        'audit_event_types': order['audit_event_types'],\n"
                    "    }\n"
                ),
            ),
            PatchFile(
                path="app/schemas/order.py",
                reason="Declare audit projection fields",
                new_content=(
                    "class OrderResponse:\n"
                    "    audit_event_count: int\n"
                    "    audit_event_types: list[str]\n"
                ),
            ),
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create order audit projection contract tests",
        task_type="test_generation",
        validation_command=(
            "python -m pytest tests/api/test_order_audit_projection_api.py "
            "tests/services/test_order_audit_projection_service.py -q"
        ),
        failure_context=(
            "Patch validation rejected the previous patch.\n"
            "- task_response_field_missing [app/schemas/order.py]: warehouse_region is missing from schema.\n"
            "- missing_order_detail_projection_chain [app/policies/fulfillment_policy.py]: Validation shows warehouse_region is missing.\n"
        ),
    )

    assert result.accepted
    assert not any(finding.rule_id == "task_response_field_missing" for finding in result.findings)
    assert not any(finding.rule_id == "missing_order_detail_projection_chain" for finding in result.findings)


def test_patch_validation_allows_north_eta_mapping_with_default_fallback(tmp_path: Path):
    (tmp_path / "app" / "policies").mkdir(parents=True)
    (tmp_path / "app" / "policies" / "fulfillment_policy.py").write_text(
        "def estimate_eta_days(region):\n"
        "    mapping = {\"east\": 2}\n"
        "    return mapping.get(region, 5)\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/policies/fulfillment_policy.py",
                reason="Adjust north ETA",
                new_content=(
                    "def estimate_eta_days(region):\n"
                    "    mapping = {\"east\": 2, \"north\": 4}\n"
                    "    return mapping.get(region, 5)\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Expose warehouse_region on order detail",
        task_type="feature_add",
        failure_context=(
            "assert payload[\"fulfillment_eta_days\"] == 4\n"
            "E       assert 5 == 4\n"
        ),
    )

    assert result.accepted


def test_patch_validation_splits_test_and_prod_patch():
    patch = PatchPlan(
        files=[
            PatchFile(path="tests/test_a.py", reason="", new_content="def test_ok(): pass\n"),
            PatchFile(path="app/service.py", reason="", new_content="x = 1\n"),
        ]
    )

    test_patch, prod_patch = PatchValidationPipeline.split_test_prod(patch)

    assert [item.path for item in test_patch.files] == ["tests/test_a.py"]
    assert [item.path for item in prod_patch.files] == ["app/service.py"]


def test_patch_validation_rejects_tests_only_with_app_clusters(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add tests",
                new_content="def test_cancel_order():\n    assert True\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
        active_clusters=["quote_projection", "cancel_order_flow"],
    )

    assert not result.accepted
    assert any(finding.rule_id == "tests_only_with_app_clusters" for finding in result.findings)


def test_patch_validation_rejects_disallowed_stage_file(tmp_path: Path):
    patch = PatchPlan(
        files=[PatchFile(path="app/services/order_service.py", reason="", new_content="x = 1\n")]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
        allowed_paths={"app/services/checkout_service.py"},
    )

    assert not result.accepted
    assert any(finding.rule_id == "stage_disallowed_file" for finding in result.findings)


def test_patch_validation_rejects_undefined_test_helper(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add audit test",
                new_content=(
                    "from app.services.order_service import cancel_order\n\n"
                    "def test_cancel_records_event():\n"
                    "    cancel_order(1001)\n"
                    "    events = get_events()\n"
                    "    assert events\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "test_undefined_names" for finding in result.findings)


def test_patch_validation_rejects_missing_local_import_symbol(tmp_path: Path):
    (tmp_path / "app" / "repositories").mkdir(parents=True)
    (tmp_path / "app" / "repositories" / "order_repository.py").write_text(
        "def set_fail_next_save(value):\n    pass\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/integration/test_order_flow.py",
                reason="Add test",
                new_content=(
                    "from app.repositories.order_repository import set_fail_next_update\n\n"
                    "def test_order_failure():\n"
                    "    set_fail_next_update(True)\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "test_imports_missing_symbol" for finding in result.findings)


def test_patch_validation_rejects_missing_app_import_symbol(tmp_path: Path):
    (tmp_path / "app" / "policies").mkdir(parents=True)
    (tmp_path / "app" / "policies" / "fulfillment_policy.py").write_text(
        "def estimate_eta_days(region):\n    return 4\n",
        encoding="utf-8",
    )
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/order_service.py",
                reason="Update order detail projection",
                new_content=(
                    "from app.policies.fulfillment_policy import get_fulfillment_eta_days\n\n"
                    "def get_order_detail(order_id):\n"
                    "    return get_fulfillment_eta_days({})\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "local_imports_missing_symbol" for finding in result.findings)


def test_patch_validation_rejects_sandbox_import_failure(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="app/services/order_service.py",
                reason="Update order service",
                new_content="import app.missing_module\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
        validation_command="python -c 'import app.services.order_service'",
    )

    assert not result.accepted
    assert any(finding.rule_id == "sandbox_import_failure" for finding in result.findings)


def test_patch_validation_rejects_cancel_failure_test_without_failure_seam(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="Add cancel rollback test",
                new_content=(
                    "from app.services.order_service import cancel_order\n\n"
                    "def test_cancel_order_preserves_state_on_failure():\n"
                    "    try:\n"
                    "        cancel_order(1001)\n"
                    "    except Exception:\n"
                    "        pass\n"
                    "    assert True\n"
                ),
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "cancel_failure_test_without_failure_seam" for finding in result.findings)


def test_patch_validation_rejects_cancel_order_with_submit_order_failure_hook(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/integration/test_order_flow.py",
                reason="Add invalid cancel rollback test.",
                new_content=(
                    "from app.repositories.order_repository import set_fail_next_save\n"
                    "from app.services.order_service import cancel_order\n\n"
                    "def test_cancel_order_rolls_back_on_persistence_failure():\n"
                    "    set_fail_next_save(True)\n"
                    "    try:\n"
                    "        cancel_order(1001)\n"
                    "    except ValueError:\n"
                    "        pass\n"
                ),
            )
        ],
        reason="Add invalid cancel rollback test.",
        summary="Add invalid cancel rollback test.",
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "cancel_order_wrong_failure_seam" for finding in result.findings)


def test_patch_validation_rejects_generated_context_map_edits(tmp_path: Path):
    patch = PatchPlan(
        files=[
            PatchFile(
                path="__repopilot_context_map__.md",
                reason="Update generated context",
                new_content="This should not be edited.\n",
            )
        ]
    )

    result = PatchValidationPipeline(build_config(tmp_path)).validate(
        patch,
        tmp_path,
        "Create cancel-order flow tests",
        task_type="test_generation",
    )

    assert not result.accepted
    assert any(finding.rule_id == "generated_context_map_modified" for finding in result.findings)
