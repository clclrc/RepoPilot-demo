from __future__ import annotations

from dataclasses import dataclass, field

from app.task_parser import has_submit_order_rollback_surface


@dataclass(slots=True)
class RepairStage:
    stage_id: str
    title: str
    allowed_paths: set[str] = field(default_factory=set)
    context_paths: list[str] = field(default_factory=list)
    validation_command: str = ""
    guidance: str = ""


class ClusterStagedRepair:
    ORDER = [
        "quote_projection",
        "submit_order_rollback",
        "order_detail_projection",
        "cancel_order_flow",
    ]

    STAGES = {
        "quote_projection": RepairStage(
            stage_id="quote_projection",
            title="Quote projection repair",
            allowed_paths={
                "app/services/checkout_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
            },
            context_paths=[
                "app/services/checkout_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
            ],
            validation_command="python -m pytest tests/services/test_checkout_service.py tests/api/test_checkout_api.py -q",
            guidance=(
                "Stage quote_projection: only repair checkout quote projection. "
                "Expose shipping_fee through checkout_service, serialize_quote, and CheckoutQuoteResponse together. "
                "Return a patch that edits only the allowed quote files for this stage; do not edit tests."
            ),
        ),
        "submit_order_rollback": RepairStage(
            stage_id="submit_order_rollback",
            title="Submit-order app-first rollback repair",
            allowed_paths={
                "app/services/checkout_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
            },
            context_paths=[
                "app/services/checkout_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
            ],
            validation_command="python -m pytest tests/integration/test_order_flow.py -q",
            guidance=(
                "Stage submit_order_rollback: rollback tests already define the contract, so switch to app-first repair. "
                "Freeze tests plus quote serializer/schema/domain files and repair only submit_order, inventory rollback, and order persistence state. "
                "If persistence fails after inventory reservation, release inventory and avoid partial saved state. "
                "Return a patch that edits only the allowed checkout/inventory/order repository files; do not edit tests."
            ),
        ),
        "order_detail_projection": RepairStage(
            stage_id="order_detail_projection",
            title="Order-detail projection repair",
            allowed_paths={
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/audit_repository.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
                "app/policies/fulfillment_policy.py",
            },
            context_paths=[
                "app/policies/fulfillment_policy.py",
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
                "app/services/audit_service.py",
                "app/repositories/audit_repository.py",
            ],
            validation_command="python -m pytest tests/services/test_order_service.py tests/api/test_orders_api.py -q",
            guidance=(
                "Stage order_detail_projection: only repair order detail projection. "
                "Expose audit event fields, warehouse_region, and fallback fulfillment ETA through service, serializer, and schema. "
                "For audit_event_count, audit_event_types, warehouse_region, or fulfillment_eta_days, update app/services/order_service.py, "
                "app/serializers/order_serializer.py, and app/schemas/order.py together so FastAPI response_model does not drop fields. "
                "If the remaining failure is fulfillment_eta_days returning 5 instead of 4 for an unknown or fallback region, "
                "edit app/policies/fulfillment_policy.py so the fallback ETA is 4. "
                "Return a patch that edits only the allowed order/audit/fulfillment files; do not edit tests, checkout, or quote files."
            ),
        ),
        "cancel_order_flow": RepairStage(
            stage_id="cancel_order_flow",
            title="Cancel-order lifecycle repair",
            allowed_paths={
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
                "app/repositories/audit_repository.py",
                "tests/integration/test_cancel_order_flow.py",
                "tests/integration/test_order_flow.py",
                "tests/services/test_order_service.py",
            },
            context_paths=[
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
                "app/repositories/audit_repository.py",
                "tests/integration/test_cancel_order_flow.py",
                "tests/integration/test_order_flow.py",
                "tests/services/test_order_service.py",
            ],
            validation_command="python -m pytest tests/integration/test_order_flow.py tests/services/test_order_service.py -q",
            guidance=(
                "Stage cancel_order_flow: repair cancel_order behavior and its tests only after earlier clusters are clear. "
                "Use existing fixtures and real repository/service failure seams; do not invent fake hooks."
            ),
        ),
    }

    def should_stage(self, task: str, task_type: str, active_clusters: list[str]) -> bool:
        task_lower = task.lower()
        app_clusters = [cluster for cluster in active_clusters if cluster in self.ORDER]
        if (
            task_type == "test_generation"
            and has_submit_order_rollback_surface(task)
            and "submit_order_rollback" in app_clusters
        ):
            return True
        if (
            task_type in {"feature_add", "test_generation"}
            and "order_detail_projection" in app_clusters
        ):
            return True
        return (
            task_type == "test_generation"
            and "cancel" in task_lower
            and "order" in task_lower
            and len(app_clusters) >= 2
        )

    def preflight_clusters(self, task: str, task_type: str, observed_clusters: list[str]) -> list[str]:
        observed = set(observed_clusters)
        ordered_observed = [cluster for cluster in self.ORDER if cluster in observed]
        extras = [cluster for cluster in observed_clusters if cluster not in self.ORDER]
        return self._dedupe([*ordered_observed, *extras])

    def select_stage(self, active_clusters: list[str]) -> RepairStage | None:
        return self.select_next_stage(active_clusters, completed_stages=set())

    def select_next_stage(self, active_clusters: list[str], completed_stages: set[str]) -> RepairStage | None:
        active = set(active_clusters)
        for stage_id in self.ORDER:
            if stage_id in active and stage_id not in completed_stages:
                return self.STAGES[stage_id]
        return None

    @staticmethod
    def _dedupe(values: list[str]) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if value not in deduped:
                deduped.append(value)
        return deduped
