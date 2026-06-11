from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from app.state import PatchValidationResult


@dataclass(slots=True)
class DistilledExperience:
    experience_id: str
    summary: str


class ExperienceDistiller:
    CANCEL_SEAM_RULES = {
        "cancel_failure_test_without_failure_seam",
        "cancel_order_wrong_failure_seam",
        "invented_failure_hook",
        "synthetic_cancel_rollback_test",
    }
    HELPER_IMPORT_RULES = {
        "test_undefined_names",
        "test_imports_missing_symbol",
    }
    AUDIT_EXPORT_RULES = {
        "test_imports_missing_symbol",
        "local_imports_missing_symbol",
    }
    ORDER_DETAIL_CHAIN_RULES = {
        "task_response_field_missing",
        "missing_order_detail_projection_chain",
        "missing_fulfillment_policy_fix",
    }

    def distill(self, validation_results: list[PatchValidationResult]) -> list[DistilledExperience]:
        findings = [
            finding
            for result in validation_results
            if not result.accepted
            for finding in result.findings
        ]
        if not findings:
            return []

        rule_counts = Counter(finding.rule_id for finding in findings)
        rendered_messages = " ".join(finding.message for finding in findings).lower()
        experiences: list[DistilledExperience] = []

        cancel_count = sum(rule_counts[rule_id] for rule_id in self.CANCEL_SEAM_RULES)
        if cancel_count >= 2:
            experiences.append(
                DistilledExperience(
                    experience_id="cancel_order_no_failure_seam",
                    summary=(
                        "Repeated validation shows there is no real cancel_order rollback seam for the generated subcase. "
                        "Remove preserve-state / rollback tests unless repository context exposes update_order or release_inventory failure hooks."
                    ),
                )
            )

        helper_count = sum(rule_counts[rule_id] for rule_id in self.HELPER_IMPORT_RULES)
        if helper_count >= 1 and ("list_events" in rendered_messages or "get_events" in rendered_messages):
            experiences.append(
                DistilledExperience(
                    experience_id="audit_helper_must_be_explicit",
                    summary=(
                        "Repeated validation shows audit helpers must be imported explicitly. "
                        "Use app.services.audit_service.get_events or app.repositories.audit_repository.list_events and never call bare list_events."
                    ),
                )
            )

        audit_export_count = sum(rule_counts[rule_id] for rule_id in self.AUDIT_EXPORT_RULES)
        if audit_export_count >= 1 and (
            "audit_service" in rendered_messages
            or "audit_repository" in rendered_messages
            or "get_audit_events_for_order" in rendered_messages
        ):
            experiences.append(
                DistilledExperience(
                    experience_id="audit_helper_exports_are_fixed",
                    summary=(
                        "Validation shows the patch imported a nonexistent audit helper. "
                        "Use the repository's fixed audit exports only: app.services.audit_service.get_events or "
                        "app.repositories.audit_repository.list_events."
                    ),
                )
            )

        projection_count = sum(rule_counts[rule_id] for rule_id in self.ORDER_DETAIL_CHAIN_RULES)
        if projection_count >= 2:
            experiences.append(
                DistilledExperience(
                    experience_id="order_detail_projection_chain",
                    summary=(
                        "Repeated validation shows order-detail projection fixes are incomplete. "
                        "Patch get_order_detail, serialize_order, OrderResponse, and fulfillment fallback together instead of changing a single layer."
                    ),
                )
            )

        if rule_counts["missing_required_test_file"] >= 1:
            experiences.append(
                DistilledExperience(
                    experience_id="keep_required_test_file_set_together",
                    summary=(
                        "Validation requires the exact target test file set from the command. "
                        "Create or keep all required target test files together before returning unrelated app-only patches."
                    ),
                )
            )

        return experiences
