from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from app.contract_snapshot import ContractSnapshotter
from app.task_parser import has_order_detail_surface, has_quote_surface


CONTEXT_MAP_PATH = "__repopilot_context_map__.md"


@dataclass(slots=True)
class ContextMap:
    response_contracts: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    failure_seams: dict[str, list[str]] = field(default_factory=dict)
    test_fixtures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def render(self) -> str:
        lines = [
            "# RepoPilot Generated Context Map",
            "",
            "Read-only context. Do not edit this pseudo-file in a patch.",
        ]
        if self.test_fixtures:
            lines.extend(["", "## Test Entry Points"])
            lines.append("Use existing pytest fixtures from tests/conftest.py: " + ", ".join(self.test_fixtures))
        if self.response_contracts:
            lines.extend(["", "## Response Contracts"])
            for name, contract in sorted(self.response_contracts.items()):
                schema_fields = ", ".join(contract.get("schema_fields", [])) or "<unknown>"
                serializer_keys = ", ".join(contract.get("serializer_keys", [])) or "<unknown>"
                lines.append(f"- {name}: schema_fields=[{schema_fields}], serializer_keys=[{serializer_keys}]")
        if self.failure_seams:
            lines.extend(["", "## Failure Seams"])
            for seam, targets in sorted(self.failure_seams.items()):
                target_text = ", ".join(targets) if targets else "<unknown target>"
                lines.append(f"- {seam} affects: {target_text}")
        if self.notes:
            lines.extend(["", "## Notes"])
            lines.extend(f"- {note}" for note in self.notes)
        return "\n".join(lines) + "\n"


class ContextMapBuilder:
    def build(self, repo_path: Path, task: str, repo_files: list[str]) -> ContextMap | None:
        task_lower = task.lower()
        context_map = ContextMap()
        if self._needs_test_entrypoints(task_lower):
            context_map.test_fixtures = self._pytest_fixtures(repo_path / "tests" / "conftest.py")
        if self._needs_quote_contract(task):
            quote_contract = self._response_contract(
                repo_path,
                schema_key="app/schemas/checkout.py:CheckoutQuoteResponse",
                serializer_key="app/serializers/quote_serializer.py:serialize_quote",
            )
            if quote_contract:
                context_map.response_contracts["quote"] = quote_contract
        if self._needs_order_contract(task):
            order_contract = self._response_contract(
                repo_path,
                schema_key="app/schemas/order.py:OrderResponse",
                serializer_key="app/serializers/order_serializer.py:serialize_order",
            )
            if order_contract:
                context_map.response_contracts["order_detail"] = order_contract
        if self._needs_failure_seams(task_lower):
            context_map.failure_seams = self._failure_seams(repo_path)
            if "cancel" in task_lower and "order" in task_lower:
                cancel_targets = {
                    target
                    for targets in context_map.failure_seams.values()
                    for target in targets
                }
                context_map.notes.append(
                    "set_fail_next_save is a submit_order/save_order seam; it does not trigger cancel_order/update_order failure."
                )
                if not any(
                    token in target
                    for target in cancel_targets
                    for token in ("update_order", "release_inventory")
                ):
                    context_map.notes.append(
                        "No repository failure seam currently targets cancel_order internals such as update_order or release_inventory."
                    )
                context_map.notes.append(
                    "If no cancel_order failure seam exists, test cancel success semantics and real app-code regressions instead of inventing hooks."
                )
                context_map.notes.append(
                    "For audit assertions, import app.services.audit_service.get_events or app.repositories.audit_repository.list_events explicitly; do not call bare list_events or invent new audit helpers."
                )
        if self._needs_order_contract(task) and (
            "audit" in task_lower or "audit_event_count" in task_lower or "audit_event_types" in task_lower
        ):
            context_map.notes.append(
                "Audit helper exports are fixed: app.services.audit_service.get_events and app.repositories.audit_repository.list_events exist; do not invent get_audit_events_for_order."
            )

        if not (context_map.response_contracts or context_map.failure_seams or context_map.test_fixtures or context_map.notes):
            return None
        return context_map

    @staticmethod
    def _needs_test_entrypoints(task_lower: str) -> bool:
        return "test" in task_lower or "api" in task_lower

    @staticmethod
    def _needs_quote_contract(task: str) -> bool:
        return has_quote_surface(task)

    @staticmethod
    def _needs_order_contract(task: str) -> bool:
        task_lower = task.lower()
        return has_order_detail_surface(task) or any(
            token in task_lower
            for token in (
                "cancel order",
                "cancel-order",
            )
        )

    @staticmethod
    def _needs_failure_seams(task_lower: str) -> bool:
        return any(token in task_lower for token in ("rollback", "persistence", "fail_next", "failure seam", "cancel order", "cancel-order"))

    @staticmethod
    def _response_contract(repo_path: Path, *, schema_key: str, serializer_key: str) -> dict[str, list[str]]:
        snapshot = ContractSnapshotter().capture(repo_path)
        schema_fields = sorted(snapshot.schema_fields.get(schema_key, set()))
        serializer_keys = sorted(snapshot.serializer_keys.get(serializer_key, set()))
        if not schema_fields and not serializer_keys:
            return {}
        return {
            "schema_fields": schema_fields,
            "serializer_keys": serializer_keys,
        }

    @staticmethod
    def _pytest_fixtures(path: Path) -> list[str]:
        if not path.exists():
            return []
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            return []
        fixtures: list[str] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if any(ContextMapBuilder._decorator_name(decorator) == "fixture" for decorator in node.decorator_list):
                fixtures.append(node.name)
        return fixtures

    @staticmethod
    def _failure_seams(repo_path: Path) -> dict[str, list[str]]:
        seams: dict[str, list[str]] = {}
        for path in sorted((repo_path / "app" / "repositories").glob("*.py")):
            rel_path = path.relative_to(repo_path).as_posix()
            source = ContextMapBuilder._read(path)
            if not source:
                continue
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            function_sources = {
                node.name: ast.get_source_segment(source, node) or ""
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            setter_flags = {
                function_name: sorted(ContextMapBuilder._fail_flags(function_source))
                for function_name, function_source in function_sources.items()
                if function_name.startswith("set_fail_next_")
            }
            for setter, flags in setter_flags.items():
                targets: list[str] = []
                for function_name, function_source in function_sources.items():
                    if (
                        function_name == setter
                        or function_name.startswith("set_fail_next_")
                        or function_name.startswith("reset_")
                    ):
                        continue
                    if any(flag in function_source for flag in flags):
                        targets.append(f"{rel_path}:{function_name}")
                seams[setter] = targets
        return seams

    @staticmethod
    def _fail_flags(source: str) -> set[str]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return set()
        flags: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id.startswith("_FAIL_NEXT_"):
                flags.add(node.id)
        return flags

    @staticmethod
    def _decorator_name(node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        if isinstance(node, ast.Call):
            return ContextMapBuilder._decorator_name(node.func)
        return ""

    @staticmethod
    def _read(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""
