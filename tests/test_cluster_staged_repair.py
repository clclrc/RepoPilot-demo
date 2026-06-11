from __future__ import annotations

from app.cluster_staged_repair import ClusterStagedRepair


def test_cluster_staged_repair_selects_first_active_stage():
    repair = ClusterStagedRepair()

    stage = repair.select_stage(["order_detail_projection", "quote_projection"])

    assert stage is not None
    assert stage.stage_id == "quote_projection"
    assert "app/serializers/quote_serializer.py" in stage.allowed_paths


def test_cluster_staged_repair_selects_next_uncompleted_stage():
    repair = ClusterStagedRepair()

    stage = repair.select_next_stage(
        ["quote_projection", "submit_order_rollback", "order_detail_projection"],
        completed_stages={"quote_projection"},
    )

    assert stage is not None
    assert stage.stage_id == "submit_order_rollback"


def test_cluster_staged_repair_preflights_only_observed_cancel_order_stages():
    repair = ClusterStagedRepair()

    clusters = repair.preflight_clusters(
        "Title: Add cancel-order flow tests",
        "test_generation",
        ["cancel_order_flow", "order_detail_projection"],
    )

    assert clusters == [
        "order_detail_projection",
        "cancel_order_flow",
    ]


def test_cluster_staged_repair_requires_cancel_order_multi_cluster():
    repair = ClusterStagedRepair()

    assert repair.should_stage(
        "Title: Add cancel-order flow tests",
        "test_generation",
        ["quote_projection", "cancel_order_flow"],
    )
    assert not repair.should_stage(
        "Title: Add quote tests",
        "test_generation",
        ["quote_projection"],
    )


def test_cluster_staged_repair_handles_order_detail_test_generation():
    repair = ClusterStagedRepair()

    assert repair.should_stage(
        "Title: Add order-detail projection tests without quote transfer",
        "test_generation",
        ["order_detail_projection"],
    )
    stage = repair.select_stage(["order_detail_projection"])

    assert stage is not None
    assert stage.stage_id == "order_detail_projection"
    assert "app/policies/fulfillment_policy.py" in stage.context_paths


def test_cluster_staged_repair_handles_submit_order_rollback_test_generation():
    repair = ClusterStagedRepair()

    assert repair.should_stage(
        "Title: Create submit-order persistence rollback contract tests",
        "test_generation",
        ["quote_projection", "submit_order_rollback"],
    )


def test_cluster_staged_repair_handles_order_detail_failures_inside_cancel_order_task():
    repair = ClusterStagedRepair()

    assert repair.should_stage(
        "Title: Create cancel-order flow tests",
        "test_generation",
        ["order_detail_projection"],
    )


def test_cluster_staged_repair_cancel_stage_allows_target_cancel_test_file():
    repair = ClusterStagedRepair()

    stage = repair.select_stage(["cancel_order_flow"])

    assert stage is not None
    assert "tests/integration/test_cancel_order_flow.py" in stage.allowed_paths
    assert "tests/integration/test_cancel_order_flow.py" in stage.context_paths


def test_cluster_staged_repair_handles_order_detail_feature_add():
    repair = ClusterStagedRepair()

    assert repair.should_stage(
        "Title: Expose warehouse_region on order detail",
        "feature_add",
        ["order_detail_projection"],
    )
