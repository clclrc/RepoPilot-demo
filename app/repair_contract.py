from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.context_map import ContextMapBuilder
from app.contract_snapshot import ContractSnapshotter
from app.task_parser import (
    ORDER_DETAIL_REGION_ETA_TARGET_TEST_FILES,
    QUOTE_DEFAULT_BULK_TARGET_TEST_FILES,
    SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES,
    extract_relevant_files,
    has_order_detail_region_eta_surface,
    has_order_detail_surface,
    has_quote_default_bulk_surface,
    has_quote_surface,
    has_submit_order_rollback_surface,
)


REPAIR_CONTRACT_PATH = "__repopilot_repair_contract__.md"
QUOTE_PROJECTION_APP_PATHS = {
    "app/services/checkout_service.py",
    "app/serializers/quote_serializer.py",
    "app/schemas/checkout.py",
    "app/services/pricing_service.py",
    "app/domain/checkout_quote.py",
}
SUBMIT_ORDER_ROLLBACK_APP_PATHS = {
    "app/services/checkout_service.py",
    "app/repositories/inventory_repository.py",
    "app/repositories/order_repository.py",
}
ORDER_DETAIL_PROJECTION_APP_PATHS = {
    "app/services/order_service.py",
    "app/services/audit_service.py",
    "app/repositories/audit_repository.py",
    "app/serializers/order_serializer.py",
    "app/schemas/order.py",
    "app/policies/fulfillment_policy.py",
}
CANCEL_ORDER_FLOW_APP_PATHS = {
    "app/services/order_service.py",
    "app/services/audit_service.py",
    "app/repositories/inventory_repository.py",
    "app/repositories/order_repository.py",
    "app/repositories/audit_repository.py",
}
CLUSTER_REQUIRED_APP_PATHS = {
    "quote_projection": QUOTE_PROJECTION_APP_PATHS,
    "submit_order_rollback": SUBMIT_ORDER_ROLLBACK_APP_PATHS,
    "order_detail_projection": ORDER_DETAIL_PROJECTION_APP_PATHS,
    "cancel_order_flow": CANCEL_ORDER_FLOW_APP_PATHS,
}


@dataclass(slots=True)
class RepairContract:
    task_family: str = ""
    must_read_files: list[str] = field(default_factory=list)
    required_test_files: list[str] = field(default_factory=list)
    required_app_paths: list[str] = field(default_factory=list)
    first_patch_priorities: list[str] = field(default_factory=list)
    approved_helpers: list[str] = field(default_factory=list)
    valid_failure_seams: dict[str, list[str]] = field(default_factory=dict)
    invalid_failure_seams: list[str] = field(default_factory=list)
    allowed_new_test_shapes: list[str] = field(default_factory=list)
    forbidden_test_shapes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def render(self) -> str:
        lines = [
            "# RepoPilot Repair Contract",
            "",
            "Read-only deterministic contract. Do not edit this pseudo-file in a patch.",
        ]
        if self.task_family:
            lines.extend(["", "## Task Family", f"- {self.task_family}"])
        if self.must_read_files:
            lines.extend(["", "## Must Read Files"])
            lines.extend(f"- {path}" for path in self.must_read_files)
        if self.required_test_files:
            lines.extend(["", "## Required Target Test Files"])
            lines.extend(f"- {path}" for path in self.required_test_files)
        if self.required_app_paths:
            lines.extend(["", "## Required App Repair Paths"])
            lines.extend(f"- {path}" for path in self.required_app_paths)
        if self.first_patch_priorities:
            lines.extend(["", "## First Patch Priorities"])
            lines.extend(f"- {item}" for item in self.first_patch_priorities)
        if self.approved_helpers:
            lines.extend(["", "## Approved Helpers"])
            lines.extend(f"- {item}" for item in self.approved_helpers)
        if self.valid_failure_seams:
            lines.extend(["", "## Valid Failure Seams"])
            for seam, targets in sorted(self.valid_failure_seams.items()):
                target_text = ", ".join(targets) if targets else "<unknown target>"
                lines.append(f"- {seam}: {target_text}")
        if self.invalid_failure_seams:
            lines.extend(["", "## Invalid Failure Seams"])
            lines.extend(f"- {item}" for item in self.invalid_failure_seams)
        if self.allowed_new_test_shapes:
            lines.extend(["", "## Allowed New Test Shapes"])
            lines.extend(f"- {item}" for item in self.allowed_new_test_shapes)
        if self.forbidden_test_shapes:
            lines.extend(["", "## Forbidden Test Shapes"])
            lines.extend(f"- {item}" for item in self.forbidden_test_shapes)
        if self.notes:
            lines.extend(["", "## Notes"])
            lines.extend(f"- {item}" for item in self.notes)
        return "\n".join(lines) + "\n"


class RepairContractBuilder:
    def build(self, repo_path: Path, task: str, repo_files: list[str]) -> RepairContract | None:
        task_lower = task.lower()
        repo_file_set = set(repo_files)
        relevant_files = extract_relevant_files(task)
        contract = RepairContract()

        if "cancel" in task_lower and "order" in task_lower and "test_generation" in task_lower:
            self._build_cancel_order_contract(contract, repo_path, repo_file_set, relevant_files)
        elif has_submit_order_rollback_surface(task):
            self._build_submit_order_rollback_contract(contract, repo_path, repo_file_set, relevant_files)
        elif has_order_detail_region_eta_surface(task):
            self._build_order_detail_region_eta_contract(contract, repo_path, repo_file_set, relevant_files)
        elif has_quote_default_bulk_surface(task):
            self._build_quote_default_bulk_contract(contract, repo_path, repo_file_set, relevant_files)
        elif has_order_detail_surface(task):
            self._build_order_detail_contract(contract, repo_path, repo_file_set, relevant_files)
        elif has_quote_surface(task):
            self._build_quote_contract(contract, repo_path, repo_file_set, relevant_files)

        if not any(
            (
                contract.task_family,
                contract.must_read_files,
                contract.required_test_files,
                contract.required_app_paths,
                contract.first_patch_priorities,
                contract.approved_helpers,
                contract.valid_failure_seams,
                contract.invalid_failure_seams,
                contract.allowed_new_test_shapes,
                contract.forbidden_test_shapes,
                contract.notes,
            )
        ):
            return None
        return contract

    def _build_cancel_order_contract(
        self,
        contract: RepairContract,
        repo_path: Path,
        repo_files: set[str],
        relevant_files: list[str],
    ) -> None:
        relevant_file_set = set(relevant_files)
        includes_order_flow = "tests/integration/test_order_flow.py" in relevant_file_set
        includes_checkout_service_test = "tests/services/test_checkout_service.py" in relevant_file_set
        contract.task_family = "cancel_order.test_generation"
        must_read_candidates = [
            "tests/conftest.py",
            "tests/integration/test_cancel_order_flow.py",
            "tests/services/test_order_service.py",
            "app/services/order_service.py",
            "app/services/audit_service.py",
            "app/repositories/inventory_repository.py",
            "app/repositories/order_repository.py",
            "app/repositories/audit_repository.py",
            *relevant_files,
        ]
        if includes_order_flow:
            must_read_candidates.append("tests/integration/test_order_flow.py")
        if includes_order_flow or includes_checkout_service_test:
            must_read_candidates.extend(
                [
                    "tests/services/test_checkout_service.py",
                    "app/services/checkout_service.py",
                ]
            )
        contract.must_read_files = self._existing_paths(repo_files, must_read_candidates)
        contract.required_app_paths = self._existing_paths(
            repo_files,
            sorted(CANCEL_ORDER_FLOW_APP_PATHS),
        )
        contract.first_patch_priorities = [
            "Inspect the existing validation-command tests before adding any new cancel_order test cases.",
            "If tests/services/test_checkout_service.py is already part of the validation path, read it together with app/services/checkout_service.py before deciding whether the first patch should add tests or repair rollback behavior.",
            "If existing validation tests already expose quote, submit_order rollback, or order-detail app regressions, repair those app paths before adding duplicate cancel tests.",
            "If target test files are missing, create those exact files first and keep the patch focused on the requested entrypoints.",
            "Prefer pre-call vs post-call audit event assertions over manual audit reset scaffolding. For this cancel_order task family, do not add reset_audit_events setup; neighboring repository tests do not use that pattern.",
            "When cancel_order tests need audit assertions, import get_events from app.services.audit_service or list_events from app.repositories.audit_repository explicitly in the same file.",
            "When editing tests/integration/test_order_flow.py for this task family, preserve the existing submit_order rollback imports and test bodies. Append focused cancel_order coverage instead of rewriting submit_order tests such as test_submit_order_surfaces_persistence_failure or test_submit_order_does_not_append_order_on_persistence_failure.",
        ]
        if includes_order_flow and includes_checkout_service_test:
            contract.first_patch_priorities.extend(
                [
                    "If tests/integration/test_order_flow.py and tests/services/test_checkout_service.py are both in the validation path, treat that mixed scope as an integration/app-first signal. Read tests/integration/test_order_flow.py, tests/services/test_checkout_service.py, app/services/checkout_service.py, app/repositories/inventory_repository.py, and app/repositories/order_repository.py before extending tests/services/test_order_service.py.",
                    "In that mixed validation scope, keep tests/services/test_order_service.py on its existing order-detail and audit baseline in the first patch. Do not start by adding a new cancel_order preserve-state, restore-inventory, or extra audit variant there unless validation already proves the service file is the only remaining target.",
                ]
            )
        contract.approved_helpers = [
            "app.services.audit_service.get_events",
            "app.repositories.audit_repository.list_events",
        ]
        all_seams = ContextMapBuilder._failure_seams(repo_path)
        contract.valid_failure_seams = {
            seam: targets
            for seam, targets in all_seams.items()
            if any(
                token in target
                for target in targets
                for token in ("update_order", "release_inventory")
            )
        }
        contract.invalid_failure_seams = [
            "app.repositories.order_repository.set_fail_next_save only affects submit_order/save_order and must not be used as a cancel_order rollback seam."
        ]
        contract.allowed_new_test_shapes = [
            "Success-path cancel_order tests that assert inventory release, canceled status, and order_canceled audit events through existing service/integration entrypoints.",
            "Audit assertions that explicitly import get_events or list_events from an existing module.",
        ]
        contract.forbidden_test_shapes = [
            "cancel_order rollback/failure/preserve-state subcases without a real repository or service failure seam on update_order or release_inventory.",
            "Tests that raise a synthetic exception after cancel_order returns successfully.",
            "Tests that call bare list_events or invent a new audit helper.",
            "Tests that add reset_audit_events scaffolding for cancel_order coverage in this repository. Use before/after audit event assertions instead.",
            "Tests that call bare reset_audit_events without importing it from app.repositories.audit_repository.",
            "Edits to existing submit_order rollback tests or imports inside tests/integration/test_order_flow.py while adding cancel_order coverage.",
        ]
        if not contract.valid_failure_seams:
            contract.notes.append(
                "No valid cancel_order failure seam is currently present in the repository; prefer success semantics plus real app regressions."
            )

    def _build_submit_order_rollback_contract(
        self,
        contract: RepairContract,
        repo_path: Path,
        repo_files: set[str],
        relevant_files: list[str],
    ) -> None:
        contract.task_family = "submit_order.rollback_contract"
        contract.required_test_files = self._target_test_files(relevant_files)
        contract.must_read_files = self._existing_paths(
            repo_files,
            [
                "tests/conftest.py",
                "tests/integration/test_order_flow.py",
                "tests/services/test_checkout_service.py",
                "app/services/checkout_service.py",
                "app/repositories/inventory_repository.py",
                "app/repositories/order_repository.py",
                "app/schemas/checkout.py",
                "app/data/seed.py",
                *relevant_files,
            ],
        )
        contract.required_app_paths = self._existing_paths(
            repo_files,
            sorted(SUBMIT_ORDER_ROLLBACK_APP_PATHS),
        )
        contract.first_patch_priorities = [
            "If the task names both integration and service rollback target test files, create or update both of them in the same patch before returning app-only fixes.",
            "Mirror the existing rollback shape from tests/integration/test_order_flow.py, especially test_submit_order_surfaces_persistence_failure and test_submit_order_does_not_append_order_on_persistence_failure, before inventing a new sequence.",
            "Use the existing submit_order entrypoint directly for rollback tests; do not add repository-only shortcuts or alternate harnesses.",
            "Reuse the same core imports in both rollback target files when needed: get_inventory_by_sku, list_orders, set_fail_next_save, SubmitOrderRequest, and submit_order.",
            "Capture inventory and order-list state before the failure path, call set_fail_next_save(True), then call submit_order(payload).",
            "Assert that submit_order raises the persistence failure and that inventory availability plus order list return to the pre-call state.",
            "Keep quote serializer/schema/domain files frozen in the first patch for this task family unless validation shows a real quote failure outside the rollback-only scope.",
            "If those rollback tests expose an app bug, repair app/services/checkout_service.py so submit_order releases reserved inventory and avoids partial order persistence.",
        ]
        contract.approved_helpers = [
            "app.repositories.order_repository.set_fail_next_save",
            "app.repositories.order_repository.list_orders",
            "app.repositories.inventory_repository.get_inventory_by_sku",
        ]
        all_seams = ContextMapBuilder._failure_seams(repo_path)
        contract.valid_failure_seams = {
            seam: targets
            for seam, targets in all_seams.items()
            if any(
                token in target
                for target in targets
                for token in ("save_order", "submit_order")
            )
        }
        contract.invalid_failure_seams = [
            "Do not invent alternate persistence failure hooks such as set_fail_next_release; use app.repositories.order_repository.set_fail_next_save for submit_order rollback tests."
        ]
        contract.allowed_new_test_shapes = [
            "Integration and service rollback tests that call set_fail_next_save(True), then submit_order(payload), then assert inventory and order-list state are restored.",
            "Assertions that import list_orders and get_inventory_by_sku from existing repositories instead of inventing new helpers.",
        ]
        contract.forbidden_test_shapes = [
            "Rollback tests that manually call reserve_inventory before submit_order.",
            "Rollback tests that claim persistence failure semantics without calling set_fail_next_save(True).",
            "Patches that create or update only one of the required submit_order rollback target test files.",
            "Tests that bypass submit_order with repository-only shortcuts or custom mini harnesses when the repo already has service/integration entrypoints.",
            "Assertions that encode inventory drift or partial order append as the expected rollback behavior.",
        ]
        missing_target_tests = [
            path
            for path in SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES
            if path not in contract.required_test_files
        ]
        if missing_target_tests:
            contract.notes.append(
                "Preferred target rollback test files: " + ", ".join(SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES) + "."
            )
        contract.notes.append(
            "First-patch shape gate: settle rollback test structure first by following tests/integration/test_order_flow.py instead of inventing a reserve_inventory or save_order-based variant."
        )
        if not contract.valid_failure_seams:
            contract.notes.append(
                "No valid submit_order persistence failure seam was found in repository context; verify order_repository exports before inventing new hooks."
            )

    def _build_quote_contract(
        self,
        contract: RepairContract,
        repo_path: Path,
        repo_files: set[str],
        relevant_files: list[str],
    ) -> None:
        contract.task_family = "quote.contract"
        contract.must_read_files = self._existing_paths(
            repo_files,
            [
                "tests/conftest.py",
                "tests/api/test_checkout_api.py",
                "tests/services/test_checkout_service.py",
                "tests/api/test_checkout_tiers_api.py",
                "tests/services/test_checkout_tier_service.py",
                "app/services/checkout_service.py",
                "app/services/pricing_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
                "app/domain/checkout_quote.py",
                "app/data/seed.py",
                *relevant_files,
            ],
        )
        contract.required_app_paths = self._existing_paths(
            repo_files,
            sorted(QUOTE_PROJECTION_APP_PATHS),
        )
        snapshot = ContractSnapshotter().capture(repo_path)
        schema_fields = sorted(snapshot.schema_fields.get("app/schemas/checkout.py:CheckoutQuoteResponse", set()))
        serializer_keys = sorted(snapshot.serializer_keys.get("app/serializers/quote_serializer.py:serialize_quote", set()))
        contract.first_patch_priorities = [
            "Keep checkout_service output, serialize_quote, and CheckoutQuoteResponse aligned for any quote field you expose.",
            "If the task adds a new quote response field that existing checkout tests do not yet cover, extend both tests/api/test_checkout_api.py and tests/services/test_checkout_service.py in the same patch while preserving established shipping_fee and final_total assertions.",
            "Read existing checkout tests and seeded product fixtures before writing new tier expectations.",
            "Preserve the repository quote formula: final_total = subtotal - discount + shipping_fee.",
        ]
        if schema_fields or serializer_keys:
            contract.notes.append(
                "Established quote response contract: schema_fields="
                + ", ".join(schema_fields or ["<unknown>"])
                + "; serializer_keys="
                + ", ".join(serializer_keys or ["<unknown>"])
                + "."
            )
        contract.forbidden_test_shapes = [
            "Tier assertions that invent discount, shipping_fee, or final_total values without matching seeded prices and pricing_service rules.",
            "Tests that silently switch existing money fields from strings to numeric expectations.",
        ]

    def _build_quote_default_bulk_contract(
        self,
        contract: RepairContract,
        repo_path: Path,
        repo_files: set[str],
        relevant_files: list[str],
    ) -> None:
        contract.task_family = "quote.default_bulk_shipping_contract"
        contract.required_test_files = self._target_test_files(relevant_files)
        contract.must_read_files = self._existing_paths(
            repo_files,
            [
                "tests/conftest.py",
                "tests/api/test_checkout_api.py",
                "tests/services/test_checkout_service.py",
                "app/services/pricing_service.py",
                "app/services/checkout_service.py",
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
                "app/data/seed.py",
                "app/repositories/catalog_repository.py",
                *relevant_files,
            ],
        )
        contract.required_app_paths = self._existing_paths(
            repo_files,
            sorted(QUOTE_PROJECTION_APP_PATHS),
        )
        contract.first_patch_priorities = [
            "If the task names both quote default/bulk target test files, create or update both of them in the same patch before returning an app-only fix.",
            "Read tests/api/test_checkout_api.py, tests/services/test_checkout_service.py, app/services/pricing_service.py, and app/data/seed.py before writing new quote assertions.",
            "Keep the two cases distinct: default mouse quantity 1 stays on the default/standard tier with shipping_fee 8.00 and final_total 53.00.",
            "For the notebook silver quantity 3 case, include customer_tier='silver' in both the API request payload and CheckoutQuoteRequest service payload before computing discount or final_total.",
            "Use the existing quantity-based shipping rule from pricing_service: quantity 1 uses 8.00, while quantities greater than 2 use 12.00.",
            "Derive notebook silver quantity 3 final_total from seeded notebook subtotal 36.00, discount 1.80, and shipping_fee 12.00 -> final_total 46.20.",
            "If shipping_fee or final_total is missing from the response, update checkout_service, serialize_quote, and CheckoutQuoteResponse together before changing pricing constants or domain helper ownership.",
        ]
        contract.forbidden_test_shapes = [
            "Notebook quantity 3 assertions that apply silver discount math without setting customer_tier='silver' in the request payload.",
            "Default mouse quantity 1 tests that override customer_tier or assert a non-zero discount.",
            "Patches or tests that combine a default request payload with silver-discount expectations.",
            "Patches that create or update only one of the required quote default/bulk target test files.",
            "Tier assertions copied from another quote task without re-deriving subtotal, discount, shipping_fee, and final_total from seed data plus pricing_service rules.",
        ]
        missing_target_tests = [
            path
            for path in QUOTE_DEFAULT_BULK_TARGET_TEST_FILES
            if path not in contract.required_test_files
        ]
        if missing_target_tests:
            contract.notes.append(
                "Preferred target quote default/bulk test files: "
                + ", ".join(QUOTE_DEFAULT_BULK_TARGET_TEST_FILES)
                + "."
            )
        contract.notes.append(
            "First-patch shape gate: keep the default mouse request and the notebook silver request separate; do not combine a default payload with silver-discount expectations."
        )

    def _build_order_detail_contract(
        self,
        contract: RepairContract,
        repo_path: Path,
        repo_files: set[str],
        relevant_files: list[str],
    ) -> None:
        contract.task_family = "order_detail.projection"
        contract.required_test_files = self._target_test_files(relevant_files)
        contract.must_read_files = self._existing_paths(
            repo_files,
            [
                "tests/api/test_orders_api.py",
                "tests/services/test_order_service.py",
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/audit_repository.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
                "app/policies/fulfillment_policy.py",
                *relevant_files,
            ],
        )
        contract.required_app_paths = self._existing_paths(
            repo_files,
            sorted(ORDER_DETAIL_PROJECTION_APP_PATHS),
        )
        snapshot = ContractSnapshotter().capture(repo_path)
        schema_fields = sorted(snapshot.schema_fields.get("app/schemas/order.py:OrderResponse", set()))
        serializer_keys = sorted(snapshot.serializer_keys.get("app/serializers/order_serializer.py:serialize_order", set()))
        contract.first_patch_priorities = [
            "If the validation command names both API and service target test files, create or update all of them in the same patch before returning app-only fixes.",
            "Update get_order_detail, serialize_order, and OrderResponse together for missing order-detail fields.",
            "If fulfillment_eta_days fallback is wrong, patch app/policies/fulfillment_policy.py in the same repair chain.",
            "Use existing audit repository/service data as the source for audit_event_count and audit_event_types.",
        ]
        contract.approved_helpers = [
            "app.services.audit_service.get_events",
            "app.repositories.audit_repository.list_events",
        ]
        if schema_fields or serializer_keys:
            contract.notes.append(
                "Established order-detail response contract: schema_fields="
                + ", ".join(schema_fields or ["<unknown>"])
                + "; serializer_keys="
                + ", ".join(serializer_keys or ["<unknown>"])
                + "."
            )
        contract.forbidden_test_shapes = [
            "Patches that create or update only one target test file while omitting another API/service test file named by the validation command.",
            "Tests or app patches that invent audit helpers such as get_audit_events_for_order instead of using existing audit_service or audit_repository exports.",
            "Order-detail tests that assert quote or checkout fields such as subtotal, discount, shipping_fee, or final_total.",
            "Tests that patch only one layer when the missing field must flow through service, serializer, and schema.",
        ]

    def _build_order_detail_region_eta_contract(
        self,
        contract: RepairContract,
        repo_path: Path,
        repo_files: set[str],
        relevant_files: list[str],
    ) -> None:
        contract.task_family = "order_detail.region_eta_contract"
        contract.required_test_files = self._target_test_files(relevant_files)
        contract.must_read_files = self._existing_paths(
            repo_files,
            [
                "tests/conftest.py",
                "tests/api/test_orders_api.py",
                "tests/services/test_order_service.py",
                "app/data/seed.py",
                "app/services/order_service.py",
                "app/services/audit_service.py",
                "app/repositories/audit_repository.py",
                "app/serializers/order_serializer.py",
                "app/policies/fulfillment_policy.py",
                "app/schemas/order.py",
                *relevant_files,
            ],
        )
        contract.required_app_paths = self._existing_paths(
            repo_files,
            sorted(ORDER_DETAIL_PROJECTION_APP_PATHS),
        )
        snapshot = ContractSnapshotter().capture(repo_path)
        schema_fields = sorted(snapshot.schema_fields.get("app/schemas/order.py:OrderResponse", set()))
        serializer_keys = sorted(snapshot.serializer_keys.get("app/serializers/order_serializer.py:serialize_order", set()))
        contract.first_patch_priorities = [
            "If the task or validation command names both region/eta target test files, create or update both of them in the same patch before returning app-only fixes.",
            "Read tests/api/test_orders_api.py and tests/services/test_order_service.py before editing serialize_order or OrderResponse, and preserve the existing audit_event_count and audit_event_types contract while adding warehouse_region and fulfillment_eta_days.",
            "Use the existing order detail entrypoints directly: GET /orders/{order_id} and get_order_detail(order_id). Do not invent alternate fulfillment wrappers or helper imports.",
            "If warehouse_region is missing, update get_order_detail, serialize_order, and OrderResponse together. If fulfillment_eta_days fallback is still wrong, update app/policies/fulfillment_policy.py in the same patch.",
            "Read app/data/seed.py before adding region assertions and reuse the seeded north-region order 1002 instead of inventing new order ids or fixtures.",
            "Keep audit projection fields alive when touching order serializer/schema for this task family; do not drop audit_event_count or audit_event_types while repairing region/ETA behavior.",
        ]
        contract.approved_helpers = [
            "app.policies.fulfillment_policy.estimate_eta_days",
            "app.services.audit_service.get_events",
            "app.repositories.audit_repository.list_events",
        ]
        if schema_fields or serializer_keys:
            contract.notes.append(
                "Established order-detail response contract: schema_fields="
                + ", ".join(schema_fields or ["<unknown>"])
                + "; serializer_keys="
                + ", ".join(serializer_keys or ["<unknown>"])
                + "."
            )
        missing_target_tests = [
            path
            for path in ORDER_DETAIL_REGION_ETA_TARGET_TEST_FILES
            if path not in contract.required_test_files
        ]
        if missing_target_tests:
            contract.notes.append(
                "Preferred region/eta target test files: "
                + ", ".join(ORDER_DETAIL_REGION_ETA_TARGET_TEST_FILES)
                + "."
            )
        contract.notes.append(
            "First-patch shape gate: settle warehouse_region plus fulfillment_eta_days together without regressing the broader audit_event_count/audit_event_types order-detail projection."
        )
        contract.forbidden_test_shapes = [
            "Patches that create or update only one of the required region/eta target test files.",
            "Policy-only fixes that leave warehouse_region missing from serialize_order or OrderResponse.",
            "Tests or app patches that import nonexistent fulfillment helpers such as get_fulfillment_eta_days or get_order_fulfillment_eta.",
            "Schema or serializer rewrites that drop existing audit_event_count or audit_event_types fields while adding warehouse_region or fulfillment_eta_days.",
            "Order-detail tests that bypass the existing GET /orders/{order_id} or get_order_detail(order_id) entrypoints with ad-hoc wrappers or synthetic mini harnesses.",
        ]

    @staticmethod
    def _existing_paths(repo_files: set[str], candidates: list[str]) -> list[str]:
        deduped: list[str] = []
        for path in candidates:
            if path in repo_files and path not in deduped:
                deduped.append(path)
        return deduped

    @staticmethod
    def _target_test_files(relevant_files: list[str]) -> list[str]:
        deduped: list[str] = []
        for path in relevant_files:
            if path.startswith("tests/") and path.endswith(".py") and path not in deduped:
                deduped.append(path)
        return deduped


def required_app_paths_for_active_clusters(active_clusters: list[str]) -> set[str]:
    for cluster_id in active_clusters:
        paths = CLUSTER_REQUIRED_APP_PATHS.get(cluster_id)
        if paths:
            return set(paths)
    return set()
