from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.context_map import CONTEXT_MAP_PATH, ContextMapBuilder
from app.memory import MemoryDecision, MemoryStore
from app.repair_contract import REPAIR_CONTRACT_PATH, RepairContractBuilder
from app.state import FileSnippet, Plan, SearchHit
from app.task_parser import (
    extract_relevant_files,
    has_order_audit_projection_surface,
    has_order_detail_surface,
    has_quote_surface,
)
from app.tools.file_tools import read_file
from app.tools.search_tools import search_code


class ContextBuilder:
    def __init__(self, config: AppConfig, memory_store: MemoryStore | None = None):
        self._config = config
        self._memory_store = memory_store
        self._context_map_builder = ContextMapBuilder()
        self._repair_contract_builder = RepairContractBuilder()

    def collect(
        self,
        repo_path: Path,
        plan: Plan,
        task: str,
        repo_files: list[str],
        memory_decision: MemoryDecision | None = None,
    ) -> tuple[dict[str, list[SearchHit]], dict[str, FileSnippet], list[str]]:
        search_hits: dict[str, list[SearchHit]] = {}
        file_contexts: dict[str, FileSnippet] = {}
        relevant_files = extract_relevant_files(task)
        repair_contract = self._repair_contract_builder.build(repo_path, task, repo_files)
        search_selected_files: list[str] = []

        for query in plan.search_queries:
            hits = search_code(query, str(repo_path), self._config.max_search_hits)
            search_hits[query] = hits
            for hit in hits:
                rel_path = str(Path(hit.path).resolve().relative_to(repo_path.resolve()))
                if rel_path not in search_selected_files:
                    search_selected_files.append(rel_path)

        contract_must_read_files = (
            list(repair_contract.must_read_files)
            if repair_contract is not None
            else []
        )
        inferred_files = self._infer_related_files(task, repo_files)
        remembered_files = list(memory_decision.suggested_files) if memory_decision is not None else []
        selected_files = self._dedupe_paths(
            [
                *relevant_files,
                *contract_must_read_files,
                *list(plan.candidate_paths),
                *inferred_files,
                *search_selected_files,
                *remembered_files,
            ]
        )

        if self._memory_store is not None and memory_decision is not None:
            selected_files = self._memory_store.prioritize_context_files(
                memory_decision,
                selected_files,
                [*relevant_files, *contract_must_read_files],
            )

        for rel_path in selected_files[: self._config.max_search_hits]:
            abs_path = repo_path / rel_path
            if not abs_path.exists():
                continue
            snippet = read_file(str(abs_path), 1, self._config.max_file_lines)
            file_contexts[rel_path] = snippet

        if repair_contract is not None:
            rendered = repair_contract.render()
            repair_contract_snippet = FileSnippet(
                path=REPAIR_CONTRACT_PATH,
                start_line=1,
                end_line=len(rendered.splitlines()),
                content=rendered,
                total_lines=len(rendered.splitlines()),
            )
            file_contexts = {REPAIR_CONTRACT_PATH: repair_contract_snippet, **file_contexts}

        context_map = self._context_map_builder.build(repo_path, task, repo_files)
        if context_map is not None:
            rendered = context_map.render()
            context_map_snippet = FileSnippet(
                path=CONTEXT_MAP_PATH,
                start_line=1,
                end_line=len(rendered.splitlines()),
                content=rendered,
                total_lines=len(rendered.splitlines()),
            )
            file_contexts = {**({REPAIR_CONTRACT_PATH: file_contexts[REPAIR_CONTRACT_PATH]} if REPAIR_CONTRACT_PATH in file_contexts else {}), CONTEXT_MAP_PATH: context_map_snippet, **{k: v for k, v in file_contexts.items() if k != REPAIR_CONTRACT_PATH}}

        return search_hits, file_contexts, selected_files

    @staticmethod
    def _dedupe_paths(paths: list[str]) -> list[str]:
        deduped: list[str] = []
        for path in paths:
            if path and path not in deduped:
                deduped.append(path)
        return deduped

    @staticmethod
    def _infer_related_files(task: str, repo_files: list[str]) -> list[str]:
        task_lower = task.lower()
        quote_surface = has_quote_surface(task)
        candidates: list[str] = []
        file_set = set(repo_files)

        def add(*paths: str) -> None:
            for path in paths:
                if path in file_set and path not in candidates:
                    candidates.append(path)

        if "health" in task_lower:
            add("app/main.py", "tests/test_health.py")
            if any(path.startswith("app/routers/") for path in repo_files):
                candidates.append("app/routers/health.py")
        if "items" in task_lower or "item" in task_lower:
            add("app/routers/items.py", "app/services/item_service.py", "tests/test_items_api.py")
            add(
                "app/api/routers/items.py",
                "app/services/item_service.py",
                "app/repositories/item_repository.py",
                "app/utils/formatters.py",
                "tests/api/test_items_api.py",
                "tests/repositories/test_item_repository.py",
                "tests/services/test_item_service.py",
                "tests/services/test_inventory_summary.py",
                "app/data/seed.py",
            )
        if "display_name" in task_lower or "display name" in task_lower:
            add("app/schemas/item.py", "app/services/item_service.py", "app/utils/formatters.py", "tests/test_items_api.py")
        if "format_price" in task_lower or "price formatting" in task_lower or "price" in task_lower:
            add("app/utils/formatters.py", "tests/test_utils.py")
            add("app/utils/formatters.py", "tests/api/test_items_api.py", "tests/services/test_item_service.py")
        if "validate_item_name" in task_lower or "item name" in task_lower or "validator" in task_lower:
            add("app/utils/validators.py", "tests/test_utils.py")
        if "create_item" in task_lower or "default stock" in task_lower or "stock" in task_lower:
            add("app/services/item_service.py", "app/schemas/item.py", "app/utils/formatters.py", "tests/test_item_service.py")
            add("app/services/item_service.py", "tests/services/test_item_service.py")
        if "repository" in task_lower or "repo" in task_lower:
            add("app/repositories/item_repository.py", "tests/repositories/test_item_repository.py", "app/data/seed.py")
        if "missing-item" in task_lower or "missing item" in task_lower or "not-found" in task_lower or "404" in task_lower:
            add(
                "app/repositories/item_repository.py",
                "app/services/item_service.py",
                "app/api/routers/items.py",
                "app/utils/formatters.py",
                "tests/api/test_items_api.py",
                "tests/repositories/test_item_repository.py",
            )
        if "category" in task_lower or "filter" in task_lower:
            add(
                "app/api/routers/items.py",
                "app/services/item_service.py",
                "app/repositories/item_repository.py",
                "app/utils/formatters.py",
                "tests/api/test_items_api.py",
                "tests/repositories/test_item_repository.py",
            )
        if "summary" in task_lower or "aggregation" in task_lower:
            add(
                "app/domain/item_summary.py",
                "app/services/item_service.py",
                "app/repositories/item_repository.py",
                "tests/services/test_inventory_summary.py",
                "app/data/seed.py",
            )
        if "test" in task_lower:
            add("tests/test_utils.py", "tests/test_item_service.py", "tests/test_items_api.py")
            add("tests/api/test_items_api.py", "tests/repositories/test_item_repository.py", "tests/services/test_item_service.py")
            add("tests/conftest.py", "app/main.py")
        if "seed" in task_lower or "sample data" in task_lower or "existing item" in task_lower:
            add("app/data/seed.py")
        if quote_surface:
            add(
                "tests/conftest.py",
                "app/main.py",
                "app/api/routers/checkout.py",
                "app/domain/checkout_quote.py",
                "app/services/checkout_service.py",
                "app/services/pricing_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
                "app/repositories/catalog_repository.py",
                "app/data/seed.py",
                "tests/api/test_checkout_api.py",
                "tests/services/test_checkout_service.py",
                "tests/api/test_checkout_tiers_api.py",
                "tests/services/test_checkout_tier_service.py",
            )
        if "tiered" in task_lower or "gold" in task_lower or "silver" in task_lower or "platinum" in task_lower:
            add(
                "app/domain/checkout_quote.py",
                "app/services/pricing_service.py",
                "app/serializers/quote_serializer.py",
                "app/repositories/catalog_repository.py",
                "app/data/seed.py",
                "tests/conftest.py",
                "tests/api/test_checkout_api.py",
                "tests/services/test_checkout_service.py",
                "tests/api/test_checkout_tiers_api.py",
                "tests/services/test_checkout_tier_service.py",
            )
        order_detail_surface = has_order_detail_surface(task)
        order_audit_surface = has_order_audit_projection_surface(task)
        if order_detail_surface:
            add(
                "app/api/routers/orders.py",
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/audit_repository.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
                "app/repositories/order_repository.py",
                "tests/api/test_orders_api.py",
                "tests/services/test_order_service.py",
                "tests/integration/test_order_flow.py",
                "tests/integration/test_cancel_order_flow.py",
            )
        if "audit" in task_lower or "audit_event_count" in task_lower or "audit event" in task_lower:
            add(
                "app/services/audit_service.py",
                "app/repositories/audit_repository.py",
            )
            if order_detail_surface or order_audit_surface:
                add(
                    "app/services/order_service.py",
                    "app/serializers/order_serializer.py",
                    "app/schemas/order.py",
                    "tests/api/test_orders_api.py",
                    "tests/services/test_order_service.py",
                    "tests/integration/test_cancel_order_flow.py",
                )
        if "rollback" in task_lower or "persistence failure" in task_lower or "reservation" in task_lower:
            add(
                "app/services/checkout_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
                "tests/integration/test_order_flow.py",
                "tests/services/test_checkout_service.py",
            )
        if "cancel" in task_lower or "order lifecycle" in task_lower:
            add(
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
                "tests/integration/test_cancel_order_flow.py",
                "tests/services/test_order_service.py",
            )
        if "fulfillment" in task_lower or "eta" in task_lower or "region fallback" in task_lower or "warehouse region" in task_lower:
            add(
                "app/policies/fulfillment_policy.py",
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "tests/api/test_orders_api.py",
                "tests/services/test_order_service.py",
            )

        deduped: list[str] = []
        for path in candidates:
            if path not in deduped:
                deduped.append(path)
        return deduped
