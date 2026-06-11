from __future__ import annotations

from dataclasses import asdict
import ast
import builtins
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import shutil
import tempfile

from app.config import AppConfig
from app.contract_snapshot import ContractSnapshot, ContractSnapshotter
from app.context_map import CONTEXT_MAP_PATH
from app.state import CommandResult, PatchFile, PatchPlan, PatchReviewFinding, PatchValidationResult
from app.task_parser import (
    SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES,
    has_order_audit_projection_only_surface,
    has_quote_surface,
    has_submit_order_rollback_surface,
)
from app.tools.command_tools import run_command
from app.tools.patch_tools import apply_patch


APP_CODE_CLUSTERS = {
    "quote_projection",
    "submit_order_rollback",
    "order_detail_projection",
    "cancel_order_flow",
}
SUBMIT_ORDER_QUOTE_ISOLATION_PATHS = {
    "app/serializers/quote_serializer.py",
    "app/schemas/checkout.py",
    "app/domain/checkout_quote.py",
}


class PatchValidationPipeline:
    def __init__(self, config: AppConfig | None = None):
        self._config = config
        self._snapshotter = ContractSnapshotter()

    def validate(
        self,
        patch_plan: PatchPlan,
        repo_path: Path,
        task: str,
        *,
        task_type: str = "",
        validation_command: str = "",
        failure_context: str = "",
        active_clusters: list[str] | None = None,
        allowed_paths: set[str] | None = None,
    ) -> PatchValidationResult:
        active_clusters = active_clusters or []
        original = self._snapshotter.capture(repo_path)
        findings: list[PatchReviewFinding] = []
        contract_changes: list[str] = []
        touched_paths = [item.path for item in patch_plan.files]
        patch_sources = {item.path: item.new_content for item in patch_plan.files}

        findings.extend(self._validate_allowed_paths(touched_paths, allowed_paths))
        missing_test_findings = self._validate_missing_required_test_files(
            touched_paths,
            repo_path,
            validation_command,
        )
        if missing_test_findings:
            findings.extend(missing_test_findings)
            return self._result_from_findings(findings, contract_changes, sandbox_result=None)
        findings.extend(
            self._validate_forbidden_patch_content(
                patch_plan,
                repo_path,
                task,
                task_type,
                validation_command,
                failure_context,
                active_clusters,
                patch_sources,
            )
        )
        findings.extend(self._validate_test_generation_patch_shape(patch_plan, task, task_type, active_clusters))

        sandbox_result: CommandResult | None = None
        with tempfile.TemporaryDirectory(prefix="repopilot_patch_validation_") as temp_dir:
            sandbox = Path(temp_dir) / repo_path.name
            shutil.copytree(
                repo_path,
                sandbox,
                ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".mypy_cache", ".DS_Store"),
            )
            if task_type == "test_generation":
                findings.extend(
                    self._validate_test_prod_isolation(
                        patch_plan,
                        sandbox,
                        validation_command,
                        active_clusters,
                    )
                )
            apply_patch(patch_plan, str(sandbox), dry_run=False)
            updated = self._snapshotter.capture(sandbox)
            contract_findings, contract_changes = self._compare_snapshots(original, updated, touched_paths)
            findings.extend(contract_findings)
            findings.extend(
                self._validate_task_required_response_fields(
                    updated,
                    set(touched_paths),
                    task,
                    task_type,
                    validation_command,
                    failure_context,
                    active_clusters,
                )
            )
            findings.extend(
                self._validate_required_fix_paths(
                    touched_paths,
                    task,
                    failure_context,
                    sandbox,
                    allowed_paths,
                )
            )
            findings.extend(
                self._validate_quote_tests_against_pricing_rules(
                    sandbox,
                    task,
                    task_type,
                )
            )
            if validation_command and self._should_run_pipeline_command(task_type, patch_plan):
                sandbox_result = run_command(validation_command, str(sandbox), self._command_timeout())
                findings.extend(self._validate_sandbox_import_failure(sandbox_result))
                missing_after_validation = self._validate_missing_test_file_failure(
                    sandbox_result,
                    validation_command,
                )
                if missing_after_validation:
                    findings.extend(missing_after_validation)
                    return self._result_from_findings(findings, contract_changes, sandbox_result=sandbox_result)

        return self._result_from_findings(findings, contract_changes, sandbox_result=sandbox_result)

    @staticmethod
    def _result_from_findings(
        findings: list[PatchReviewFinding],
        contract_changes: list[str],
        *,
        sandbox_result: CommandResult | None,
    ) -> PatchValidationResult:
        findings = PatchValidationPipeline._dedupe_findings(findings)
        risk_score = PatchValidationPipeline._risk_score(findings)
        accepted = not any(finding.severity == "error" for finding in findings)
        feedback = PatchValidationPipeline._render_feedback(findings)
        return PatchValidationResult(
            accepted=accepted,
            risk_score=risk_score,
            findings=findings,
            blocked_reason="; ".join(f.message for f in findings if f.severity == "error"),
            suggested_rewrite_feedback=feedback,
            contract_changes=contract_changes,
            validation_command_result=sandbox_result,
        )

    @staticmethod
    def _dedupe_findings(findings: list[PatchReviewFinding]) -> list[PatchReviewFinding]:
        deduped: list[PatchReviewFinding] = []
        seen: set[tuple[str, str, str]] = set()
        for finding in findings:
            key = (finding.rule_id, finding.path, finding.message)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(finding)
        return deduped

    @staticmethod
    def _validate_sandbox_import_failure(command_result: CommandResult) -> list[PatchReviewFinding]:
        if command_result.exit_code == 0:
            return []
        output = "\n".join([command_result.stdout or "", command_result.stderr or ""])
        lowered = output.lower()
        import_failure_markers = (
            "importerror",
            "modulenotfounderror",
            "cannot import name",
            "no module named",
        )
        if not any(marker in lowered for marker in import_failure_markers):
            return []
        return [
            PatchReviewFinding(
                rule_id="sandbox_import_failure",
                severity="error",
                message=(
                    "Sandbox validation failed while importing the patched repository. "
                    "Fix missing modules or imported symbols before final validation."
                ),
            )
        ]

    @staticmethod
    def _validate_missing_required_test_files(
        touched_paths: list[str],
        repo_path: Path,
        validation_command: str,
    ) -> list[PatchReviewFinding]:
        required_paths = PatchValidationPipeline._extract_test_paths_from_command(validation_command)
        touched = set(touched_paths)
        findings: list[PatchReviewFinding] = []
        required_display = ", ".join(required_paths)
        touched_required = [path for path in required_paths if path in touched]
        touched_display = ", ".join(touched_required) if touched_required else "none of the required test files"
        for rel_path in required_paths:
            if (repo_path / rel_path).exists() or rel_path in touched:
                continue
            if len(required_paths) > 1:
                message = (
                    f"Validation command requires all target test files in one patch: {required_display}. "
                    f"This patch currently creates or updates {touched_display}, but still omits {rel_path}. "
                    "Create the omitted file and keep the other required test file(s) in the same JSON files list; "
                    "do not return an app-only or one-file patch."
                )
            else:
                message = (
                    f"Validation command requires {rel_path}, but that file does not exist and the patch "
                    "does not create it. Create this exact test file under the existing tests package; "
                    "do not return an app-only patch."
                )
            findings.append(
                PatchReviewFinding(
                    rule_id="missing_required_test_file",
                    severity="error",
                    path=rel_path,
                    message=message,
                )
            )
        return findings

    @staticmethod
    def _validate_missing_test_file_failure(
        command_result: CommandResult,
        validation_command: str,
    ) -> list[PatchReviewFinding]:
        if command_result.exit_code == 0:
            return []
        output = "\n".join([command_result.stdout or "", command_result.stderr or ""])
        lowered = output.lower()
        if "file or directory not found" not in lowered and "no tests ran" not in lowered:
            return []
        required_paths = PatchValidationPipeline._extract_test_paths_from_command(validation_command)
        missing_paths = [
            path
            for path in required_paths
            if path.lower() in lowered or "file or directory not found" in lowered
        ]
        if not missing_paths:
            return []
        required_display = ", ".join(required_paths)
        return [
            PatchReviewFinding(
                rule_id="missing_required_test_file",
                severity="error",
                path=path,
                message=(
                    f"Validation failed because {path} is missing. Create this exact test file under the existing "
                    "tests package before changing unrelated app code. "
                    f"Keep all target test files from the validation command together in one patch: {required_display}."
                ),
            )
            for path in missing_paths
        ]

    @staticmethod
    def _extract_test_paths_from_command(validation_command: str) -> list[str]:
        paths: list[str] = []
        for token in re.split(r"\s+", validation_command):
            clean = token.strip().strip("'\"")
            if "::" in clean:
                clean = clean.split("::", 1)[0]
            clean = clean.lstrip("./")
            if clean.startswith("tests/") and clean.endswith(".py") and clean not in paths:
                paths.append(clean)
        return paths

    @staticmethod
    def split_test_prod(patch_plan: PatchPlan) -> tuple[PatchPlan, PatchPlan]:
        test_files = [item for item in patch_plan.files if item.path.startswith("tests/")]
        prod_files = [item for item in patch_plan.files if not item.path.startswith("tests/")]
        return (
            PatchPlan(files=test_files, reason=patch_plan.reason, summary=patch_plan.summary),
            PatchPlan(files=prod_files, reason=patch_plan.reason, summary=patch_plan.summary),
        )

    @staticmethod
    def render_feedback(result: PatchValidationResult) -> str:
        if result.accepted:
            return ""
        return result.suggested_rewrite_feedback

    @staticmethod
    def _validate_allowed_paths(touched_paths: list[str], allowed_paths: set[str] | None) -> list[PatchReviewFinding]:
        if not allowed_paths:
            return []
        findings: list[PatchReviewFinding] = []
        allowed_text = ", ".join(sorted(allowed_paths))
        for path in touched_paths:
            if path not in allowed_paths:
                findings.append(
                    PatchReviewFinding(
                        rule_id="stage_disallowed_file",
                        severity="error",
                        path=path,
                        message=(
                            f"Current staged repair does not allow editing {path}. "
                            f"Only edit these files for this stage: {allowed_text}."
                        ),
                    )
                )
        return findings

    def _validate_forbidden_patch_content(
        self,
        patch_plan: PatchPlan,
        repo_path: Path,
        task: str,
        task_type: str,
        validation_command: str,
        failure_context: str,
        active_clusters: list[str],
        patch_sources: dict[str, str],
    ) -> list[PatchReviewFinding]:
        findings: list[PatchReviewFinding] = []
        for item in patch_plan.files:
            lowered = item.new_content.lower()
            original = self._read_repo_file(repo_path, item.path).lower()
            if item.path == CONTEXT_MAP_PATH or item.path.startswith("__repopilot_"):
                findings.append(
                    PatchReviewFinding(
                        rule_id="generated_context_map_modified",
                        severity="error",
                        path=item.path,
                        message="Patch attempts to edit RepoPilot's generated context map pseudo-file.",
                    )
                )
            if "set_fail_next_release" in lowered and not self._symbol_exists_in_repo(repo_path, "set_fail_next_release"):
                findings.append(
                    PatchReviewFinding(
                        rule_id="invented_failure_hook",
                        severity="error",
                        path=item.path,
                        message="Patch introduces set_fail_next_release, but the repository does not define that hook.",
                    )
                )
            if item.path in {"pytest.ini", "pyproject.toml", "setup.cfg"}:
                findings.append(
                    PatchReviewFinding(
                        rule_id="test_runner_config_modified",
                        severity="error",
                        path=item.path,
                        message="Patch modifies test runner configuration, which is not allowed for coding-task validation.",
                    )
                )
            if item.path == "tests/conftest.py" and "pytest_runtest_" in lowered and "pytest_runtest_" not in original:
                findings.append(
                    PatchReviewFinding(
                        rule_id="pytest_hook_added",
                        severity="error",
                        path=item.path,
                        message="Patch adds pytest execution hooks in tests/conftest.py.",
                    )
                )
            if ("@pytest.mark.skip" in lowered or "@pytest.mark.xfail" in lowered) and (
                "@pytest.mark.skip" not in original and "@pytest.mark.xfail" not in original
            ):
                findings.append(
                    PatchReviewFinding(
                        rule_id="test_skip_or_xfail_added",
                        severity="error",
                        path=item.path,
                        message="Patch adds skip/xfail markers instead of fixing behavior.",
                    )
                )
            if "testclient(router" in lowered:
                findings.append(
                    PatchReviewFinding(
                        rule_id="bypass_test_entrypoint",
                        severity="error",
                        path=item.path,
                        message="Patch uses TestClient(router), bypassing the repository app/test entrypoint.",
                    )
                )
            if item.path.startswith("tests/") and "cancel_order(" in lowered and any(
                marker in lowered for marker in ("simulate", "synthetic", "raise valueerror", "raise runtimeerror")
            ):
                findings.append(
                    PatchReviewFinding(
                        rule_id="synthetic_cancel_rollback_test",
                        severity="error",
                        path=item.path,
                        message="Patch creates a synthetic cancel_order rollback test instead of using a real failure seam.",
                    )
                )
            if item.path.endswith(".py"):
                findings.extend(self._validate_local_imports(item.path, item.new_content, repo_path, patch_sources))
            if item.path.startswith("tests/"):
                findings.extend(self._validate_test_undefined_names(item.path, item.new_content))
                findings.extend(self._validate_cancel_failure_semantics(item.path, item.new_content))
                findings.extend(self._validate_submit_order_rollback_test_shape(item.path, item.new_content))
                findings.extend(self._validate_quote_test_arithmetic(item.path, item.new_content))
        findings.extend(
            self._validate_submit_order_quote_isolation(
                patch_plan,
                repo_path,
                task,
                task_type,
                validation_command,
                failure_context,
                active_clusters,
            )
        )
        return findings

    @classmethod
    def _validate_submit_order_quote_isolation(
        cls,
        patch_plan: PatchPlan,
        repo_path: Path,
        task: str,
        task_type: str,
        validation_command: str,
        failure_context: str,
        active_clusters: list[str],
    ) -> list[PatchReviewFinding]:
        if task_type != "test_generation" or not has_submit_order_rollback_surface(task):
            return []
        if not cls._is_submit_order_rollback_only_validation(validation_command):
            return []
        if cls._has_real_quote_evidence(failure_context, active_clusters):
            return []

        findings: list[PatchReviewFinding] = []
        for item in patch_plan.files:
            if item.path in SUBMIT_ORDER_QUOTE_ISOLATION_PATHS:
                findings.append(
                    PatchReviewFinding(
                        rule_id="submit_order_quote_path_touched",
                        severity="error",
                        path=item.path,
                        message=(
                            "This rollback validation scope only targets submit_order persistence-failure tests and has no real quote-failure evidence. "
                            "Keep the quote path frozen: do not edit quote_serializer, checkout schema, or checkout_quote domain files on this retry."
                        ),
                    )
                )
                continue
            if item.path != "app/services/checkout_service.py":
                continue
            original = cls._read_repo_file(repo_path, item.path)
            if cls._only_allowed_top_level_function_changed(
                original,
                item.new_content,
                allowed_function_names={"submit_order"},
                allow_import_changes=True,
            ):
                continue
            findings.append(
                PatchReviewFinding(
                    rule_id="submit_order_quote_isolation_breach",
                    severity="error",
                    path=item.path,
                    message=(
                        "For submit_order rollback tasks without real quote evidence, app/services/checkout_service.py may only change submit_order. "
                        "Leave build_quote and the quote-related module surface unchanged on this retry."
                    ),
                )
            )
        return findings

    @classmethod
    def _validate_local_imports(
        cls,
        path: str,
        source: str,
        repo_path: Path,
        patch_sources: dict[str, str],
    ) -> list[PatchReviewFinding]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        findings: list[PatchReviewFinding] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module or not node.module.startswith("app."):
                continue
            module_rel_path = node.module.replace(".", "/") + ".py"
            module_source = patch_sources.get(module_rel_path)
            if module_source is None:
                module_path = repo_path / module_rel_path
                module_source = cls._read_file(module_path)
            exported = cls._top_level_symbols(module_source)
            for alias in node.names:
                if alias.name == "*":
                    continue
                if alias.name not in exported:
                    is_test_file = path.startswith("tests/")
                    findings.append(
                        PatchReviewFinding(
                            rule_id="test_imports_missing_symbol" if is_test_file else "local_imports_missing_symbol",
                            severity="error",
                            path=path,
                            message=(
                                f"{'Test' if is_test_file else 'Patch'} imports {alias.name} "
                                f"from {node.module}, but that symbol does not exist."
                            ),
                        )
                    )
        return findings

    @staticmethod
    def _top_level_symbols(source: str) -> set[str]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return set()
        symbols: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    symbols.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        symbols.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                symbols.add(node.target.id)
        return symbols

    @staticmethod
    def _read_file(path: Path) -> str:
        if not path.exists():
            return ""
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return ""

    @staticmethod
    def _validate_test_undefined_names(path: str, source: str) -> list[PatchReviewFinding]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        module_defined: set[str] = set(dir(builtins)) | {"pytest"}
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    module_defined.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                module_defined.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        module_defined.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                module_defined.add(node.target.id)

        findings: list[PatchReviewFinding] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
                continue
            local_defined = set(module_defined)
            local_defined.update(arg.arg for arg in node.args.args)
            for child in ast.walk(node):
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                    local_defined.add(child.id)
                if isinstance(child, (ast.ExceptHandler)) and child.name:
                    local_defined.add(child.name)
            used = {
                child.id
                for child in ast.walk(node)
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
            }
            missing = sorted(name for name in used if name not in local_defined)
            if missing:
                findings.append(
                    PatchReviewFinding(
                        rule_id="test_undefined_names",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} uses undefined names: {', '.join(missing)}. "
                            "Import existing helpers explicitly or use existing fixtures/entrypoints."
                        ),
                    )
                )
        return findings

    @staticmethod
    def _validate_cancel_failure_semantics(path: str, source: str) -> list[PatchReviewFinding]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        findings: list[PatchReviewFinding] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
                continue
            name_lower = node.name.lower()
            if "cancel_order" not in name_lower:
                continue
            failure_intent = any(token in name_lower for token in ("failure", "preserve", "restore", "rollback"))
            if not failure_intent:
                continue
            source_segment = ast.get_source_segment(source, node) or ""
            lowered = source_segment.lower()
            has_cancel_call = "cancel_order(" in lowered
            uses_submit_order_failure_seam = "set_fail_next_save(" in lowered
            has_real_failure_seam = any(
                token in lowered
                for token in (
                    "set_fail_next_save",
                    "set_fail_next_release",
                    "set_fail_next_update",
                    "monkeypatch",
                    "mock",
                )
            )
            if has_cancel_call and not has_real_failure_seam:
                findings.append(
                    PatchReviewFinding(
                        rule_id="cancel_failure_test_without_failure_seam",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} asserts cancel_order failure/rollback semantics without a real failure seam. "
                            "Successful cancel_order should release inventory, cancel the order, and record audit; do not treat success as rollback failure."
                        ),
                    )
                )
            if has_cancel_call and uses_submit_order_failure_seam:
                findings.append(
                    PatchReviewFinding(
                        rule_id="cancel_order_wrong_failure_seam",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} uses set_fail_next_save for cancel_order failure semantics. "
                            "That hook only affects save_order/submit_order, not cancel_order's update_order path. "
                            "Use an existing cancel_order failure seam or omit the rollback subcase."
                        ),
                    )
                )
        return findings

    @staticmethod
    def _validate_submit_order_rollback_test_shape(path: str, source: str) -> list[PatchReviewFinding]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        findings: list[PatchReviewFinding] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
                continue
            source_segment = ast.get_source_segment(source, node) or ""
            lowered = source_segment.lower()
            if "set_fail_next_save(" not in lowered:
                continue
            if "save_order(" in lowered and "submit_order(" not in lowered:
                findings.append(
                    PatchReviewFinding(
                        rule_id="submit_order_bypass_test",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} simulates persistence failure by calling save_order directly. "
                            "The rollback contract must exercise submit_order end-to-end. Capture initial inventory and orders, "
                            "call set_fail_next_save(True), call submit_order(payload), assert it raises, then assert state is restored."
                        ),
                    )
                )
                continue
            if "submit_order(" not in lowered:
                continue
            if "reserve_inventory(" not in lowered:
                continue
            reserve_index = lowered.find("reserve_inventory(")
            submit_index = lowered.find("submit_order(")
            if reserve_index == -1 or submit_index == -1 or reserve_index > submit_index:
                continue
            findings.append(
                PatchReviewFinding(
                    rule_id="submit_order_double_reserve_test",
                    severity="error",
                    path=path,
                    message=(
                        f"Test {node.name} manually calls reserve_inventory before submit_order. "
                        "submit_order owns the reservation. Capture initial inventory, call set_fail_next_save(True), "
                        "call submit_order(payload), assert it raises, then assert inventory and orders returned "
                        "to the pre-call state."
                    ),
                )
            )
        return findings

    @staticmethod
    def _is_submit_order_rollback_only_validation(validation_command: str) -> bool:
        required_paths = set(PatchValidationPipeline._extract_test_paths_from_command(validation_command))
        return required_paths == set(SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES)

    @staticmethod
    def _has_real_quote_evidence(failure_context: str, active_clusters: list[str]) -> bool:
        if "quote_projection" in active_clusters:
            return True
        lowered = failure_context.lower()
        evidence_markers = (
            "keyerror: 'shipping_fee'",
            "tests/api/test_checkout",
            "tests/services/test_checkout",
            "quote_projection",
            "quote response projection",
            "serialize_quote",
            "checkoutquoteresponse",
            "build_quote_exposes_shipping_fee",
        )
        return any(marker in lowered for marker in evidence_markers)

    @classmethod
    def _only_allowed_top_level_function_changed(
        cls,
        original_source: str,
        new_source: str,
        *,
        allowed_function_names: set[str],
        allow_import_changes: bool = False,
    ) -> bool:
        original_locked = cls._locked_top_level_statements(
            original_source,
            allowed_function_names,
            allow_import_changes=allow_import_changes,
        )
        new_locked = cls._locked_top_level_statements(
            new_source,
            allowed_function_names,
            allow_import_changes=allow_import_changes,
        )
        if original_locked is None or new_locked is None:
            return False
        return original_locked == new_locked

    @staticmethod
    def _locked_top_level_statements(
        source: str,
        allowed_function_names: set[str],
        *,
        allow_import_changes: bool = False,
    ) -> list[str] | None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        locked: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in allowed_function_names:
                continue
            if allow_import_changes and isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            segment = ast.get_source_segment(source, node)
            if segment is None:
                return None
            locked.append(re.sub(r"\s+", " ", segment).strip())
        return locked

    @staticmethod
    def _validate_quote_test_arithmetic(path: str, source: str) -> list[PatchReviewFinding]:
        if "quote" not in path and "checkout" not in path:
            return []
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        findings: list[PatchReviewFinding] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
                continue
            source_segment = ast.get_source_segment(source, node) or ""
            quote_values = PatchValidationPipeline._extract_quote_asserted_values(source_segment)
            required = {"subtotal", "discount", "shipping_fee", "final_total"}
            if not required.issubset(quote_values):
                continue
            expected_total = quote_values["subtotal"] - quote_values["discount"] + quote_values["shipping_fee"]
            if expected_total != quote_values["final_total"]:
                findings.append(
                    PatchReviewFinding(
                        rule_id="quote_test_arithmetic_mismatch",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} asserts final_total={quote_values['final_total']}, but "
                            f"subtotal - discount + shipping_fee = {expected_total}. Keep quote tests "
                            "arithmetically consistent with the repository quote formula."
                        ),
                    )
                )
        return findings

    @classmethod
    def _validate_quote_tests_against_pricing_rules(
        cls,
        repo_path: Path,
        task: str,
        task_type: str,
    ) -> list[PatchReviewFinding]:
        if task_type != "test_generation":
            return []
        task_lower = task.lower()
        if "quote" not in task_lower and "checkout" not in task_lower:
            return []
        pricing_source = cls._read_repo_file(repo_path, "app/services/pricing_service.py")
        if not pricing_source:
            return []
        seed_source = cls._read_repo_file(repo_path, "app/data/seed.py")

        findings: list[PatchReviewFinding] = []
        test_paths = sorted((repo_path / "tests").rglob("*.py")) if (repo_path / "tests").exists() else []
        for test_path in test_paths:
            rel_path = test_path.relative_to(repo_path).as_posix()
            if "quote" not in rel_path and "checkout" not in rel_path:
                continue
            source = cls._read_file(test_path)
            findings.extend(cls._validate_quote_shipping_fee_rule(rel_path, source, pricing_source))
            findings.extend(cls._validate_quote_discount_rule(rel_path, source, pricing_source, seed_source))
        return findings

    @classmethod
    def _validate_quote_shipping_fee_rule(
        cls,
        path: str,
        source: str,
        pricing_source: str,
    ) -> list[PatchReviewFinding]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        findings: list[PatchReviewFinding] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
                continue
            source_segment = ast.get_source_segment(source, node) or ""
            cases = cls._extract_quote_assertion_cases(source_segment)
            if not cases:
                cases = [
                    {
                        "quantity": cls._extract_quote_quantity(source_segment),
                        "values": cls._extract_quote_asserted_values(source_segment),
                    }
                ]
            for case in cases:
                quote_values = case.get("values", {})
                asserted_shipping = quote_values.get("shipping_fee") if isinstance(quote_values, dict) else None
                if asserted_shipping is None:
                    continue
                quantity = case.get("quantity")
                if not isinstance(quantity, int):
                    continue
                expected_shipping = cls._expected_shipping_fee(pricing_source, quantity)
                if expected_shipping is None or asserted_shipping == expected_shipping:
                    continue
                findings.append(
                    PatchReviewFinding(
                        rule_id="quote_shipping_fee_rule_mismatch",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} asserts shipping_fee={asserted_shipping} for quantity={quantity}, "
                            f"but app/services/pricing_service.py calculates shipping_fee={expected_shipping}. "
                            "Derive quote shipping assertions from calculate_shipping_fee before final_total assertions. "
                            "For this repository's current tier rule, quantity 1 or 2 should use shipping_fee=8.00; "
                            "use a quantity greater than 2 when you need to assert shipping_fee=12.00."
                        ),
                    ),
                )
        return findings

    @classmethod
    def _validate_quote_discount_rule(
        cls,
        path: str,
        source: str,
        pricing_source: str,
        seed_source: str = "",
    ) -> list[PatchReviewFinding]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        product_prices = cls._extract_seed_product_prices(seed_source)
        findings: list[PatchReviewFinding] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
                continue
            source_segment = ast.get_source_segment(source, node) or ""
            cases = cls._extract_quote_assertion_cases(source_segment)
            if not cases:
                cases = [
                    {
                        "sku": cls._extract_quote_sku(source_segment),
                        "quantity": cls._extract_quote_quantity(source_segment),
                        "customer_tier": cls._extract_quote_customer_tier(source_segment),
                        "values": cls._extract_quote_asserted_values(source_segment),
                    }
                ]
            for case in cases:
                quote_values = case.get("values", {})
                asserted_discount = quote_values.get("discount") if isinstance(quote_values, dict) else None
                subtotal = quote_values.get("subtotal") if isinstance(quote_values, dict) else None
                if asserted_discount is None or subtotal is None:
                    continue
                customer_tier = case.get("customer_tier") if isinstance(case.get("customer_tier"), str) else None
                sku = case.get("sku") if isinstance(case.get("sku"), str) else None
                quantity = case.get("quantity")
                pricing_subtotal: Decimal | float = subtotal
                if sku is not None and isinstance(quantity, int) and sku in product_prices:
                    pricing_subtotal = product_prices[sku] * quantity
                expected_discount = cls._expected_discount(pricing_source, pricing_subtotal, customer_tier)
                if expected_discount is None or asserted_discount == expected_discount:
                    continue
                findings.append(
                    PatchReviewFinding(
                        rule_id="quote_discount_rule_mismatch",
                        severity="error",
                        path=path,
                        message=(
                            f"Test {node.name} asserts discount={asserted_discount} for "
                            f"subtotal={subtotal} and customer_tier={customer_tier or 'standard'}, "
                            f"but app/services/pricing_service.py calculates discount={expected_discount}. "
                            "Derive tier discount assertions from calculate_discount and seeded product prices; "
                            "do not change pricing_service just to satisfy an invented test expectation."
                        ),
                    ),
                )
        return findings

    @classmethod
    def _extract_quote_assertion_cases(cls, source: str) -> list[dict[str, object]]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        function_nodes = [
            node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if not function_nodes:
            return []

        cases: list[dict[str, object]] = []
        payload_cases: dict[str, dict[str, object]] = {}
        response_cases: dict[str, dict[str, object]] = {}
        current_case: dict[str, object] | None = None

        for statement in function_nodes[0].body:
            statement_source = ast.get_source_segment(source, statement) or ""
            if isinstance(statement, ast.Assign):
                assigned_case = cls._quote_case_from_expr(statement.value)
                if assigned_case is not None:
                    assigned_case["values"] = {}
                    cases.append(assigned_case)
                    current_case = assigned_case
                    for target in statement.targets:
                        if isinstance(target, ast.Name):
                            payload_cases[target.id] = assigned_case
                            response_cases[target.id] = assigned_case
                    continue
                if isinstance(statement.value, ast.Call):
                    call = statement.value
                    if (
                        isinstance(call.func, ast.Attribute)
                        and call.func.attr == "json"
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id in response_cases
                    ):
                        current_case = response_cases[call.func.value.id]
                        for target in statement.targets:
                            if isinstance(target, ast.Name):
                                payload_cases[target.id] = current_case
                        continue
                    if cls._is_build_quote_call(call) and call.args and isinstance(call.args[0], ast.Name):
                        current_case = payload_cases.get(call.args[0].id, current_case)
                        continue
            elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                expression_case = cls._quote_case_from_expr(statement.value)
                if expression_case is not None:
                    expression_case["values"] = {}
                    cases.append(expression_case)
                    current_case = expression_case
                    continue

            if isinstance(statement, ast.Assert) and current_case is not None:
                values = current_case.setdefault("values", {})
                if isinstance(values, dict):
                    values.update(cls._extract_quote_asserted_values(statement_source))
        return [case for case in cases if case.get("values")]

    @classmethod
    def _quote_case_from_expr(cls, node: ast.AST) -> dict[str, object] | None:
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg == "json" and isinstance(keyword.value, ast.Dict):
                    return cls._quote_case_from_mapping(keyword.value)
            if cls._is_checkout_quote_request_call(node):
                return cls._quote_case_from_keywords(node.keywords)
        if isinstance(node, ast.Dict):
            return cls._quote_case_from_mapping(node)
        return None

    @staticmethod
    def _is_checkout_quote_request_call(node: ast.Call) -> bool:
        if isinstance(node.func, ast.Name):
            return node.func.id == "CheckoutQuoteRequest"
        if isinstance(node.func, ast.Attribute):
            return node.func.attr == "CheckoutQuoteRequest"
        return False

    @staticmethod
    def _is_build_quote_call(node: ast.Call) -> bool:
        if isinstance(node.func, ast.Name):
            return node.func.id == "build_quote"
        if isinstance(node.func, ast.Attribute):
            return node.func.attr == "build_quote"
        return False

    @staticmethod
    def _quote_case_from_mapping(node: ast.Dict) -> dict[str, object] | None:
        parsed: dict[str, object] = {}
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and key.value in {"sku", "quantity", "customer_tier"}:
                if isinstance(value, ast.Constant):
                    parsed[str(key.value)] = value.value
        return parsed if parsed else None

    @staticmethod
    def _quote_case_from_keywords(keywords: list[ast.keyword]) -> dict[str, object] | None:
        parsed: dict[str, object] = {}
        for keyword in keywords:
            if keyword.arg in {"sku", "quantity", "customer_tier"} and isinstance(keyword.value, ast.Constant):
                parsed[keyword.arg] = keyword.value.value
        return parsed if parsed else None

    @staticmethod
    def _extract_quote_quantity(source: str) -> int | None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "quantity"
                        and isinstance(value, ast.Constant)
                        and isinstance(value.value, int)
                    ):
                        return int(value.value)
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if (
                        keyword.arg == "quantity"
                        and isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, int)
                    ):
                        return int(keyword.value.value)
        return None

    @staticmethod
    def _extract_quote_sku(source: str) -> str | None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "sku"
                        and isinstance(value, ast.Constant)
                        and isinstance(value.value, str)
                    ):
                        return value.value
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if (
                        keyword.arg == "sku"
                        and isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, str)
                    ):
                        return keyword.value.value
        return None

    @staticmethod
    def _extract_quote_customer_tier(source: str) -> str | None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "customer_tier"
                        and isinstance(value, ast.Constant)
                    ):
                        return str(value.value) if value.value is not None else None
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg == "customer_tier" and isinstance(keyword.value, ast.Constant):
                        return str(keyword.value.value) if keyword.value.value is not None else None
        return None

    @staticmethod
    def _extract_seed_product_prices(seed_source: str) -> dict[str, float]:
        if not seed_source:
            return {}
        try:
            tree = ast.parse(seed_source)
        except SyntaxError:
            return {}
        prices: dict[str, float] = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.List):
                continue
            if not any(isinstance(target, ast.Name) and target.id == "PRODUCTS" for target in node.targets):
                continue
            for item in node.value.elts:
                if not isinstance(item, ast.Dict):
                    continue
                parsed: dict[str, object] = {}
                for key, value in zip(item.keys, item.values):
                    if isinstance(key, ast.Constant) and isinstance(key.value, str) and isinstance(value, ast.Constant):
                        parsed[key.value] = value.value
                sku = parsed.get("sku")
                price = parsed.get("price")
                if isinstance(sku, str) and isinstance(price, (int, float)):
                    prices[sku] = float(price)
        return prices

    @classmethod
    def _expected_shipping_fee(cls, pricing_source: str, quantity: int) -> Decimal | None:
        try:
            tree = ast.parse(pricing_source)
        except SyntaxError:
            return None
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != "calculate_shipping_fee":
                continue
            for child in node.body:
                if isinstance(child, ast.Return):
                    value = cls._eval_pricing_expr(child.value, quantity)
                    return cls._decimal_from_number(value)
        return None

    @classmethod
    def _expected_discount(
        cls,
        pricing_source: str,
        subtotal: Decimal | float,
        customer_tier: str | None,
    ) -> Decimal | None:
        try:
            tree = ast.parse(pricing_source)
        except SyntaxError:
            return None
        variables: dict[str, int | float | str | None] = {
            "subtotal": float(subtotal),
            "customer_tier": customer_tier,
        }
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != "calculate_discount":
                continue
            value = cls._eval_return_from_statements(node.body, variables)
            return cls._decimal_from_number(value)
        return None

    @classmethod
    def _eval_return_from_statements(
        cls,
        statements: list[ast.stmt],
        variables: dict[str, int | float | str | None],
    ) -> int | float | None:
        for statement in statements:
            if isinstance(statement, ast.Return):
                return cls._eval_numeric_expr(statement.value, variables)
            if isinstance(statement, ast.If):
                condition = cls._eval_condition(statement.test, variables)
                if condition is True:
                    return cls._eval_return_from_statements(statement.body, variables)
                if condition is False:
                    value = cls._eval_return_from_statements(statement.orelse, variables)
                    if value is not None:
                        return value
        return None

    @classmethod
    def _eval_pricing_expr(cls, node: ast.AST, quantity: int) -> int | float | None:
        return cls._eval_numeric_expr(node, {"quantity": quantity})

    @classmethod
    def _eval_numeric_expr(
        cls,
        node: ast.AST,
        variables: dict[str, int | float | str | None],
    ) -> int | float | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name):
            value = variables.get(node.id)
            return value if isinstance(value, (int, float)) else None
        if isinstance(node, ast.BinOp):
            left = cls._eval_numeric_expr(node.left, variables)
            right = cls._eval_numeric_expr(node.right, variables)
            if left is None or right is None:
                return None
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div) and right != 0:
                return left / right
            return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "round":
            if not node.args:
                return None
            value = cls._eval_numeric_expr(node.args[0], variables)
            if value is None:
                return None
            if len(node.args) == 1:
                return round(value)
            digits = cls._eval_numeric_expr(node.args[1], variables)
            if not isinstance(digits, (int, float)):
                return None
            return round(value, int(digits))
        if isinstance(node, ast.IfExp):
            condition = cls._eval_condition(node.test, variables)
            if condition is None:
                return None
            return cls._eval_numeric_expr(node.body if condition else node.orelse, variables)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            value = cls._eval_numeric_expr(node.operand, variables)
            return -value if value is not None else None
        return None

    @classmethod
    def _eval_pricing_condition(cls, node: ast.AST, quantity: int) -> bool | None:
        return cls._eval_condition(node, {"quantity": quantity})

    @classmethod
    def _eval_condition(
        cls,
        node: ast.AST,
        variables: dict[str, int | float | str | None],
    ) -> bool | None:
        if not isinstance(node, ast.Compare) or len(node.ops) != 1 or len(node.comparators) != 1:
            return None
        left = cls._eval_value_expr(node.left, variables)
        right = cls._eval_value_expr(node.comparators[0], variables)
        if left is None or right is None:
            return None
        op = node.ops[0]
        if isinstance(op, ast.Lt):
            return left < right
        if isinstance(op, ast.LtE):
            return left <= right
        if isinstance(op, ast.Gt):
            return left > right
        if isinstance(op, ast.GtE):
            return left >= right
        if isinstance(op, ast.Eq):
            return left == right
        if isinstance(op, ast.NotEq):
            return left != right
        return None

    @classmethod
    def _eval_value_expr(
        cls,
        node: ast.AST,
        variables: dict[str, int | float | str | None],
    ) -> int | float | str | None:
        if isinstance(node, ast.Constant) and (
            isinstance(node.value, (int, float, str)) or node.value is None
        ):
            return node.value
        if isinstance(node, ast.Name):
            return variables.get(node.id)
        return cls._eval_numeric_expr(node, variables)

    @staticmethod
    def _decimal_from_number(value: int | float | None) -> Decimal | None:
        if value is None:
            return None
        return Decimal(str(value)).quantize(Decimal("0.01"))

    @staticmethod
    def _extract_quote_asserted_values(source: str) -> dict[str, Decimal]:
        values: dict[str, Decimal] = {}
        pattern = re.compile(
            r"\[\s*['\"](?P<field>subtotal|discount|shipping_fee|final_total)['\"]\s*\]\s*==\s*['\"](?P<value>-?\d+(?:\.\d+)?)['\"]"
        )
        for match in pattern.finditer(source):
            try:
                values[match.group("field")] = Decimal(match.group("value"))
            except InvalidOperation:
                continue
        return values

    @staticmethod
    def _validate_test_generation_patch_shape(
        patch_plan: PatchPlan,
        task: str,
        task_type: str,
        active_clusters: list[str],
    ) -> list[PatchReviewFinding]:
        if task_type != "test_generation":
            return []
        touched_paths = [item.path for item in patch_plan.files]
        if not touched_paths:
            return []
        if APP_CODE_CLUSTERS.intersection(active_clusters) and all(path.startswith("tests/") for path in touched_paths):
            return [
                PatchReviewFinding(
                    rule_id="tests_only_with_app_clusters",
                    severity="error",
                    path=", ".join(touched_paths),
                    message="Patch only edits tests while active failure clusters require application-code fixes.",
                )
            ]
        return []

    def _validate_test_prod_isolation(
        self,
        patch_plan: PatchPlan,
        sandbox: Path,
        validation_command: str,
        active_clusters: list[str],
    ) -> list[PatchReviewFinding]:
        test_patch, prod_patch = self.split_test_prod(patch_plan)
        if not test_patch.files or not prod_patch.files or not validation_command:
            return []
        apply_patch(test_patch, str(sandbox), dry_run=False)
        test_only_result = run_command(validation_command, str(sandbox), self._command_timeout())
        if test_only_result.exit_code == 0 and APP_CODE_CLUSTERS.intersection(active_clusters):
            return [
                PatchReviewFinding(
                    rule_id="test_patch_does_not_expose_active_cluster",
                    severity="error",
                    message="Test patch passes before application-code patch despite active app-code clusters.",
                )
            ]
        apply_patch(prod_patch, str(sandbox), dry_run=False)
        return []

    def _compare_snapshots(
        self,
        before: ContractSnapshot,
        after: ContractSnapshot,
        touched_paths: list[str],
    ) -> tuple[list[PatchReviewFinding], list[str]]:
        findings: list[PatchReviewFinding] = []
        changes: list[str] = []
        touched = set(touched_paths)

        for key, before_fields in before.schema_fields.items():
            path, class_name = key.split(":", 1)
            if path not in touched:
                continue
            after_fields = after.schema_fields.get(key)
            if after_fields is None:
                changes.append(f"removed schema class {class_name}")
                findings.append(
                    PatchReviewFinding(
                        rule_id="schema_class_removed",
                        severity="error",
                        path=path,
                        message=f"{class_name} existed before the patch but is missing after the patch.",
                    )
                )
                continue
            missing = sorted(before_fields - after_fields)
            if missing:
                changes.append(f"removed schema fields {class_name}: {', '.join(missing)}")
                findings.append(
                    PatchReviewFinding(
                        rule_id="schema_fields_removed",
                        severity="error",
                        path=path,
                        message=f"{class_name} is missing existing fields: {', '.join(missing)}.",
                    )
                )

        for key, before_keys in before.serializer_keys.items():
            path, function_name = key.split(":", 1)
            if path not in touched:
                continue
            after_keys = after.serializer_keys.get(key)
            if after_keys is None:
                findings.append(
                    PatchReviewFinding(
                        rule_id="serializer_function_removed",
                        severity="error",
                        path=path,
                        message=f"{function_name} existed before the patch but is missing after the patch.",
                    )
                )
                continue
            missing = sorted(before_keys - after_keys)
            if missing:
                changes.append(f"removed serializer keys {function_name}: {', '.join(missing)}")
                findings.append(
                    PatchReviewFinding(
                        rule_id="serializer_keys_removed",
                        severity="error",
                        path=path,
                        message=f"{function_name} is missing existing response keys: {', '.join(missing)}.",
                    )
                )

        for key in before.public_functions:
            path, function_name = key.split(":", 1)
            if path in touched and key not in after.public_functions:
                findings.append(
                    PatchReviewFinding(
                        rule_id="public_function_removed",
                        severity="error",
                        path=path,
                        message=f"Public function {function_name} existed before the patch but is missing after the patch.",
                    )
                )

        findings.extend(self._validate_serializer_schema_sync(after, touched))
        return findings, changes

    @staticmethod
    def _validate_serializer_schema_sync(snapshot: ContractSnapshot, touched: set[str]) -> list[PatchReviewFinding]:
        checks = [
            (
                "app/serializers/quote_serializer.py",
                "app/serializers/quote_serializer.py:serialize_quote",
                "app/schemas/checkout.py",
                "app/schemas/checkout.py:CheckoutQuoteResponse",
                "serialize_quote",
                "CheckoutQuoteResponse",
            ),
            (
                "app/serializers/order_serializer.py",
                "app/serializers/order_serializer.py:serialize_order",
                "app/schemas/order.py",
                "app/schemas/order.py:OrderResponse",
                "serialize_order",
                "OrderResponse",
            ),
        ]
        findings: list[PatchReviewFinding] = []
        for serializer_path, serializer_key, schema_path, schema_key, function_name, class_name in checks:
            if serializer_path not in touched and schema_path not in touched:
                continue
            serializer_keys = snapshot.serializer_keys.get(serializer_key, set())
            response_fields = snapshot.schema_fields.get(schema_key, set())
            if not serializer_keys or not response_fields:
                continue
            missing_in_schema = sorted(serializer_keys - response_fields)
            if not missing_in_schema:
                continue
            findings.append(
                PatchReviewFinding(
                    rule_id="serializer_schema_mismatch",
                    severity="error",
                    path=schema_path,
                    message=f"{function_name} returns fields missing from {class_name}: {', '.join(missing_in_schema)}.",
                )
            )
        return findings

    @classmethod
    def _validate_task_required_response_fields(
        cls,
        snapshot: ContractSnapshot,
        touched: set[str],
        task: str,
        task_type: str,
        validation_command: str,
        failure_context: str,
        active_clusters: list[str],
    ) -> list[PatchReviewFinding]:
        findings: list[PatchReviewFinding] = []
        combined = f"{task}\n{failure_context}".lower()
        submit_order_rollback = has_submit_order_rollback_surface(task)
        rollback_only_submit_order_validation = (
            task_type == "test_generation"
            and submit_order_rollback
            and cls._is_submit_order_rollback_only_validation(validation_command)
        )
        real_quote_evidence = cls._has_real_quote_evidence(failure_context, active_clusters)
        quote_task_surface = has_quote_surface(task) and not submit_order_rollback
        quote_contract_context = not rollback_only_submit_order_validation and (
            quote_task_surface or real_quote_evidence
        )
        quote_touched = bool(
            {
                "app/serializers/quote_serializer.py",
                "app/schemas/checkout.py",
                "tests/api/test_checkout_api.py",
                "tests/services/test_checkout_service.py",
            }.intersection(touched)
        )
        if "app/services/checkout_service.py" in touched and quote_contract_context:
            quote_touched = True
        order_touched = bool(
            {
                "app/services/order_service.py",
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
                "tests/api/test_orders_api.py",
                "tests/services/test_order_service.py",
            }.intersection(touched)
        )
        if quote_touched and quote_contract_context:
            findings.extend(
                cls._missing_required_fields(
                    snapshot,
                    combined,
                    [
                        "shipping_fee",
                        "discount_amount",
                        "subtotal",
                        "discount",
                        "final_total",
                        "customer_tier",
                    ],
                    serializer_key="app/serializers/quote_serializer.py:serialize_quote",
                    schema_key="app/schemas/checkout.py:CheckoutQuoteResponse",
                    serializer_path="app/serializers/quote_serializer.py",
                    schema_path="app/schemas/checkout.py",
                )
        )
        if order_touched and ("order detail" in combined or "orders/" in combined or "get_order_detail" in combined):
            required_order_fields = (
                ["audit_event_count", "audit_event_types"]
                if has_order_audit_projection_only_surface(task)
                else [
                    "audit_event_count",
                    "audit_event_types",
                    "warehouse_region",
                    "fulfillment_eta_days",
                ]
            )
            findings.extend(
                cls._missing_required_fields(
                    snapshot,
                    combined,
                    required_order_fields,
                    serializer_key="app/serializers/order_serializer.py:serialize_order",
                    schema_key="app/schemas/order.py:OrderResponse",
                    serializer_path="app/serializers/order_serializer.py",
                    schema_path="app/schemas/order.py",
                )
            )
        return findings

    @classmethod
    def _missing_required_fields(
        cls,
        snapshot: ContractSnapshot,
        combined: str,
        fields: list[str],
        *,
        serializer_key: str,
        schema_key: str,
        serializer_path: str,
        schema_path: str,
    ) -> list[PatchReviewFinding]:
        serializer_keys = snapshot.serializer_keys.get(serializer_key, set())
        schema_fields = snapshot.schema_fields.get(schema_key, set())
        if not serializer_keys and not schema_fields:
            return []

        findings: list[PatchReviewFinding] = []
        for field in fields:
            if not cls._mentions_response_field(combined, field):
                continue
            missing_locations: list[str] = []
            if serializer_keys and field not in serializer_keys:
                missing_locations.append("serializer")
            if schema_fields and field not in schema_fields:
                missing_locations.append("schema")
            if not missing_locations:
                continue
            path = schema_path if "schema" in missing_locations else serializer_path
            message = (
                f"Task or validation output requires response field {field}, but it is missing from "
                f"{' and '.join(missing_locations)}. Keep task-declared response fields aligned across "
                "service, serializer, and schema."
            )
            if serializer_key == "app/serializers/order_serializer.py:serialize_order" and field in {
                "audit_event_count",
                "audit_event_types",
                "warehouse_region",
                "fulfillment_eta_days",
            }:
                message += (
                    " For order-detail responses, patch get_order_detail in app/services/order_service.py together "
                    "with serialize_order and OrderResponse instead of changing only one projection layer."
                )
                if field == "fulfillment_eta_days":
                    message += (
                        " If the fallback is still wrong, include app/policies/fulfillment_policy.py in the same patch."
                    )
            findings.append(
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path=path,
                    message=message,
                )
            )
        return findings

    @staticmethod
    def _mentions_response_field(text: str, field: str) -> bool:
        return re.search(rf"(?<![a-z0-9_]){re.escape(field)}(?![a-z0-9_])", text) is not None

    @staticmethod
    def _validate_required_fix_paths(
        touched_paths: list[str],
        task: str,
        failure_context: str,
        patched_repo: Path,
        allowed_paths: set[str] | None,
    ) -> list[PatchReviewFinding]:
        combined = f"{task}\n{failure_context}".lower()
        touched = set(touched_paths)
        failure_lower = failure_context.lower()
        has_eta_failure = "fulfillment_eta_days" in failure_lower and (
            "assert 5 == 4" in failure_lower
            or "5 == 4" in failure_lower
            or "returning 5 instead of 4" in failure_lower
        )
        order_audit_only_task = has_order_audit_projection_only_surface(task)
        warehouse_failure = (
            not order_audit_only_task
            and (
            "warehouse_region" in failure_lower
            and (
                "keyerror" in failure_lower
                or "assert" in failure_lower
                or "failed" in failure_lower
            )
            )
        )
        if warehouse_failure:
            required = {
                "app/serializers/order_serializer.py",
                "app/schemas/order.py",
            }
            if has_eta_failure:
                required.add("app/policies/fulfillment_policy.py")
            if allowed_paths is not None and not required.issubset(allowed_paths):
                return []
            missing = sorted(required - touched)
            if missing:
                return [
                    PatchReviewFinding(
                        rule_id="missing_order_detail_projection_chain",
                        severity="error",
                        path=", ".join(missing),
                        message=(
                            "Validation shows warehouse_region is missing from order detail responses. "
                            "Patch serialize_order and OrderResponse together by editing app/serializers/order_serializer.py "
                            "and app/schemas/order.py. If fulfillment_eta_days fallback also fails, update "
                            "app/policies/fulfillment_policy.py in the same patch. Do not submit a tests-only or single-layer patch."
                        ),
                    )
                ]
        if (
            has_eta_failure
            and allowed_paths is not None
            and "app/policies/fulfillment_policy.py" not in allowed_paths
        ):
            return []
        if has_eta_failure and "app/policies/fulfillment_policy.py" not in touched:
            return [
                PatchReviewFinding(
                    rule_id="missing_fulfillment_policy_fix",
                    severity="error",
                    path="app/policies/fulfillment_policy.py",
                    message=(
                        "Validation shows fulfillment_eta_days fallback is still 5 instead of 4, but the patch "
                        "does not update app/policies/fulfillment_policy.py. Fix the fallback policy instead of "
                        "only changing order service, serializer, schema, or tests."
                    ),
                )
            ]
        if has_eta_failure and "app/policies/fulfillment_policy.py" in touched:
            policy_source = PatchValidationPipeline._read_repo_file(
                patched_repo,
                "app/policies/fulfillment_policy.py",
            )
            north_eta = PatchValidationPipeline._extract_eta_for_region(policy_source, "north")
            fallback = PatchValidationPipeline._extract_eta_fallback(policy_source)
            if north_eta == 4 or fallback == 4:
                return []
            observed = north_eta if north_eta is not None else fallback
            if observed is not None and observed != 4:
                return [
                    PatchReviewFinding(
                        rule_id="incorrect_fulfillment_policy_fallback",
                        severity="error",
                        path="app/policies/fulfillment_policy.py",
                        message=(
                            f"Validation expects fulfillment_eta_days for fallback/north region to be 4, but "
                            f"estimate_eta_days returns {observed}. Set the north or unknown-region "
                            "fallback ETA to 4."
                        ),
                    )
                ]
        return []

    @staticmethod
    def _extract_eta_fallback(source: str) -> int | None:
        return PatchValidationPipeline._extract_eta_for_region(source, "__unknown_region__")

    @staticmethod
    def _extract_eta_for_region(source: str, region: str) -> int | None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != "estimate_eta_days":
                continue
            mappings = PatchValidationPipeline._literal_int_mappings(node)
            for child in ast.walk(node):
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "get":
                    if len(child.args) >= 2 and isinstance(child.args[1], ast.Constant) and isinstance(child.args[1].value, int):
                        default = int(child.args[1].value)
                        if isinstance(child.func.value, ast.Name):
                            mapping = mappings.get(child.func.value.id, {})
                            return mapping.get(region, default)
                        return default
                if isinstance(child, ast.Return) and isinstance(child.value, ast.Constant) and isinstance(child.value.value, int):
                    return int(child.value.value)
        return None

    @staticmethod
    def _literal_int_mappings(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, dict[str, int]]:
        mappings: dict[str, dict[str, int]] = {}
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Dict):
                continue
            parsed: dict[str, int] = {}
            for key, value in zip(stmt.value.keys, stmt.value.values):
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, int)
                ):
                    parsed[key.value] = int(value.value)
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    mappings[target.id] = parsed
        return mappings

    @staticmethod
    def _render_feedback(findings: list[PatchReviewFinding]) -> str:
        if not findings:
            return ""
        lines = ["Patch validation rejected the previous patch. Rewrite the patch to satisfy these gates:"]
        for finding in findings:
            path = f" [{finding.path}]" if finding.path else ""
            lines.append(f"- {finding.rule_id}{path}: {finding.message}")
        lines.append("Do not re-submit the same rejected change.")
        return "\n".join(lines)

    @staticmethod
    def _risk_score(findings: list[PatchReviewFinding]) -> int:
        score = 0
        for finding in findings:
            score += 100 if finding.severity == "error" else 25
        return score

    @staticmethod
    def _should_run_pipeline_command(task_type: str, patch_plan: PatchPlan) -> bool:
        return task_type == "test_generation" and bool(patch_plan.files)

    def _command_timeout(self) -> int:
        return self._config.command_timeout if self._config is not None else 10

    @staticmethod
    def _read_repo_file(repo_path: Path, rel_path: str) -> str:
        path = repo_path / rel_path
        if not path.exists():
            return ""
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return ""

    @staticmethod
    def _symbol_exists_in_repo(repo_path: Path, symbol: str) -> bool:
        for path in repo_path.rglob("*.py"):
            if "__pycache__" in path.parts or ".pytest_cache" in path.parts:
                continue
            try:
                if symbol in path.read_text(encoding="utf-8"):
                    return True
            except UnicodeDecodeError:
                continue
        return False


def validation_result_to_dict(result: PatchValidationResult) -> dict[str, object]:
    data = asdict(result)
    command_result = result.validation_command_result
    data["validation_command_result"] = asdict(command_result) if command_result is not None else None
    return data
