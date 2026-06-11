from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class FailureCluster:
    cluster_id: str
    title: str
    evidence: list[str] = field(default_factory=list)
    required_files: list[str] = field(default_factory=list)
    guidance: list[str] = field(default_factory=list)


class FailureClusterAnalyzer:
    def analyze(self, task: str, output: str) -> list[FailureCluster]:
        task_lower = task.lower()
        output_lower = output.lower()
        clusters: list[FailureCluster] = []

        if "shipping_fee" in output_lower:
            clusters.append(
                FailureCluster(
                    cluster_id="quote_projection",
                    title="Quote response projection",
                    evidence=["shipping_fee"],
                    required_files=[
                        "app/serializers/quote_serializer.py",
                        "app/schemas/checkout.py",
                        "app/services/checkout_service.py",
                    ],
                    guidance=[
                        "Expose shipping_fee through serialize_quote and CheckoutQuoteResponse.",
                        "Preserve existing string money formatting for quote response fields.",
                        "Do not edit checkout quote tests to hide missing response fields.",
                    ],
                )
            )

        if (
            "test_submit_order_surfaces_persistence_failure" in output_lower
            or "order persistence failed" in output_lower
            or ("after[\"available\"] == before[\"available\"]" in output_lower and "submit_order" in output_lower)
            or (
                "submit_order" in output_lower
                and "inventory_after" in output_lower
                and "available" in output_lower
            )
            or (
                "submit_order" in output_lower
                and "inventory" in output_lower
                and "restored" in output_lower
            )
        ):
            clusters.append(
                FailureCluster(
                    cluster_id="submit_order_rollback",
                    title="Submit-order rollback",
                    evidence=["submit_order persistence failure"],
                    required_files=[
                        "app/services/checkout_service.py",
                        "app/repositories/inventory_repository.py",
                        "app/repositories/order_repository.py",
                    ],
                    guidance=[
                        "If save_order fails after reserve_inventory, release the reserved inventory before re-raising.",
                        "Do not append or persist partial orders on save failure.",
                        "For generated rollback tests, do not manually reserve inventory before calling submit_order; submit_order owns the reservation.",
                    ],
                )
            )

        order_projection_terms = [
            "audit_event_count",
            "audit_event_types",
            "warehouse_region",
            "fulfillment_eta_days",
        ]
        matched_order_terms = [term for term in order_projection_terms if term in output_lower]
        if matched_order_terms:
            clusters.append(
                FailureCluster(
                    cluster_id="order_detail_projection",
                    title="Order-detail response projection",
                    evidence=matched_order_terms,
                    required_files=[
                        "app/services/order_service.py",
                        "app/services/audit_service.py",
                        "app/repositories/audit_repository.py",
                        "app/serializers/order_serializer.py",
                        "app/schemas/order.py",
                        "app/policies/fulfillment_policy.py",
                    ],
                    guidance=[
                        "Update get_order_detail, serialize_order, and OrderResponse together.",
                        "Derive audit_event_count and audit_event_types from the existing audit repository.",
                        "Preserve warehouse_region and use the expected region fallback ETA.",
                    ],
                )
            )

        cancel_terms = (
            "order_canceled",
            "released_quantity",
            "release_inventory",
            "release inventory",
            "released inventory",
            "inventory release",
            "already canceled",
            "cancel_order_records",
            "cancel_order_restores",
            "cancel_order_preserves_state",
            "cancel_order_preserves_inventory",
        )
        cancel_status_failure = "cancel" in output_lower and "status" in output_lower and "canceled" in output_lower
        cancel_inventory_failure = "cancel_order" in output_lower and "inventory" in output_lower and (
            "available" in output_lower or "release" in output_lower or "released" in output_lower
        )
        if any(term in output_lower for term in cancel_terms) or cancel_status_failure or cancel_inventory_failure:
            cancel_guidance = [
                "Successful cancel_order should release inventory, mark the order canceled, and record order_canceled.",
                "Do not create rollback tests that raise a synthetic exception after cancel_order returns successfully.",
                "Rollback tests must use real repository/service failure hooks or be omitted.",
                "Do not invent hooks such as set_fail_next_release unless the repository already defines them.",
            ]
            if "set_fail_next_release" in output_lower or "nameerror" in output_lower:
                cancel_guidance.append(
                    "Remove invented failure-hook imports and tests; rely on existing repository APIs only."
                )
            clusters.append(
                FailureCluster(
                    cluster_id="cancel_order_flow",
                    title="Cancel-order lifecycle",
                    evidence=["cancel_order"],
                    required_files=[
                        "app/services/order_service.py",
                        "app/services/audit_service.py",
                        "app/repositories/inventory_repository.py",
                        "app/repositories/order_repository.py",
                        "app/repositories/audit_repository.py",
                        "tests/integration/test_order_flow.py",
                        "tests/services/test_order_service.py",
                    ],
                    guidance=cancel_guidance,
                )
            )

        return self._dedupe(clusters)

    @staticmethod
    def render(clusters: list[FailureCluster]) -> str:
        if not clusters:
            return ""
        pieces = ["Failure clusters and repair suggestions:"]
        for cluster in clusters:
            pieces.append(f"- {cluster.cluster_id}: {cluster.title}")
            if cluster.required_files:
                pieces.append("  Files: " + ", ".join(cluster.required_files))
            for item in cluster.guidance:
                pieces.append(f"  - {item}")
        pieces.append(
            "Cluster gate: patch application code for all active clusters before adding more tests. "
            "Do not submit a tests-only retry when clusters include application-code failures."
        )
        return "\n".join(pieces)

    @staticmethod
    def required_files(clusters: list[FailureCluster]) -> list[str]:
        files: list[str] = []
        for cluster in clusters:
            for path in cluster.required_files:
                if path not in files:
                    files.append(path)
        return files

    @staticmethod
    def _dedupe(clusters: list[FailureCluster]) -> list[FailureCluster]:
        seen: set[str] = set()
        deduped: list[FailureCluster] = []
        for cluster in clusters:
            if cluster.cluster_id in seen:
                continue
            seen.add(cluster.cluster_id)
            deduped.append(cluster)
        return deduped
