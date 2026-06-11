from __future__ import annotations

import ast
from pathlib import Path

from app.context_map import ContextMapBuilder
from app.contract_snapshot import ContractSnapshotter
from app.task_parser import has_order_detail_surface


class RuntimeEvidenceBuilder:
    def collect(self, repo_path: Path, task: str, command_output: str, validation_feedback: str = "") -> list[str]:
        if not repo_path.exists():
            return []
        task_lower = task.lower()
        output_lower = command_output.lower()
        feedback_lower = validation_feedback.lower()
        evidence_lower = "\n".join([output_lower, feedback_lower])
        evidence: list[str] = []

        if any(
            token in evidence_lower
            for token in (
                "list_events",
                "get_events",
                "undefined names",
                "cannot import name",
                "audit_service",
                "audit_repository",
                "get_audit_events_for_order",
            )
        ):
            service_symbols = self._module_symbols(repo_path / "app" / "services" / "audit_service.py")
            repo_symbols = self._module_symbols(repo_path / "app" / "repositories" / "audit_repository.py")
            if service_symbols:
                evidence.append("audit_service exports: " + ", ".join(service_symbols))
            if repo_symbols:
                evidence.append("audit_repository exports: " + ", ".join(repo_symbols))

        if "cancel" in task_lower and "order" in task_lower and any(
            token in evidence_lower
            for token in (
                "rollback",
                "failure seam",
                "preserve_state",
                "preserves_state",
                "set_fail_next_save",
            )
        ):
            seams = ContextMapBuilder._failure_seams(repo_path)
            if seams:
                rendered = [
                    f"{name} -> {', '.join(targets) if targets else '<unknown target>'}"
                    for name, targets in sorted(seams.items())
                ]
                evidence.append("available failure seams: " + " | ".join(rendered))

        if has_order_detail_surface(task) and any(
            token in evidence_lower
            for token in (
                "audit_event_count",
                "audit_event_types",
                "warehouse_region",
                "fulfillment_eta_days",
            )
        ):
            snapshot = ContractSnapshotter().capture(repo_path)
            schema_fields = sorted(snapshot.schema_fields.get("app/schemas/order.py:OrderResponse", set()))
            serializer_keys = sorted(snapshot.serializer_keys.get("app/serializers/order_serializer.py:serialize_order", set()))
            if schema_fields:
                evidence.append("OrderResponse fields: " + ", ".join(schema_fields))
            if serializer_keys:
                evidence.append("serialize_order keys: " + ", ".join(serializer_keys))

        return evidence

    @staticmethod
    def _module_symbols(path: Path) -> list[str]:
        if not path.exists():
            return []
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, UnicodeDecodeError, SyntaxError):
            return []
        symbols: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.append(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    name = alias.asname or alias.name.split(".")[0]
                    if name not in symbols:
                        symbols.append(name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id not in symbols:
                        symbols.append(target.id)
        return symbols
