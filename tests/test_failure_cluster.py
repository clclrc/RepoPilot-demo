from app.failure_cluster import FailureClusterAnalyzer


def test_failure_cluster_analyzer_detects_cancel_order_multi_cluster_failures():
    output = "\n".join(
        [
            "KeyError: 'shipping_fee'",
            "test_submit_order_surfaces_persistence_failure",
            "KeyError: 'audit_event_count'",
            "KeyError: 'audit_event_types'",
            "assert detail['fulfillment_eta_days'] == 4",
            "test_cancel_order_preserves_state_on_failure",
        ]
    )

    clusters = FailureClusterAnalyzer().analyze(
        "Title: Add cancel-order flow tests that preserve rollback guarantees",
        output,
    )

    cluster_ids = [cluster.cluster_id for cluster in clusters]
    assert "quote_projection" in cluster_ids
    assert "submit_order_rollback" in cluster_ids
    assert "order_detail_projection" in cluster_ids
    assert "cancel_order_flow" in cluster_ids
    required_files = FailureClusterAnalyzer.required_files(clusters)
    assert "app/serializers/quote_serializer.py" in required_files
    assert "app/services/checkout_service.py" in required_files
    assert "app/services/order_service.py" in required_files
    assert "app/schemas/order.py" in required_files


def test_failure_cluster_render_includes_cluster_gate():
    clusters = FailureClusterAnalyzer().analyze(
        "Title: Add cancel-order flow tests",
        "KeyError: 'shipping_fee'\n",
    )

    rendered = FailureClusterAnalyzer.render(clusters)

    assert "Failure clusters and repair suggestions" in rendered
    assert "quote_projection" in rendered
    assert "Cluster gate" in rendered


def test_failure_cluster_does_not_infer_cancel_stage_from_task_title_only():
    output = "\n".join(
        [
            "test_cancel_order_detail_includes_audit_info",
            "KeyError: 'audit_event_count'",
            "assert detail['fulfillment_eta_days'] == 4",
        ]
    )

    clusters = FailureClusterAnalyzer().analyze(
        "Title: Create cancel-order flow tests",
        output,
    )

    cluster_ids = [cluster.cluster_id for cluster in clusters]
    assert "order_detail_projection" in cluster_ids
    assert "cancel_order_flow" not in cluster_ids


def test_failure_cluster_detects_submit_order_inventory_after_rollback_failure():
    output = "\n".join(
        [
            "submit_order(payload)",
            "inventory_after = get_inventory_by_sku(\"kb-01\")",
            "assert inventory_after[\"available\"] == initial_inventory[\"available\"]",
            "E assert 6 == 8",
        ]
    )

    clusters = FailureClusterAnalyzer().analyze(
        "Title: Create submit-order persistence rollback contract tests",
        output,
    )

    rendered = FailureClusterAnalyzer.render(clusters)
    assert "submit_order_rollback" in [cluster.cluster_id for cluster in clusters]
    assert "do not manually reserve inventory before calling submit_order" in rendered
