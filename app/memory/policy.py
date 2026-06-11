from __future__ import annotations

from app.memory.catalog import MemoryCatalog
from app.memory.models import MemoryDecision, MemorySuppressionEvent
from app.repair_contract import required_app_paths_for_active_clusters


class MemoryPolicy:
    MAX_CONTEXT_FILES = 2
    MAX_PLANNER_HINTS = 2
    MAX_PLANNER_SEARCH_QUERIES = 2

    def __init__(self, catalog: MemoryCatalog):
        self._catalog = catalog

    def build_planner_payload(self, decision: MemoryDecision) -> dict[str, list[str] | str]:
        return {
            "task_family": decision.task_family,
            "planner_hints": list(decision.planner_hints)[: self.MAX_PLANNER_HINTS],
            "suggested_search_queries": list(decision.suggested_search_queries)[: self.MAX_PLANNER_SEARCH_QUERIES],
        }

    def build_context_priorities(
        self,
        decision: MemoryDecision,
        selected_files: list[str],
        relevant_files: list[str],
    ) -> list[str]:
        relevant = [path for path in relevant_files if path in selected_files]
        memory_candidates = [
            path for path in decision.suggested_files
            if path in selected_files and path not in relevant
        ]
        memory_shortlist = sorted(
            memory_candidates,
            key=self._memory_file_priority,
        )[: self.MAX_CONTEXT_FILES]
        remaining = [
            path for path in selected_files
            if path not in relevant and path not in memory_shortlist
        ]
        return self._dedupe([*relevant, *memory_shortlist, *remaining])

    def build_retry_guidance(
        self,
        decision: MemoryDecision,
        *,
        task: str,
        task_type: str,
        command_output: str,
        modified_files: list[str],
        related_files: list[str],
        active_clusters: list[str],
    ) -> tuple[list[str], list[str], list[MemorySuppressionEvent], list[str]]:
        used_layers: list[str] = []
        used_entries: list[str] = []
        retry_hints: list[str] = []
        suppressions: list[MemorySuppressionEvent] = []
        defer_quote_family = task_type == "test_generation" and not self._allow_quote_retry_pattern(
            task,
            command_output,
            modified_files,
            related_files,
        )
        candidate_ids = decision.retry_entry_ids or [
            *decision.matched_failure_lesson_ids,
            *decision.matched_pattern_ids,
        ]
        candidate_retry_entries = self._find_entries(candidate_ids)
        for entry in candidate_retry_entries:
            allowed, reason = self._allow_retry_entry(
                entry,
                task=task,
                task_type=task_type,
                command_output=command_output,
                modified_files=modified_files,
                related_files=related_files,
                active_clusters=active_clusters,
            )
            if not allowed:
                suppressions.append(
                    MemorySuppressionEvent(
                        entry_id=entry.id,
                        layer=entry.layer,
                        reason=reason,
                    )
                )
                continue
            if defer_quote_family and self._is_quote_family_entry(entry.id):
                suppressions.append(
                    MemorySuppressionEvent(
                        entry_id=entry.id,
                        layer=entry.layer,
                        reason="quote-family failure lesson suppressed on test_generation until serializer/schema/service failure evidence exists",
                    )
                )
                continue
            retry_hints.extend(decision.retry_hints_by_entry.get(entry.id, entry.retry_hints))
            used_entries.append(entry.id)
            if entry.layer not in used_layers:
                used_layers.append(entry.layer)

        return self._dedupe(retry_hints), used_layers, suppressions, self._dedupe(used_entries)

    def _allow_retry_entry(
        self,
        entry,
        *,
        task: str,
        task_type: str,
        command_output: str,
        modified_files: list[str],
        related_files: list[str],
        active_clusters: list[str],
    ) -> tuple[bool, str]:
        haystack = "\n".join(
            [
                task.lower(),
                command_output.lower(),
                " ".join(modified_files).lower(),
                " ".join(related_files).lower(),
            ]
        )
        if entry.blocked_task_types and task_type in entry.blocked_task_types:
            return False, f"{entry.id} blocked for task_type={task_type}"
        if task_type == "test_generation" and entry.id in {
            "memory_quote_contract_repair",
            "memory_failure_quote_test_generation_regression",
        }:
            return False, f"{entry.id} suppressed for test_generation because quote retry memory is not precision-stable yet"
        if (
            task_type == "test_generation"
            and entry.id == "memory_transactional_state_repair"
            and "cancel" in task.lower()
            and "order" in task.lower()
        ):
            return False, (
                f"{entry.id} suppressed for cancel-order test_generation because staged repair and patch validation "
                "are more precise than transactional memory hints for this task family"
            )
        if entry.id == "memory_quote_contract_repair":
            app_paths = [path for path in modified_files if not path.startswith("tests/")]
            if app_paths and all(path == "app/domain/checkout_quote.py" for path in app_paths):
                return False, f"{entry.id} suppressed because current quote patch is domain-only"
            if task_type == "feature_add" and not self._allow_quote_feature_retry_pattern(
                task,
                command_output,
                modified_files,
                related_files,
            ):
                return False, f"{entry.id} suppressed for feature_add until quote contract drift evidence is precise"
        if (
            entry.id in {"memory_response_projection_order_detail", "memory_eval_projection_transfer"}
            and task_type == "bug_fix"
            and self._is_fulfillment_fallback_task(task)
        ):
            return False, (
                f"{entry.id} suppressed for fulfillment/fallback bug_fix; workflow root-cause and "
                "response-projection gates handle this task family without high-risk memory"
            )
        required_paths = required_app_paths_for_active_clusters(active_clusters)
        if required_paths and entry.suggested_files:
            suggested_app_paths = {
                path for path in entry.suggested_files if path.startswith("app/")
            }
            if suggested_app_paths and not suggested_app_paths.intersection(required_paths):
                return False, (
                    f"{entry.id} suppressed by repair-contract alignment gate for active cluster "
                    f"{active_clusters[0]}"
                )
        negative = [term for term in entry.negative_evidence if term.lower() in haystack]
        if negative:
            return False, f"{entry.id} negative evidence matched: {', '.join(negative)}"
        positive = [term for term in entry.positive_evidence if term.lower() in haystack]
        if entry.requires_evidence and not positive:
            return False, f"{entry.id} suppressed until retry evidence exists"
        if entry.activation_stage != "retry" and entry.risk_level == "high":
            return False, f"{entry.id} high-risk memory is retry-only"
        if entry.suggested_files:
            touched = set(modified_files) | set(related_files)
            if touched and not touched.intersection(entry.suggested_files):
                return False, f"{entry.id} suppressed because current patch/failure scope is unrelated"
        return True, ""

    def _allow_quote_retry_pattern(
        self,
        task: str,
        command_output: str,
        modified_files: list[str],
        related_files: list[str],
    ) -> bool:
        task_lower = task.lower()
        if "quote" not in task_lower and "customer_tier" not in task_lower:
            return False
        has_real_tests = any(path.startswith("tests/") for path in related_files + modified_files)
        non_test_patch = any(not path.startswith("tests/") for path in modified_files)
        serializer_signal = any(
            token in command_output
            for token in [
                "shipping_fee",
                "final_total",
                "serialize_quote",
                "checkoutquoteresponse",
                "quote_serializer",
                "schemas/checkout",
                "keyerror",
            ]
        )
        return has_real_tests and non_test_patch and serializer_signal

    def _allow_quote_feature_retry_pattern(
        self,
        task: str,
        command_output: str,
        modified_files: list[str],
        related_files: list[str],
    ) -> bool:
        task_lower = task.lower()
        output_lower = command_output.lower()
        if "quote" not in task_lower and "checkout" not in task_lower:
            return False
        projection_failure = any(
            token in output_lower
            for token in (
                "keyerror",
                "shipping_fee",
                "discount_amount",
                "checkoutquoteresponse",
                "quote_serializer",
                "serialize_quote",
                "schemas/checkout",
                "response_model",
            )
        )
        touched = set(modified_files) | set(related_files)
        projection_paths = {
            "app/services/checkout_service.py",
            "app/serializers/quote_serializer.py",
            "app/schemas/checkout.py",
        }
        touched_projection = bool(touched.intersection(projection_paths))
        if not projection_failure or not touched_projection:
            return False
        if "discount_amount" in task_lower or "discount breakdown" in task_lower:
            risky_paths = {
                "app/domain/checkout_quote.py",
                "app/services/pricing_service.py",
            }
            if touched.intersection(risky_paths) and not any(
                token in output_lower
                for token in (
                    "pricing_service",
                    "build_quote_summary",
                    "unexpected keyword argument",
                )
            ):
                return False
        return True

    @staticmethod
    def _is_fulfillment_root_cause_active(task: str, command_output: str) -> bool:
        task_lower = task.lower()
        output_lower = command_output.lower()
        if not MemoryPolicy._is_fulfillment_fallback_task(task):
            return False
        policy_failure = any(
            token in output_lower
            for token in (
                "fulfillment_eta_days",
                "assert 5 == 4",
                "5 == 4",
                "fallback eta",
                "region fallback",
            )
        )
        projection_failure = any(
            token in output_lower
            for token in (
                "serializer_schema_mismatch",
                "serialize_order returns fields missing",
                "orderresponse",
                "keyerror",
                "audit_event_count",
                "audit_event_types",
            )
        )
        return policy_failure and not projection_failure

    @staticmethod
    def _is_fulfillment_fallback_task(task: str) -> bool:
        task_lower = task.lower()
        return any(token in task_lower for token in ("fulfillment", "fallback", "eta", "region"))

    @staticmethod
    def _is_quote_family_entry(entry_id: str) -> bool:
        return entry_id in {
            "memory_quote_contract_repair",
            "memory_failure_quote_test_generation_regression",
        }

    @staticmethod
    def _memory_file_priority(path: str) -> tuple[int, str]:
        priorities = [
            "tests/conftest.py",
            "app/data/seed.py",
            "app/serializers/",
            "app/schemas/",
            "app/services/",
            "app/domain/",
            "app/repositories/",
            "app/main.py",
        ]
        for index, prefix in enumerate(priorities):
            if path.startswith(prefix) or path == prefix:
                return index, path
        return len(priorities), path

    def _find_entries(self, entry_ids: list[str]):
        wanted = set(entry_ids)
        return [entry for entry in self._catalog.entries if entry.id in wanted]

    @staticmethod
    def _dedupe(values: list[str]) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if value and value not in deduped:
                deduped.append(value)
        return deduped
