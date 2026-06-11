from __future__ import annotations

from pathlib import Path
import re

from app.config import AppConfig
from app.context_builder import ContextBuilder
from app.context_map import CONTEXT_MAP_PATH
from app.critic import Critic
from app.cluster_staged_repair import ClusterStagedRepair, RepairStage
from app.experience_distillation import ExperienceDistiller
from app.failure_analyzer import FailureAnalyzer
from app.failure_cluster import FailureClusterAnalyzer
from app.llm.client import LLMClient
from app.memory import MemoryStore
from app.patch_generator import PatchGenerator
from app.patch_validation import PatchValidationPipeline
from app.planner import Planner
from app.runtime_evidence import RuntimeEvidenceBuilder
from app.scout import Scout
from app.state import CriticBrief, PatchPlan, Plan, ScoutBrief, TaskState
from app.summarizer import Summarizer
from app.task_parser import (
    extract_acceptance_criteria,
    extract_relevant_files,
    extract_task_flag,
    has_order_audit_projection_only_surface,
    has_order_detail_surface,
    has_quote_default_bulk_surface,
    has_quote_surface,
    has_submit_order_rollback_surface,
)
from app.test_runner import TestRunner
from app.tools.file_tools import list_files, read_file
from app.tools.patch_tools import apply_patch


class RepoPilotWorkflow:
    MAX_PATCH_ATTEMPTS = 3
    CANCEL_ORDER_REWRITE_RULE_IDS = {
        "cancel_failure_test_without_failure_seam",
        "cancel_order_wrong_failure_seam",
        "invented_failure_hook",
        "synthetic_cancel_rollback_test",
        "test_imports_missing_symbol",
        "test_undefined_names",
    }
    SUBMIT_ORDER_REWRITE_RULE_IDS = {
        "submit_order_double_reserve_test",
        "submit_order_bypass_test",
        "tests_only_with_app_clusters",
        "test_patch_does_not_expose_active_cluster",
        "test_imports_missing_symbol",
        "test_undefined_names",
        "task_response_field_missing",
        "stage_disallowed_file",
    }
    SUBMIT_ORDER_QUOTE_ISOLATION_RULE_IDS = {
        "submit_order_quote_path_touched",
        "submit_order_quote_isolation_breach",
    }
    SUBMIT_ORDER_QUOTE_CONTRACT_PATHS = {
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
    }
    QUOTE_PROJECTION_REWRITE_RULE_IDS = {
        "task_response_field_missing",
    }
    QUOTE_PROJECTION_FINDING_PATHS = {
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
    }
    ORDER_AUDIT_NOISE_MARKERS = (
        "cancel_order",
        "cancel-order",
        "submit_order",
        "rollback",
        "warehouse_region",
        "fulfillment_eta",
        "shipping_fee",
        "customer_tier",
        "final_total",
        "quote_projection",
        "checkoutquoteresponse",
    )
    SUBMIT_ORDER_QUOTE_NOISE_MARKERS = (
        "shipping_fee",
        "quote_projection",
        "quote response",
        "quote contract",
        "quote path",
        "quote_serializer",
        "checkoutquoteresponse",
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
        "app/domain/checkout_quote.py",
        "tests/api/test_checkout",
        "tests/services/test_checkout",
        "customer_tier",
        "final_total",
        "subtotal",
        "discount",
        "build_quote_summary",
    )
    CANCEL_ORDER_SUBMIT_STAGE_NOISE_MARKERS = SUBMIT_ORDER_QUOTE_NOISE_MARKERS + (
        "warehouse_region",
        "fulfillment_eta",
        "audit_event_count",
        "audit_event_types",
        "order_detail_projection",
        "app/serializers/order_serializer.py",
        "app/schemas/order.py",
        "app/policies/fulfillment_policy.py",
        "tests/api/test_orders_api.py",
    )
    CANCEL_ORDER_ORDER_DETAIL_STAGE_NOISE_MARKERS = SUBMIT_ORDER_QUOTE_NOISE_MARKERS + (
        "submit_order",
        "set_fail_next_save",
        "reserve_inventory",
        "save_order",
        "submit-order rollback",
        "rollback tests already define the contract",
        "app/services/checkout_service.py",
        "app/repositories/inventory_repository.py",
        "app/repositories/order_repository.py",
        "tests/services/test_checkout_service.py",
        "tests/integration/test_cancel_order_flow.py",
        "tests/services/test_order_service.py",
        "get_inventory",
        "released_quantity",
    )

    def __init__(
        self,
        config: AppConfig,
        llm_client: LLMClient,
        *,
        use_memory: bool = True,
        memory_mode: str = "router",
        random_memory_count: int = 2,
        agent_mode: str = "single",
    ):
        self._config = config
        self._llm_client = llm_client
        self._memory_mode = "off" if not use_memory else memory_mode
        self._random_memory_count = random_memory_count
        self._agent_mode = agent_mode
        self._memory_store = MemoryStore(config.root_dir) if self._memory_mode != "off" else None
        self._scout = Scout(llm_client, self._memory_store)
        self._critic = Critic(llm_client, self._memory_store)
        self._planner = Planner(llm_client, self._memory_store)
        self._context_builder = ContextBuilder(config, self._memory_store)
        self._patch_generator = PatchGenerator(llm_client)
        self._patch_validator = PatchValidationPipeline(config)
        self._test_runner = TestRunner(config)
        self._failure_analyzer = FailureAnalyzer()
        self._failure_cluster_analyzer = FailureClusterAnalyzer()
        self._cluster_staged_repair = ClusterStagedRepair()
        self._experience_distiller = ExperienceDistiller()
        self._runtime_evidence_builder = RuntimeEvidenceBuilder()
        self._summarizer = Summarizer()

    def run(
        self,
        repo_path: str,
        task: str,
        *,
        explicit_command: str | None = None,
        dry_run: bool = False,
        oracle_memory_ids: list[str] | None = None,
        random_memory_seed: int = 0,
    ) -> TaskState:
        repo = Path(repo_path).expanduser().resolve()
        if not repo.exists():
            raise FileNotFoundError(f"Repository path does not exist: {repo}")
        if not repo.is_dir():
            raise NotADirectoryError(f"Repository path is not a directory: {repo}")

        repo_files = list_files(str(repo))
        state = TaskState(repo_path=repo, task=task, agent_mode=self._agent_mode)
        if self._memory_store is not None:
            task_signals = self._memory_store.build_task_signals(task, repo_files)
            state.memory_decision = self._memory_store.route_for_mode(
                task,
                task_signals,
                mode=self._memory_mode,
                oracle_entry_ids=oracle_memory_ids,
                random_seed=random_memory_seed,
                random_count=self._random_memory_count,
            )
            state.memory_matches = list(state.memory_decision.matched_entries)

        scout_brief = None
        if self._should_use_scout(task):
            scout_brief = self._scout.explore(task, str(repo), repo_files, state.memory_decision)
            scout_brief = self._filter_scout_brief_for_task(task, scout_brief)
            state.scout_brief = scout_brief

        promoted_scout_brief = (
            scout_brief if scout_brief is not None and self._should_promote_scout_to_planner(task) else None
        )
        if promoted_scout_brief is not None:
            state.scout_promoted = True
            state.scout_promoted_search_queries = list(promoted_scout_brief.search_queries)
            state.scout_promoted_candidate_paths = list(promoted_scout_brief.candidate_paths)
            state.scout_promoted_hints = self._scout_planner_hints(promoted_scout_brief)
            plan = self._planner.build_plan(
                task,
                str(repo),
                repo_files,
                state.memory_decision,
                extra_hints=state.scout_promoted_hints,
                extra_search_queries=state.scout_promoted_search_queries,
                extra_candidate_paths=state.scout_promoted_candidate_paths,
            )
        else:
            plan = self._planner.build_plan(task, str(repo), repo_files, state.memory_decision)
        if self._should_use_multi_agent_v2_critic(task, plan.task_type):
            critic_brief = self._critic.review(
                task,
                str(repo),
                repo_files,
                plan,
                scout_brief=scout_brief,
                memory_decision=state.memory_decision,
            )
            critic_brief = self._filter_critic_brief_for_task(task, critic_brief)
            state.critic_brief = critic_brief
            plan = self._apply_critic_brief(plan, critic_brief, repo_files)
        if plan.task_type == "test_generation":
            plan.candidate_paths = self._prioritize_test_generation_candidate_paths(
                task,
                plan.candidate_paths,
                repo_files,
            )
        state.plan = plan
        state.task_type = plan.task_type
        state.searched_queries = list(plan.search_queries)
        if (
            state.memory_decision is not None
            and (
                state.memory_decision.planner_hints
                or state.memory_decision.suggested_search_queries
                or state.memory_decision.suggested_files
            )
        ):
            self._mark_memory_used(state, "planner", state.memory_decision.planner_entry_ids)

        search_hits, file_contexts, selected_files = self._context_builder.collect(
            repo,
            plan,
            task,
            repo_files,
            state.memory_decision,
        )
        state.search_hits = search_hits
        state.file_contexts = file_contexts
        state.selected_files = selected_files
        state.context_map_used = CONTEXT_MAP_PATH in file_contexts
        if state.memory_decision is not None:
            remembered_files = set(state.memory_decision.suggested_files)
            if remembered_files.intersection(selected_files):
                self._mark_memory_used(state, "context_builder", state.memory_decision.context_entry_ids)

        patch_plan = self._patch_generator.generate(task, plan, file_contexts)
        state.patch_plan = patch_plan
        state.patch_attempts = 1
        patch_plan = self._validate_and_rewrite_patch(
            repo=repo,
            task=task,
            state=state,
            patch_plan=patch_plan,
            file_contexts=file_contexts,
            failure_context="",
            active_clusters=[],
            validation_command="" if dry_run else explicit_command or plan.validation_command or "pytest",
            allowed_paths=None,
        )
        state.patch_plan = patch_plan
        state.patch_result = apply_patch(patch_plan, str(repo), dry_run)

        if not dry_run:
            state.command_result = self._test_runner.run(repo, plan, explicit_command)
            state.initial_command_result = state.command_result
            state.validation_history.append(state.command_result)
            state.failure_summary = self._failure_analyzer.summarize(state.command_result)
            attempts = 1
            max_attempts = self._max_attempts_for(plan.task_type, task)
            completed_repair_stages: set[str] = set()
            while attempts < max_attempts and self._should_retry(plan.task_type, state):
                retry_contexts = self._refresh_retry_contexts(repo, state)
                retry_failure_context = self._build_failure_context(state)
                active_clusters = self._active_cluster_ids(state)
                base_validation_command = explicit_command or plan.validation_command or "pytest"
                missing_required_tests = self._missing_required_test_files(repo, base_validation_command)
                if state.task_type == "test_generation" and missing_required_tests:
                    retry_failure_context = "\n\n".join(
                        [
                            retry_failure_context,
                            "Missing target test files take priority over staged app repair. "
                            "Create these exact validation-command test files first and keep them in the patch: "
                            + ", ".join(missing_required_tests),
                        ]
                    )
                    active_clusters = []
                    repair_stage = None
                else:
                    repair_stage = self._select_repair_stage(state, active_clusters, completed_repair_stages)
                repair_validation_command = base_validation_command
                repair_active_clusters = active_clusters
                if repair_stage is not None:
                    retry_failure_context = "\n\n".join([retry_failure_context, repair_stage.guidance])
                    retry_failure_context = self._sanitize_failure_context_for_repair_stage(
                        state,
                        retry_failure_context,
                        repair_stage,
                    )
                    retry_contexts = self._filter_contexts_for_repair_stage(
                        repo,
                        retry_contexts,
                        repair_stage,
                    )
                    repair_validation_command = self._validation_command_for_repair_stage(
                        state,
                        repair_stage,
                        base_validation_command,
                    )
                    repair_active_clusters = self._active_clusters_for_repair_stage(
                        state,
                        repair_stage,
                        active_clusters,
                    )
                retry_patch = self._patch_generator.generate(
                    task,
                    plan,
                    retry_contexts,
                    failure_context=retry_failure_context,
                )
                state.patch_attempts += 1
                retry_patch = self._validate_and_rewrite_patch(
                    repo=repo,
                    task=task,
                    state=state,
                    patch_plan=retry_patch,
                    file_contexts=retry_contexts,
                    failure_context=retry_failure_context,
                    active_clusters=repair_active_clusters,
                    validation_command=repair_validation_command,
                    allowed_paths=repair_stage.allowed_paths if repair_stage is not None else None,
                )
                state.patch_plan = retry_patch
                state.patch_result = apply_patch(retry_patch, str(repo), dry_run=False)
                if repair_stage is not None and retry_patch.files:
                    stage_result = self._test_runner.run(repo, plan, repair_validation_command)
                    state.validation_history.append(stage_result)
                    if stage_result.exit_code != 0:
                        state.command_result = stage_result
                        state.failure_summary = self._failure_analyzer.summarize(state.command_result)
                        attempts += 1
                        continue
                    completed_repair_stages.add(repair_stage.stage_id)
                    if self._has_pending_repair_stage(state, repair_active_clusters, completed_repair_stages):
                        continue
                state.command_result = self._test_runner.run(repo, plan, explicit_command)
                state.validation_history.append(state.command_result)
                state.failure_summary = self._failure_analyzer.summarize(state.command_result)
                attempts += 1
            state.retry_count = max(0, len(state.validation_history) - 1)

        state.final_summary = self._summarizer.summarize(state)
        return state

    @staticmethod
    def _missing_required_test_files(repo: Path, validation_command: str) -> list[str]:
        return [
            rel_path
            for rel_path in PatchValidationPipeline._extract_test_paths_from_command(validation_command)
            if not (repo / rel_path).exists()
        ]

    def _should_use_scout(self, task: str) -> bool:
        if self._agent_mode not in {"multi_v1", "multi_v2_critic"}:
            return False
        task_type = extract_task_flag(task, "Task type").strip().lower()
        return task_type == "test_generation"

    def _should_use_multi_agent_v1(self, task: str) -> bool:
        if self._agent_mode != "multi_v1":
            return False
        task_type = extract_task_flag(task, "Task type").strip().lower()
        return task_type == "test_generation"

    def _should_use_multi_agent_v2_critic(self, task: str, planned_task_type: str) -> bool:
        return self._critic_family_for_task(task, planned_task_type) == "projection"

    def _critic_family_for_task(self, task: str, planned_task_type: str) -> str | None:
        if self._agent_mode != "multi_v2_critic" or planned_task_type != "test_generation":
            return None
        if self._is_projection_critic_family(task):
            return "projection"
        if self._is_shape_guard_family(task):
            return "shape_guard"
        if self._is_rollback_guard_family(task):
            return "rollback_retry_only"
        return None

    @staticmethod
    def _is_projection_critic_family(task: str) -> bool:
        return has_quote_default_bulk_surface(task)

    @staticmethod
    def _is_shape_guard_family(task: str) -> bool:
        if not has_quote_surface(task) or has_quote_default_bulk_surface(task):
            return False
        task_lower = task.lower()
        return any(
            phrase in task_lower
            for phrase in (
                "checkout tier",
                "tier quote",
                "discount behavior",
                "reuse existing entrypoints",
                "reuse existing entrypoint",
                "shared app fixture",
                "testclient",
            )
        )

    @staticmethod
    def _is_rollback_guard_family(task: str) -> bool:
        task_lower = task.lower()
        is_cancel_order_family = "cancel" in task_lower and "order" in task_lower
        return has_submit_order_rollback_surface(task) or is_cancel_order_family

    @staticmethod
    def _should_promote_scout_to_planner(task: str) -> bool:
        task_lower = task.lower()
        intent_lines = [
            line
            for line in task_lower.splitlines()
            if line.startswith("title:") or line.startswith("description:")
        ]
        intent_text = "\n".join(intent_lines) if intent_lines else task_lower
        quote_task_surface = has_quote_surface(task)
        has_shipping_signal = any(
            term in task_lower
            for term in ("default", "bulk", "shipping", "shipping_fee", "quantity")
        )
        blocked_terms = (
            "rollback",
            "cancel",
            "order-detail",
            "order detail",
            "audit",
            "region",
            "eta",
        )
        has_blocked_signal = any(term in intent_text for term in blocked_terms)
        has_tier_discount_intent = any(
            phrase in intent_text
            for phrase in (
                "checkout tier",
                "tier quote",
                "tiered",
                "discount behavior",
                "discount breakdown",
            )
        )
        if has_tier_discount_intent:
            return False
        return quote_task_surface and has_shipping_signal and not has_blocked_signal

    @staticmethod
    def _prioritize_test_generation_candidate_paths(
        task: str,
        candidate_paths: list[str],
        repo_files: list[str],
    ) -> list[str]:
        repo_file_set = set(repo_files)

        def is_allowed(path: str) -> bool:
            if path in repo_file_set:
                return True
            parent = path.rsplit("/", 1)[0] if "/" in path else ""
            return path.endswith(".py") and bool(parent) and any(
                file_path.startswith(parent + "/") for file_path in repo_files
            )

        mentioned_paths = [
            match.group(1).strip().lstrip("./")
            for match in re.finditer(r"(?m)^\s*-\s+([A-Za-z0-9_./-]+\.py)\s*$", task)
        ]
        test_priority = [
            path for path in mentioned_paths if path.startswith("tests/") and is_allowed(path)
        ]
        if "tests/conftest.py" in repo_file_set:
            test_priority.append("tests/conftest.py")
        app_priority = [
            path
            for path in mentioned_paths
            if not path.startswith("tests/") and is_allowed(path)
        ]
        ordered = [*test_priority, *candidate_paths, *app_priority]
        deduped: list[str] = []
        for path in ordered:
            clean = path.strip().lstrip("./") if isinstance(path, str) else ""
            if clean and is_allowed(clean) and clean not in deduped:
                deduped.append(clean)
        return deduped

    @staticmethod
    def _filter_scout_brief_for_task(task: str, scout_brief: ScoutBrief) -> ScoutBrief:
        task_lower = task.lower()
        if has_quote_surface(task):
            return scout_brief
        blocked_terms = ("quote", "checkout", "shipping_fee", "final_total", "pricing_service")

        def keep(values: list[str]) -> list[str]:
            return [
                value
                for value in values
                if not any(term in value.lower() for term in blocked_terms)
            ]

        return ScoutBrief(
            goal=scout_brief.goal,
            search_queries=keep(list(scout_brief.search_queries)),
            candidate_paths=list(scout_brief.candidate_paths),
            focus_hints=keep(list(scout_brief.focus_hints)),
            risk_notes=keep(list(scout_brief.risk_notes)),
        )

    @staticmethod
    def _scout_planner_hints(scout_brief) -> list[str]:
        if scout_brief is None:
            return []
        return [*list(scout_brief.focus_hints), *list(scout_brief.risk_notes)][:4]

    @staticmethod
    def _filter_critic_brief_for_task(task: str, critic_brief: CriticBrief) -> CriticBrief:
        if has_quote_surface(task):
            return critic_brief
        blocked_terms = ("quote", "checkout", "shipping_fee", "final_total", "pricing_service")

        def keep(values: list[str]) -> list[str]:
            return [
                value
                for value in values
                if not any(term in value.lower() for term in blocked_terms)
            ]

        return CriticBrief(
            goal=critic_brief.goal,
            search_queries=keep(list(critic_brief.search_queries)),
            candidate_paths=keep(list(critic_brief.candidate_paths)),
            focus_hints=keep(list(critic_brief.focus_hints)),
            required_response_fields=keep(list(critic_brief.required_response_fields)),
            forbidden_shortcuts=keep(list(critic_brief.forbidden_shortcuts)),
            validation_focus=keep(list(critic_brief.validation_focus)),
        )

    @staticmethod
    def _apply_critic_brief(plan: Plan, critic_brief: CriticBrief, repo_files: list[str]) -> Plan:
        merged_queries = RepoPilotWorkflow._dedupe_strings(
            list(plan.search_queries) + list(critic_brief.search_queries)
        )
        merged_paths = Planner._normalize_candidate_paths(
            list(plan.candidate_paths) + list(critic_brief.candidate_paths),
            repo_files,
        )
        patch_hints = RepoPilotWorkflow._dedupe_strings(
            list(plan.patch_hints) + RepoPilotWorkflow._critic_patch_hints(critic_brief)
        )
        return Plan(
            task_type=plan.task_type,
            goal=plan.goal,
            search_queries=merged_queries,
            candidate_paths=merged_paths,
            validation_command=plan.validation_command,
            patch_hints=patch_hints,
        )

    @staticmethod
    def _critic_patch_hints(critic_brief: CriticBrief) -> list[str]:
        hints = list(critic_brief.focus_hints)
        if critic_brief.required_response_fields:
            hints.append(
                "Keep these response fields aligned across service, serializer, and schema: "
                + ", ".join(critic_brief.required_response_fields)
            )
        if critic_brief.forbidden_shortcuts:
            hints.append("Avoid these shortcuts: " + "; ".join(critic_brief.forbidden_shortcuts))
        if critic_brief.validation_focus:
            hints.append("Validation focus: " + "; ".join(critic_brief.validation_focus))
        return hints[:6]

    @staticmethod
    def _dedupe_strings(values: list[str]) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if isinstance(value, str) and value and value not in deduped:
                deduped.append(value)
        return deduped

    def _validate_and_rewrite_patch(
        self,
        *,
        repo: Path,
        task: str,
        state: TaskState,
        patch_plan: PatchPlan,
        file_contexts: dict[str, object],
        failure_context: str,
        active_clusters: list[str],
        validation_command: str,
        allowed_paths: set[str] | None,
    ) -> PatchPlan:
        validation = self._patch_validator.validate(
            patch_plan,
            repo,
            task,
            task_type=state.task_type,
            validation_command=validation_command,
            failure_context=failure_context,
            active_clusters=active_clusters,
            allowed_paths=allowed_paths,
        )
        state.patch_validation_results.append(validation)
        if validation.accepted:
            return patch_plan
        submit_order_shape_issue_seen = self._has_submit_order_shape_issue(validation)

        feedback = self._patch_validator.render_feedback(validation)
        state.patch_review_rejections.append(feedback)
        rewrite_context = "\n\n".join(part for part in [failure_context, feedback] if part)
        rewritten = self._patch_generator.generate(
            task,
            state.plan,
            file_contexts,
            failure_context=rewrite_context,
        )
        state.patch_attempts += 1
        rewritten_validation = self._patch_validator.validate(
            rewritten,
            repo,
            task,
            task_type=state.task_type,
            validation_command=validation_command,
            failure_context=rewrite_context,
            active_clusters=active_clusters,
            allowed_paths=allowed_paths,
        )
        state.patch_validation_results.append(rewritten_validation)
        if rewritten_validation.accepted:
            return rewritten

        if self._should_try_targeted_cancel_order_rewrite(
            task,
            state.task_type,
            rewritten_validation,
        ):
            targeted_feedback = self._augment_cancel_order_rewrite_feedback(
                rewritten_validation,
                allowed_paths,
            )
            if targeted_feedback:
                state.patch_review_rejections.append(targeted_feedback)
                targeted_rewrite_context = "\n\n".join(
                    part for part in [rewrite_context, targeted_feedback] if part
                )
                targeted_rewrite = self._patch_generator.generate(
                    task,
                    state.plan,
                    file_contexts,
                    failure_context=targeted_rewrite_context,
                )
                state.patch_attempts += 1
                targeted_validation = self._patch_validator.validate(
                    targeted_rewrite,
                    repo,
                    task,
                    task_type=state.task_type,
                    validation_command=validation_command,
                    failure_context=targeted_rewrite_context,
                    active_clusters=active_clusters,
                    allowed_paths=allowed_paths,
                )
                state.patch_validation_results.append(targeted_validation)
                if targeted_validation.accepted:
                    return targeted_rewrite
                rewritten_validation = targeted_validation

        if self._should_try_cancel_order_clean_context_rewrite(
            task,
            state.task_type,
            rewritten_validation,
        ):
            cancel_feedback = self._build_cancel_order_clean_context_feedback(
                rewritten_validation,
                validation_command=validation_command,
            )
            if cancel_feedback:
                state.patch_review_rejections.append(cancel_feedback)
                cancel_rewrite_context = "\n\n".join(
                    part for part in [failure_context, cancel_feedback] if part
                )
                cancel_rewrite = self._patch_generator.generate(
                    task,
                    state.plan,
                    file_contexts,
                    failure_context=cancel_rewrite_context,
                )
                state.patch_attempts += 1
                cancel_validation = self._patch_validator.validate(
                    cancel_rewrite,
                    repo,
                    task,
                    task_type=state.task_type,
                    validation_command=validation_command,
                    failure_context=cancel_rewrite_context,
                    active_clusters=active_clusters,
                    allowed_paths=allowed_paths,
                )
                state.patch_validation_results.append(cancel_validation)
                if cancel_validation.accepted:
                    return cancel_rewrite
                rewritten_validation = cancel_validation

        if self._should_try_quote_projection_clean_context_rewrite(
            task,
            state.task_type,
            rewritten_validation,
        ):
            quote_feedback = self._build_quote_projection_clean_context_feedback(
                task,
                rewritten_validation,
            )
            if quote_feedback:
                state.patch_review_rejections.append(quote_feedback)
                quote_rewrite_context = "\n\n".join(
                    part for part in [failure_context, quote_feedback] if part
                )
                quote_rewrite = self._patch_generator.generate(
                    task,
                    state.plan,
                    file_contexts,
                    failure_context=quote_rewrite_context,
                )
                state.patch_attempts += 1
                quote_validation = self._patch_validator.validate(
                    quote_rewrite,
                    repo,
                    task,
                    task_type=state.task_type,
                    validation_command=validation_command,
                    failure_context=quote_rewrite_context,
                    active_clusters=active_clusters,
                    allowed_paths=allowed_paths,
                )
                state.patch_validation_results.append(quote_validation)
                if quote_validation.accepted:
                    return quote_rewrite
                rewritten_validation = quote_validation

        if self._should_try_order_audit_projection_clean_context_rewrite(
            task,
            state.task_type,
            rewritten_validation,
        ):
            audit_feedback = self._build_order_audit_projection_clean_context_feedback(
                rewritten_validation,
            )
            if audit_feedback:
                state.patch_review_rejections.append(audit_feedback)
                audit_failure_context = self._sanitize_order_audit_failure_context(failure_context)
                audit_rewrite_context = "\n\n".join(
                    part for part in [audit_failure_context, audit_feedback] if part
                )
                audit_rewrite = self._patch_generator.generate(
                    task,
                    state.plan,
                    file_contexts,
                    failure_context=audit_rewrite_context,
                )
                state.patch_attempts += 1
                audit_validation = self._patch_validator.validate(
                    audit_rewrite,
                    repo,
                    task,
                    task_type=state.task_type,
                    validation_command=validation_command,
                    failure_context=audit_rewrite_context,
                    active_clusters=active_clusters,
                    allowed_paths=allowed_paths,
                )
                state.patch_validation_results.append(audit_validation)
                if audit_validation.accepted:
                    return audit_rewrite
                rewritten_validation = audit_validation

        if self._should_try_submit_order_clean_context_rewrite(
            task,
            state.task_type,
            rewritten_validation,
            submit_order_shape_issue_seen,
        ):
            clean_feedback = self._build_submit_order_clean_context_feedback(
                rewritten_validation,
                allowed_paths,
                submit_order_shape_issue_seen,
            )
            if clean_feedback:
                state.patch_review_rejections.append(clean_feedback)
                clean_rewrite_context = "\n\n".join(
                    part for part in [failure_context, clean_feedback] if part
                )
                clean_rewrite = self._patch_generator.generate(
                    task,
                    state.plan,
                    file_contexts,
                    failure_context=clean_rewrite_context,
                )
                state.patch_attempts += 1
                clean_validation = self._patch_validator.validate(
                    clean_rewrite,
                    repo,
                    task,
                    task_type=state.task_type,
                    validation_command=validation_command,
                    failure_context=clean_rewrite_context,
                    active_clusters=active_clusters,
                    allowed_paths=allowed_paths,
                )
                state.patch_validation_results.append(clean_validation)
                if clean_validation.accepted:
                    return clean_rewrite
                rewritten_validation = clean_validation

        if self._should_try_submit_order_quote_isolation_rewrite(
            task,
            state.task_type,
            rewritten_validation,
        ):
            isolation_feedback = self._build_submit_order_quote_isolation_feedback(rewritten_validation)
            if isolation_feedback:
                state.patch_review_rejections.append(isolation_feedback)
                isolation_rewrite_context = "\n\n".join(
                    part for part in [failure_context, isolation_feedback] if part
                )
                isolation_rewrite = self._patch_generator.generate(
                    task,
                    state.plan,
                    file_contexts,
                    failure_context=isolation_rewrite_context,
                )
                state.patch_attempts += 1
                isolation_validation = self._patch_validator.validate(
                    isolation_rewrite,
                    repo,
                    task,
                    task_type=state.task_type,
                    validation_command=validation_command,
                    failure_context=isolation_rewrite_context,
                    active_clusters=active_clusters,
                    allowed_paths=allowed_paths,
                )
                state.patch_validation_results.append(isolation_validation)
                if isolation_validation.accepted:
                    return isolation_rewrite
                rewritten_validation = isolation_validation

        rewritten_feedback = self._patch_validator.render_feedback(rewritten_validation)
        state.patch_review_rejections.append(rewritten_feedback)
        return PatchPlan(
            files=[],
            reason="Patch validation rejected the generated patch after one rewrite.",
            summary="Patch blocked by validation pipeline; no files were changed.",
        )

    @staticmethod
    def _should_retry(task_type: str, state: TaskState) -> bool:
        if task_type not in {"feature_add", "bug_fix", "test_generation"}:
            return False
        return state.command_result is not None and state.command_result.exit_code != 0

    @classmethod
    def _max_attempts_for(cls, task_type: str, task: str = "") -> int:
        task_lower = task.lower()
        if task_type == "test_generation" and "cancel" in task_lower and "order" in task_lower:
            return 5
        if task_type in {"feature_add", "bug_fix", "test_generation"}:
            return cls.MAX_PATCH_ATTEMPTS
        return 1

    @classmethod
    def _should_try_targeted_cancel_order_rewrite(
        cls,
        task: str,
        task_type: str,
        validation,
    ) -> bool:
        task_lower = task.lower()
        if task_type != "test_generation" or "cancel" not in task_lower or "order" not in task_lower:
            return False
        if not validation.findings:
            return False
        for finding in validation.findings:
            if finding.rule_id == "stage_disallowed_file":
                if not finding.path.startswith("tests/"):
                    return False
                continue
            if finding.rule_id not in cls.CANCEL_ORDER_REWRITE_RULE_IDS:
                return False
        return True

    @staticmethod
    def _augment_cancel_order_rewrite_feedback(validation, allowed_paths: set[str] | None) -> str:
        rule_ids = {finding.rule_id for finding in validation.findings}
        finding_paths = {finding.path for finding in validation.findings}
        guidance: list[str] = []
        if "stage_disallowed_file" in rule_ids and allowed_paths is not None:
            guidance.append(
                "Current staged repair does not allow test-file edits here. Drop the disallowed cancel-test changes and keep only the allowed application-code repair for this retry: "
                + ", ".join(sorted(allowed_paths))
                + "."
            )
        if rule_ids.intersection(
            {
                "cancel_failure_test_without_failure_seam",
                "cancel_order_wrong_failure_seam",
                "invented_failure_hook",
                "synthetic_cancel_rollback_test",
            }
        ):
            guidance.append(
                "Remove the invalid cancel_order rollback/failure/preserve-state subcase entirely unless repository context shows a real cancel_order seam on update_order or release_inventory. Keep cancel success semantics and any real app-code fixes."
            )
        if rule_ids.intersection({"test_undefined_names", "test_imports_missing_symbol"}):
            guidance.append(
                "For audit-event assertions, import get_events from app.services.audit_service or list_events from app.repositories.audit_repository explicitly. Prefer pre-call vs post-call audit event assertions over reset_audit_events scaffolding; for this cancel_order task family, do not add reset_audit_events setup. Never call bare list_events/reset_audit_events or invent a new audit helper."
            )
        if "tests/services/test_order_service.py" in finding_paths and rule_ids.intersection(
            {
                "cancel_failure_test_without_failure_seam",
                "test_undefined_names",
                "test_imports_missing_symbol",
            }
        ):
            guidance.append(
                "In tests/services/test_order_service.py, repository context already covers cancel success and inventory restoration. Do not add another preserve-state or restore-inventory variant under a new test name. If you still need audit coverage there, add one focused audit assertion and import get_events explicitly."
            )
        if "tests/integration/test_order_flow.py" in finding_paths and rule_ids.intersection(
            {"test_undefined_names", "test_imports_missing_symbol"}
        ):
            guidance.append(
                "In tests/integration/test_order_flow.py, preserve the existing submit_order rollback tests and imports. If you add cancel_order integration coverage, import cancel_order from app.services.order_service and assert status from the cancel_order return payload plus inventory delta via get_inventory_by_sku. Do not invent get_order_by_id or other new order lookup helpers."
            )
        if not guidance:
            return ""
        return "Targeted cancel-order rewrite guidance:\n" + "\n".join(f"- {item}" for item in guidance)

    @classmethod
    def _should_try_cancel_order_clean_context_rewrite(
        cls,
        task: str,
        task_type: str,
        validation,
    ) -> bool:
        task_lower = task.lower()
        return (
            task_type == "test_generation"
            and "cancel" in task_lower
            and "order" in task_lower
            and bool(validation.findings)
        )

    @classmethod
    def _cancel_order_guidance_test_paths(cls, validation, validation_command: str) -> set[str]:
        scoped_paths = {
            path
            for path in PatchValidationPipeline._extract_test_paths_from_command(validation_command)
            if path.startswith("tests/")
        }
        scoped_paths.update(
            finding.path
            for finding in validation.findings
            if isinstance(finding.path, str) and finding.path.startswith("tests/")
        )
        return scoped_paths

    @classmethod
    def _build_cancel_order_clean_context_feedback(
        cls,
        validation,
        *,
        validation_command: str = "",
    ) -> str:
        rule_ids = {finding.rule_id for finding in validation.findings}
        finding_paths = {finding.path for finding in validation.findings}
        scoped_test_paths = cls._cancel_order_guidance_test_paths(validation, validation_command)
        active_test_paths = [
            path
            for path in (
                "tests/integration/test_cancel_order_flow.py",
                "tests/integration/test_order_flow.py",
                "tests/services/test_order_service.py",
            )
            if path in scoped_test_paths
        ]
        guidance = [
            "Rewrite from a clean cancel-order scope: keep only valid cancel_order success semantics plus adjacent app regressions already exposed by the validation-command files.",
            "Do not generate another cancel_order rollback/failure/preserve-state subcase unless repository context shows a real failure seam on update_order or release_inventory.",
        ]
        if active_test_paths:
            guidance.append(
                "Keep "
                + ", ".join(active_test_paths)
                + " on the real service/repository entrypoints; do not invent mini harnesses or synthetic post-cancel exceptions."
            )
        if "tests/services/test_checkout_service.py" in scoped_test_paths:
            guidance.append(
                "If tests/services/test_checkout_service.py is failing on submit_order rollback, repair app/services/checkout_service.py, app/repositories/inventory_repository.py, and app/repositories/order_repository.py while keeping quote serializer/schema files frozen unless validation explicitly names a real quote response failure."
            )
        if rule_ids.intersection(
            {
                "cancel_failure_test_without_failure_seam",
                "cancel_order_wrong_failure_seam",
                "invented_failure_hook",
                "synthetic_cancel_rollback_test",
            }
        ):
            guidance.append(
                "Delete the invalid cancel_order failure-path subcase entirely and replace it with success-path assertions about released inventory, canceled status, and order_canceled audit events."
            )
        if rule_ids.intersection({"incorrect_fulfillment_policy_fallback", "missing_order_detail_projection_chain"}):
            guidance.append(
                "If the existing tests/services/test_order_service.py assertions now fail on warehouse_region, fulfillment_eta_days, audit_event_count, or audit_event_types, repair the order-detail projection chain in app/services/order_service.py, app/serializers/order_serializer.py, app/schemas/order.py, and app/policies/fulfillment_policy.py instead of adding more cancel tests."
            )
            guidance.append(
                "Freeze tests/integration/test_cancel_order_flow.py and tests/services/test_order_service.py during that order-detail repair. Keep the patch app-only unless validation explicitly shows a real test import typo you can fix without changing task intent."
            )
        if rule_ids.intersection({"local_imports_missing_symbol", "test_imports_missing_symbol", "test_undefined_names"}):
            guidance.append(
                "For audit assertions, import get_events from app.services.audit_service or list_events from app.repositories.audit_repository explicitly. Prefer pre-call vs post-call audit event assertions over reset_audit_events scaffolding; for this cancel_order task family, do not add reset_audit_events setup. Do not use bare list_events/reset_audit_events or invent helpers."
            )
        if "tests/services/test_order_service.py" in finding_paths and rule_ids.intersection(
            {
                "cancel_failure_test_without_failure_seam",
                "test_undefined_names",
                "test_imports_missing_symbol",
            }
        ):
            guidance.append(
                "In tests/services/test_order_service.py, keep the existing released_quantity and inventory-restoration coverage as the stable service-level baseline. If you still need audit coverage, add only one focused test such as test_cancel_order_records_audit_event and import get_events explicitly instead of creating another preserve-state variant."
            )
        if "tests/integration/test_order_flow.py" in scoped_test_paths and rule_ids.intersection(
            {"test_undefined_names", "test_imports_missing_symbol"}
        ):
            guidance.append(
                "In tests/integration/test_order_flow.py, preserve the existing submit_order rollback tests and imports. If you add cancel_order integration coverage, import cancel_order explicitly, assert status from the cancel_order return payload, and check inventory deltas with get_inventory_by_sku. Do not invent get_order_by_id or reset scaffolding."
            )
        return "Cancel-order clean-context reviewer:\n" + "\n".join(f"- {item}" for item in guidance)

    @classmethod
    def _should_try_submit_order_clean_context_rewrite(
        cls,
        task: str,
        task_type: str,
        validation,
        seeded_by_shape_issue: bool,
    ) -> bool:
        if task_type != "test_generation" or not has_submit_order_rollback_surface(task):
            return False
        if not validation.findings:
            return False
        current_shape_issue = cls._has_submit_order_shape_issue(validation)
        if not seeded_by_shape_issue and not current_shape_issue:
            return False
        for finding in validation.findings:
            if finding.rule_id == "task_response_field_missing":
                if finding.path not in cls.SUBMIT_ORDER_QUOTE_CONTRACT_PATHS:
                    return False
                continue
            if finding.rule_id == "stage_disallowed_file":
                if not finding.path.startswith("tests/"):
                    return False
                continue
            if finding.rule_id not in cls.SUBMIT_ORDER_REWRITE_RULE_IDS:
                return False
        return True

    @classmethod
    def _build_submit_order_clean_context_feedback(
        cls,
        validation,
        allowed_paths: set[str] | None,
        seeded_by_shape_issue: bool,
    ) -> str:
        rule_ids = {finding.rule_id for finding in validation.findings}
        guidance: list[str] = [
            "Rewrite the rollback tests from a clean scope: keep only the submit_order persistence-failure contract and drop unrelated quote/order-detail edits.",
            "Update both rollback target test files together, use set_fail_next_save(True), call submit_order(payload) directly, and assert inventory plus order-list state return to the pre-call baseline.",
        ]
        if seeded_by_shape_issue:
            guidance.append(
                "Keep the rollback tests on the submit_order entrypoint. Do not reintroduce manual reserve_inventory setup or direct save_order bypass while fixing the remaining failures."
            )
        if "submit_order_double_reserve_test" in rule_ids:
            guidance.append(
                "Remove every manual reserve_inventory setup before submit_order, including copied helper flows or comments that imply pre-reserving inventory."
            )
        if "submit_order_bypass_test" in rule_ids:
            guidance.append(
                "Do not call save_order directly or hand-build submitted order dictionaries in rollback tests. Route the failure through submit_order(payload) so reservation, persistence, and rollback stay in one path."
            )
        if rule_ids.intersection({"test_imports_missing_symbol", "test_undefined_names"}):
            guidance.append(
                "Import set_fail_next_save, list_orders, and get_inventory_by_sku explicitly from existing repository modules in the same rollback test files."
            )
        if rule_ids.intersection({"tests_only_with_app_clusters", "test_patch_does_not_expose_active_cluster"}):
            guidance.append(
                "Once the rollback tests stop double-reserving inventory, include app/services/checkout_service.py in the same patch if rollback app-code clusters are still active."
            )
        if "task_response_field_missing" in rule_ids:
            guidance.append(
                "Preserve the existing quote shipping_fee contract while editing checkout_service. Do not redesign build_quote, quote tests, serialize_quote, or CheckoutQuoteResponse during this rollback rewrite."
            )
        if "stage_disallowed_file" in rule_ids and allowed_paths is not None:
            guidance.append(
                "Current staged repair only allows these app-path edits on this retry: "
                + ", ".join(sorted(allowed_paths))
                + ". Drop disallowed test edits for this stage."
            )
        return "Rollback clean-context reviewer:\n" + "\n".join(f"- {item}" for item in guidance)

    @staticmethod
    def _has_submit_order_shape_issue(validation) -> bool:
        return any(
            finding.rule_id in {"submit_order_double_reserve_test", "submit_order_bypass_test"}
            for finding in validation.findings
        )

    @classmethod
    def _should_try_submit_order_quote_isolation_rewrite(
        cls,
        task: str,
        task_type: str,
        validation,
    ) -> bool:
        if task_type != "test_generation" or not has_submit_order_rollback_surface(task):
            return False
        if not validation.findings:
            return False
        return any(finding.rule_id in cls.SUBMIT_ORDER_QUOTE_ISOLATION_RULE_IDS for finding in validation.findings)

    @classmethod
    def _build_submit_order_quote_isolation_feedback(cls, validation) -> str:
        rule_ids = {finding.rule_id for finding in validation.findings}
        guidance = [
            "Freeze the quote path for this rollback task. Do not edit app/serializers/quote_serializer.py, app/schemas/checkout.py, or app/domain/checkout_quote.py unless validation shows a real quote failure.",
            "If you touch app/services/checkout_service.py on this retry, leave build_quote unchanged and edit submit_order only.",
            "Keep the repair scope on app/services/checkout_service.py, app/repositories/inventory_repository.py, and app/repositories/order_repository.py.",
        ]
        if "submit_order_quote_path_touched" in rule_ids:
            guidance.append(
                "Drop all quote contract edits from the patch and re-plan the rollback fix from the submit_order path only."
            )
        if "submit_order_quote_isolation_breach" in rule_ids:
            guidance.append(
                "Revert any checkout_service changes outside submit_order, including build_quote or quote-related imports and helper wiring."
            )
        return "Submit-order quote isolation rewrite:\n" + "\n".join(f"- {item}" for item in guidance)

    @classmethod
    def _should_try_quote_projection_clean_context_rewrite(
        cls,
        task: str,
        task_type: str,
        validation,
    ) -> bool:
        if task_type != "feature_add" or not has_quote_surface(task) or has_submit_order_rollback_surface(task):
            return False
        if not validation.findings:
            return False
        for finding in validation.findings:
            if finding.rule_id not in cls.QUOTE_PROJECTION_REWRITE_RULE_IDS:
                return False
            if finding.path not in cls.QUOTE_PROJECTION_FINDING_PATHS:
                return False
        return True

    @classmethod
    def _build_quote_projection_clean_context_feedback(cls, task: str, validation) -> str:
        guidance = [
            "Rewrite from a clean quote-contract scope: extend the existing checkout API/service tests for the requested field, then repair the quote projection path in the same patch.",
            "Update tests/api/test_checkout_api.py and tests/services/test_checkout_service.py together when you add quote-field coverage. Do not return a one-file test patch or an app-only patch that leaves the new field unvalidated.",
            "Update checkout_service output, serialize_quote, and CheckoutQuoteResponse together. Do not submit another tests-only patch when validation is still complaining about missing quote response fields.",
            "Keep the established subtotal, discount, shipping_fee, and final_total contract intact while adding the new field. Do not fix shipping_fee only and stop before adding the requested field.",
            "Do not touch pricing_service or app/domain/checkout_quote.py unless validation explicitly names pricing arithmetic drift or a helper-signature mismatch.",
        ]
        task_lower = task.lower()
        if "discount_amount" in task_lower or "discount breakdown" in task_lower:
            guidance.append(
                "For this discount_amount task, expose both shipping_fee and discount_amount through the quote projection path in one patch so the older quote assertions keep passing while the new field becomes available."
            )
            guidance.append(
                "Add discount_amount assertions to the existing API and service checkout tests in the same patch; do not keep retrying a shipping_fee-only repair."
            )
        return "Quote projection clean-context reviewer:\n" + "\n".join(f"- {item}" for item in guidance)

    @classmethod
    def _should_try_order_audit_projection_clean_context_rewrite(
        cls,
        task: str,
        task_type: str,
        validation,
    ) -> bool:
        return (
            task_type == "test_generation"
            and has_order_audit_projection_only_surface(task)
            and bool(validation.findings)
        )

    @classmethod
    def _build_order_audit_projection_clean_context_feedback(cls, validation) -> str:
        rule_ids = {finding.rule_id for finding in validation.findings}
        guidance = [
            "Rewrite from a clean order-audit scope: keep only audit_event_count and audit_event_types coverage, and drop unrelated cancel-order, warehouse_region, fulfillment ETA, or quote/checkout detours.",
            "Create or update both target files together: tests/api/test_order_audit_projection_api.py and tests/services/test_order_audit_projection_service.py.",
            "If app code must change, keep the repair scope on app/services/order_service.py, app/services/audit_service.py, app/repositories/audit_repository.py, app/serializers/order_serializer.py, and app/schemas/order.py.",
            "Freeze app/policies/fulfillment_policy.py, tests/api/test_orders_api.py, and tests/services/test_order_service.py for this rewrite unless the task itself explicitly asks for region or ETA behavior.",
            "Use existing audit helpers only: import get_events from app.services.audit_service or list_events from app.repositories.audit_repository. Do not invent cancel-order or audit helper seams.",
        ]
        if rule_ids.intersection(
            {
                "cancel_failure_test_without_failure_seam",
                "cancel_order_wrong_failure_seam",
                "invented_failure_hook",
                "synthetic_cancel_rollback_test",
            }
        ):
            guidance.append(
                "Remove any generated cancel_order rollback/preserve-state subcase from the audit projection files entirely. This task is not a cancel-order contract task."
            )
        if rule_ids.intersection({"task_response_field_missing", "missing_order_detail_projection_chain"}):
            guidance.append(
                "Ignore warehouse_region and fulfillment_eta_days noise for this rewrite. Only expose audit_event_count and audit_event_types through get_order_detail, serialize_order, and OrderResponse."
            )
        if rule_ids.intersection({"local_imports_missing_symbol", "test_imports_missing_symbol", "test_undefined_names"}):
            guidance.append(
                "Fix audit imports explicitly and keep the rest of the patch narrow. Do not fall back to tests/services/test_order_service.py or other generic order-detail fixtures."
            )
        return "Order-audit clean-context reviewer:\n" + "\n".join(f"- {item}" for item in guidance)

    @classmethod
    def _sanitize_order_audit_failure_context(cls, failure_context: str) -> str:
        kept_lines = [
            line
            for line in failure_context.splitlines()
            if not any(marker in line.lower() for marker in cls.ORDER_AUDIT_NOISE_MARKERS)
        ]
        return "\n".join(kept_lines).strip()

    def _build_failure_context(self, state: TaskState) -> str:
        pieces: list[str] = []
        quote_task_surface = has_quote_surface(state.task)
        criteria = extract_acceptance_criteria(state.task)
        validation_scope = extract_task_flag(state.task, "Validation scope")
        cross_subsystems = extract_task_flag(state.task, "Cross subsystems")
        rollback_required = extract_task_flag(state.task, "Requires state rollback")
        command_output = ""
        if state.command_result is not None:
            command_output = "\n".join(
                [
                    state.command_result.stdout or "",
                    state.command_result.stderr or "",
                ]
            ).lower()
        if criteria:
            pieces.append("Task acceptance criteria:\n" + "\n".join(f"- {item}" for item in criteria))
        if validation_scope:
            pieces.append(f"Validation scope: {validation_scope}")
        if cross_subsystems:
            pieces.append(f"Cross subsystems: {cross_subsystems}")
        if rollback_required:
            pieces.append(f"Requires state rollback: {rollback_required}")
        if state.failure_summary is not None:
            pieces.append(f"Failure summary: {state.failure_summary.summary}")
        if state.command_result is not None:
            clusters = self._failure_cluster_analyzer.analyze(state.task, command_output)
            cluster_context = self._failure_cluster_analyzer.render(clusters)
            if cluster_context:
                pieces.append(cluster_context)
            distilled_experiences = self._experience_distiller.distill(
                list(getattr(state, "patch_validation_results", []))
            )
            if distilled_experiences:
                pieces.append(
                    "Typed experience digest:\n"
                    + "\n".join(
                        f"- [{item.experience_id}] {item.summary}"
                        for item in distilled_experiences
                    )
                )
            repo_path = getattr(state, "repo_path", None)
            if isinstance(repo_path, Path):
                validation_feedback = "\n".join(
                    finding.message
                    for result in getattr(state, "patch_validation_results", [])
                    for finding in result.findings
                )
                runtime_evidence = self._runtime_evidence_builder.collect(
                    repo_path,
                    state.task,
                    command_output,
                    validation_feedback,
                )
                if runtime_evidence:
                    pieces.append(
                        "Runtime evidence:\n" + "\n".join(f"- {item}" for item in runtime_evidence)
                    )
            related_files = RepoPilotWorkflow._extract_failure_related_files(state.command_result)
            retry_guidance, used_layers, suppressions, used_entries = self._build_retry_memory_guidance(
                state,
                command_output,
                related_files,
                self._cluster_staged_repair.preflight_clusters(
                    state.task,
                    state.task_type,
                    [cluster.cluster_id for cluster in clusters],
                ),
            )
            if retry_guidance:
                pieces.append("Retry memory hints:\n" + "\n".join(f"- {item}" for item in retry_guidance))
            for layer in used_layers:
                if layer not in state.memory_layers_used:
                    state.memory_layers_used.append(layer)
            if used_entries:
                self._mark_memory_used(state, "retry", used_entries)
            for suppression in suppressions:
                if suppression not in state.memory_suppression_events:
                    state.memory_suppression_events.append(suppression)
            if related_files:
                pieces.append("Related failing files:\n" + "\n".join(f"- {path}" for path in related_files))
            if state.task_type == "feature_add":
                pieces.append(
                    "This is a feature_add task. Keep the requested feature, and absorb related regressions "
                    "surfaced by validation when they touch the same endpoint, service, schema, or formatter path."
                )
                pieces.append(
                    "If the requested behavior is not yet covered by the current validation command, add the smallest "
                    "realistic checks under the existing relevant test files so the feature is validated while you fix regressions."
                )
            if state.task_type == "bug_fix":
                pieces.append(
                    "This is a bug_fix task. Fix the requested root cause first, and absorb adjacent regressions "
                    "in the same repository, service, router, schema, formatter, or validation scope."
                )
                pieces.append(
                    "Do not abandon the requested root bug fix just because the latest failing assertion is in an adjacent area. "
                    "Keep the repository/service/api not-found behavior normalized while clearing any remaining formatter or serialization regression."
                )
                if rollback_required.lower() == "true":
                    pieces.append(
                        "This bug_fix is transactional. Preserve state consistency across repositories. "
                        "If save/update fails after inventory changes, restore inventory and avoid partial persisted state."
                    )
                lower_task = state.task.lower()
                if "rollback" in lower_task or "persistence fails" in lower_task:
                    pieces.append(
                        "Root-cause priority: rollback bug. Touch the checkout/order/inventory flow first. "
                        "Do not let quote-field regressions consume the entire retry if rollback is still unfixed."
                    )
                if "fallback" in lower_task or "fulfillment eta" in lower_task or "region" in lower_task:
                    pieces.append(
                        "Root-cause priority: fulfillment ETA fallback. Update the policy/serializer path first and only then absorb neighboring order-detail regressions."
                    )
                    pieces.append(
                        "After the fallback ETA is corrected, absorb remaining order-detail projection regressions such as missing audit_event_count by updating the order service, serializer, and schema together."
                    )
                    pieces.append(
                        "If audit_event_count is still missing, compute it from the existing audit events source and expose it through get_order_detail, serialize_order, and OrderResponse together."
                    )
                if RepoPilotWorkflow._should_use_order_detail_projection_mode(state.task, command_output):
                    pieces.append(
                        "Repair mode: response_projection_order_detail. Use this checklist in order: "
                        "1) read the existing source of the missing field, "
                        "2) aggregate it in get_order_detail, "
                        "3) expose it in serialize_order, "
                        "4) add it to OrderResponse / router response projection, "
                        "5) keep tests unchanged unless the task explicitly asks for test edits."
                    )
                if RepoPilotWorkflow._should_use_quote_contract_repair_mode(state.task, command_output):
                    pieces.append(
                        "Repair mode: quote_contract_repair. Use this checklist in order: "
                        "1) confirm the source values and seed/fixture assumptions for sku, tier, discount, shipping_fee, and final_total, "
                        "2) update checkout_service output, serialize_quote, and CheckoutQuoteResponse for missing response fields, "
                        "3) only touch app/domain/checkout_quote.py if the helper signature or final_total ownership actually needs to change, "
                        "4) if build_quote_summary already owns final_total, either keep that ownership or update the helper signature and all call sites together, "
                        "5) align pricing logic with the intended quote contract instead of weakening tests to fit current buggy output, "
                        "6) keep tests unchanged unless the task explicitly asks for test edits."
                    )
                if (
                    ("contract overreach" in lower_task or "wrong root cause" in lower_task)
                    and (quote_task_surface or "pricing" in lower_task)
                    and ("shipping_fee" in command_output or "keyerror" in command_output)
                ):
                    pieces.append(
                        "Suppression mode: quote policy without contract overreach. Keep the pricing/tier policy root cause fixed, "
                        "but preserve existing quote response fields required by validation. If shipping_fee is missing, make the smallest "
                        "projection-preserving fix in checkout_service, serialize_quote, or CheckoutQuoteResponse; do not redesign the response contract."
                    )
                    pieces.append(
                        "Schema synchronization rule: if serialize_quote returns shipping_fee or another quote field, app/schemas/checkout.py "
                        "CheckoutQuoteResponse must declare the same field. FastAPI response_model filtering can drop serializer fields that are not in the schema."
                    )
            if state.task_type == "test_generation":
                pieces.append(
                    "This is a test_generation task. Keep assertions aligned with the target behavior from the task. "
                    "Do not rewrite tests to match a buggy current implementation."
                )
                pieces.append(
                    "Create or update the requested test files first when they are part of the task. "
                    "Do not ignore missing test files just because an existing neighboring test file is already failing."
                )
                pieces.append(
                    "When the repository already has tests/conftest.py fixtures or a shared app/client entrypoint, reuse that path in generated tests. "
                    "Do not create bypass API tests with TestClient(router) or alternate app wiring."
                )
                if rollback_required.lower() == "true":
                    pieces.append(
                        "For transactional test_generation tasks, assertions must cover state rollback or release behavior, "
                        "not just the happy path."
                    )
                lower_task = state.task.lower()
                if (
                    "submit_order" in lower_task
                    and ("rollback" in lower_task or "persistence" in lower_task)
                ) or "submit_order_rollback" in command_output:
                    pieces.append(
                        "Submit-order rollback retry scope: keep the root-cause chain focused on "
                        "checkout_service.submit_order, inventory_repository, and order_repository."
                    )
                    pieces.append(
                        "Correct rollback test shape: capture inventory and order-list state before the call, "
                        "call set_fail_next_save(True), call submit_order(payload), assert it raises the persistence failure, "
                        "then assert inventory availability and order list are restored to the pre-call state."
                    )
                    pieces.append(
                        "Do not manually call reserve_inventory before submit_order in rollback tests. "
                        "submit_order owns the reservation; pre-reserving inventory double-reserves and creates an invalid expected value."
                    )
                    pieces.append(
                        "If the generated test already double-reserves inventory, rewrite that test to call submit_order directly. "
                        "If the test does not double-reserve and inventory still stays lower after a failed save, fix app/services/checkout_service.py "
                        "so it releases the reserved inventory and does not append or persist a partial order."
                    )
                if quote_task_surface:
                    quote_repair_suppressed = self._is_memory_suppressed(
                        state,
                        "memory_quote_contract_repair",
                    )
                    pieces.append(
                        "Quote test-generation priority: keep discount, shipping_fee, and final_total bound together. "
                        "If shipping_fee is missing, update quote schema/serializer/service together instead of only tweaking pricing or tests."
                    )
                    if quote_repair_suppressed:
                        pieces.append(
                            "Suppression mode: quote_contract_repair memory is disabled for this test_generation retry. "
                            "Use only the current validation failure, existing checkout tests, seed fixtures, and the quote arithmetic rule; "
                            "do not follow broad quote repair memory or redesign the quote contract."
                        )
                    pieces.append(
                        "If the current failure is a quote KeyError, missing response field, or CheckoutQuoteResponse/schema mismatch, "
                        "the retry patch must modify the application quote contract path as needed. Do not submit another tests-only patch."
                    )
                    pieces.append(
                        "For API payload missing-field failures, inspect and update the response projection path first: "
                        "quote_serializer and CheckoutQuoteResponse schema. Do not patch only checkout_service if the serializer/schema can still drop the field."
                    )
                    pieces.append(
                        "If FastAPI/Pydantic reports string_type for quote money fields, keep the public contract as formatted strings "
                        "for subtotal, discount, shipping_fee, and final_total. Do not switch existing quote tests or response schemas to floats."
                    )
                    pieces.append(
                        "If you change how checkout_service calls build_quote_summary or computes final_total, keep app/domain/checkout_quote.py and the service call signature consistent in the same patch."
                    )
                    pieces.append(
                        "Distinguish target behavior from current behavior: use repository fixtures and pricing rules to infer the intended quote contract, "
                        "then make pricing_service, checkout_service, quote_serializer, and CheckoutQuoteResponse agree on that contract."
                    )
                    pieces.append(
                        "Read the existing checkout API/service tests and app/data/seed.py or catalog fixtures before deciding tier-specific assertions. "
                        "Do not anchor new tests to invented discounts or totals that drift from the seeded product prices."
                    )
                    pieces.append(
                        "Use seeded product prices plus the existing standard/gold quote expectations to infer any new tier values. "
                        "Do not simply copy the current pricing_service percentage when it conflicts with the established quote contract."
                    )
                    pieces.append(
                        "Treat existing passing standard/gold quote assertions as anchors. "
                        "Do not rewrite already-established shipping_fee presence or final_total semantics while adding a new tier."
                    )
                    pieces.append(
                        "Once subtotal, discount, and shipping_fee are fixed, derive final_total from the same quote formula. "
                        "Do not guess a standalone final_total or copy another tier's total."
                    )
                    pieces.append(
                        "Use the repository's quote formula exactly: final_total = subtotal - discount + shipping_fee."
                    )
                    pieces.append(
                        "Arithmetic sanity check: before keeping a quote assertion, convert subtotal, discount, shipping_fee, and final_total back to numbers and verify "
                        "final_total == subtotal - discount + shipping_fee exactly."
                    )
                    if (
                        not quote_repair_suppressed
                        and RepoPilotWorkflow._should_use_quote_contract_repair_mode(state.task, command_output)
                    ):
                        pieces.append(
                            "Repair mode: quote_contract_repair. Use this checklist in order: "
                            "1) read tests/conftest.py plus existing checkout API/service tests to reuse the standard client/app entrypoint, "
                            "2) read app/data/seed.py or catalog fixtures before deciding tier-specific quote values, "
                            "3) infer new tier values from seeded prices plus existing standard/gold quote expectations before editing assertions, "
                            "4) create or extend the requested tests for the target tier behavior, "
                            "5) verify discount, shipping_fee, and final_total are computed from the same pricing contract, "
                            "6) keep build_quote_summary and checkout_service signatures aligned; if the helper owns final_total, do not patch only the call site, "
                            "7) preserve already-established quote fields and passing standard/gold expectations as anchors, "
                            "8) derive final_total directly from subtotal, discount, and shipping_fee using subtotal - discount + shipping_fee, "
                            "9) run an arithmetic sanity check on the asserted quote numbers before keeping them, "
                            "10) project the quote fields through serialize_quote and CheckoutQuoteResponse together, "
                            "11) only edit tests when the task explicitly requires test changes beyond the requested coverage."
                        )
                if "cancel" in lower_task and "order" in lower_task:
                    pieces.append(
                        "Cancel-order test-generation retry scope: stop adding duplicate tests once the target behavior is covered. "
                        "Fix application code exposed by the validation command instead of weakening or multiplying assertions."
                    )
                    pieces.append(
                        "When editing tests/integration/test_order_flow.py for cancel-order coverage, preserve the existing submit_order rollback imports and test bodies. Append focused cancel_order coverage instead of rewriting submit_order tests or dropping imports such as set_fail_next_save."
                    )
                    pieces.append(
                        "Known validation clusters for this task: "
                        "1) checkout quote shipping_fee must be projected through serialize_quote and CheckoutQuoteResponse, "
                        "2) submit_order must rollback inventory if save_order or later persistence fails, "
                        "3) get_order_detail must expose audit_event_count, audit_event_types, warehouse_region, and correct fulfillment_eta_days, "
                        "4) cancel_order must release reserved inventory, mark the order canceled, and record an order_canceled audit event."
                    )
                    pieces.append(
                        "Do not solve cancel-order failures by editing tests/services/test_checkout_service.py or existing order-detail tests. "
                        "Those failures are app-code regressions in the validation command."
                    )
                    pieces.append(
                        "If generated tests call cancel_order successfully and then raise a synthetic exception after the function returns, rewrite those tests. "
                        "That is not a valid rollback trigger: successful cancel_order should keep inventory released, order canceled, and audit recorded. "
                        "Rollback tests must use real repository/service failure hooks, or be removed if no such hook exists."
                    )
                    pieces.append(
                        "Do not invent repository failure hooks such as set_fail_next_release. If no existing hook is available for cancel_order internals, "
                        "remove that rollback subcase instead of adding fake repository APIs."
                    )
                    pieces.append(
                        "If test_submit_order_surfaces_persistence_failure still fails, update app/services/checkout_service.py so submit_order releases reserved inventory when save_order or later persistence work fails."
                    )
                    pieces.append(
                        "If test_checkout_service still fails on shipping_fee, update app/serializers/quote_serializer.py and app/schemas/checkout.py; do not edit the checkout tests."
                    )
                if "order" in lower_task and "detail" in lower_task:
                    pieces.append(
                        "Order-detail test-generation retry scope: if validation already has failing order-detail projection assertions, "
                        "fix the application projection path instead of adding more tests."
                    )
                    pieces.append(
                        "Use the existing order API/service entrypoints. Keep quote-specific fields such as subtotal, discount, shipping_fee, and final_total out of order tests."
                    )
                    pieces.append(
                        "Repair order-detail projection through get_order_detail, serialize_order, OrderResponse, audit lookup, and fulfillment_policy together. "
                        "Do not delete existing response classes such as CancelOrderResponse."
                    )
            pieces.append(
                "Retry goal: make the entire validation command pass. "
                "If remaining failures are in related files, fix them instead of editing tests to hide the problem."
            )
            if state.command_result.stderr.strip():
                pieces.append("stderr:\n" + state.command_result.stderr.strip())
            if state.command_result.stdout.strip():
                pieces.append("stdout:\n" + state.command_result.stdout.strip())
        return self._render_bounded_retry_workspace(pieces)

    @staticmethod
    def _render_bounded_retry_workspace(pieces: list[str]) -> str:
        if not pieces:
            return ""

        stable_contract: list[str] = []
        verified_facts: list[str] = []
        forbidden_branches: list[str] = []
        raw_validation_output: list[str] = []

        for piece in pieces:
            if piece.startswith(("stdout:\n", "stderr:\n")):
                raw_validation_output.append(piece)
                continue
            if piece.startswith(
                (
                    "Failure summary:",
                    "Failure clusters and repair suggestions:",
                    "Typed experience digest:",
                    "Runtime evidence:",
                    "Retry memory hints:",
                    "Related failing files:",
                )
            ):
                verified_facts.append(piece)
                continue
            lowered = piece.lower()
            if piece.startswith("Suppression mode:") or piece.startswith("Do not ") or any(
                token in lowered
                for token in (
                    "do not ",
                    "forbidden",
                    "stop adding duplicate tests",
                    "must not",
                )
            ):
                forbidden_branches.append(piece)
                continue
            stable_contract.append(piece)

        sections: list[str] = []
        if stable_contract:
            sections.append("Stable Contract:\n" + "\n\n".join(stable_contract))
        if verified_facts:
            sections.append("Verified Current Facts:\n" + "\n\n".join(verified_facts))
        if forbidden_branches:
            sections.append("Forbidden Branches:\n" + "\n\n".join(forbidden_branches))
        if raw_validation_output:
            sections.append("Raw Validation Output:\n" + "\n\n".join(raw_validation_output))
        return "\n\n".join(sections)

    def _build_retry_memory_guidance(
        self,
        state: TaskState,
        command_output: str,
        related_files: list[str],
        active_clusters: list[str],
    ) -> tuple[list[str], list[str], list[object], list[str]]:
        memory_decision = getattr(state, "memory_decision", None)
        if self._memory_store is None or memory_decision is None:
            return [], [], [], []
        return self._memory_store.build_retry_guidance(
            memory_decision,
            task=state.task,
            task_type=state.task_type,
            command_output=command_output,
            modified_files=list(state.patch_result.files if state.patch_result is not None else []),
            related_files=related_files,
            active_clusters=active_clusters,
        )

    @staticmethod
    def _mark_memory_used(state: TaskState, stage: str, entry_ids: list[str]) -> None:
        if stage not in state.memory_influence_stages:
            state.memory_influence_stages.append(stage)
        if stage not in state.memory_layers_used:
            state.memory_layers_used.append(stage)
        for entry_id in entry_ids:
            if entry_id and entry_id not in state.memory_entries_used:
                state.memory_entries_used.append(entry_id)

    def _active_cluster_ids(self, state: TaskState) -> list[str]:
        if state.command_result is None:
            return []
        command_output = "\n".join(
            [
                state.command_result.stdout or "",
                state.command_result.stderr or "",
            ]
        ).lower()
        observed_clusters = [
            cluster.cluster_id
            for cluster in self._failure_cluster_analyzer.analyze(state.task, command_output)
        ]
        return self._cluster_staged_repair.preflight_clusters(
            state.task,
            state.task_type,
            observed_clusters,
        )

    @staticmethod
    def _is_memory_suppressed(state: TaskState, entry_id: str) -> bool:
        return any(event.entry_id == entry_id for event in getattr(state, "memory_suppression_events", []))

    def _select_repair_stage(
        self,
        state: TaskState,
        active_clusters: list[str],
        completed_repair_stages: set[str] | None = None,
    ) -> RepairStage | None:
        completed = completed_repair_stages or set()
        normalized_active_clusters = active_clusters
        if self._should_use_submit_order_app_first_stage(state.task, state.task_type, active_clusters):
            stage_id = "submit_order_rollback"
            if stage_id in completed:
                return None
            return self._cluster_staged_repair.STAGES[stage_id]
        if not self._cluster_staged_repair.should_stage(state.task, state.task_type, normalized_active_clusters):
            return None
        return self._cluster_staged_repair.select_next_stage(normalized_active_clusters, completed)

    def _has_pending_repair_stage(
        self,
        state: TaskState,
        active_clusters: list[str],
        completed_repair_stages: set[str],
    ) -> bool:
        normalized_active_clusters = active_clusters
        if self._should_use_submit_order_app_first_stage(state.task, state.task_type, active_clusters):
            return "submit_order_rollback" not in completed_repair_stages
        if not self._cluster_staged_repair.should_stage(state.task, state.task_type, normalized_active_clusters):
            return False
        return self._cluster_staged_repair.select_next_stage(
            normalized_active_clusters,
            completed_repair_stages,
        ) is not None

    @staticmethod
    def _should_use_submit_order_app_first_stage(
        task: str,
        task_type: str,
        active_clusters: list[str],
    ) -> bool:
        return (
            task_type == "test_generation"
            and has_submit_order_rollback_surface(task)
            and "submit_order_rollback" in active_clusters
        )

    @classmethod
    def _validation_command_for_repair_stage(
        cls,
        state: TaskState,
        repair_stage: RepairStage,
        base_validation_command: str,
    ) -> str:
        if cls._should_use_submit_order_app_first_stage(
            state.task,
            state.task_type,
            [repair_stage.stage_id],
        ):
            return base_validation_command
        return repair_stage.validation_command

    @classmethod
    def _active_clusters_for_repair_stage(
        cls,
        state: TaskState,
        repair_stage: RepairStage,
        active_clusters: list[str],
    ) -> list[str]:
        if not cls._should_use_submit_order_app_first_stage(state.task, state.task_type, active_clusters):
            return active_clusters
        return [cluster for cluster in active_clusters if cluster != "quote_projection"]

    @classmethod
    def _sanitize_failure_context_for_repair_stage(
        cls,
        state: TaskState,
        failure_context: str,
        repair_stage: RepairStage,
    ) -> str:
        noise_markers = cls._noise_markers_for_repair_stage(state, repair_stage)
        if not noise_markers:
            return failure_context
        kept_lines = [
            line
            for line in failure_context.splitlines()
            if not any(marker in line.lower() for marker in noise_markers)
        ]
        sanitized = "\n".join(kept_lines).strip()
        return sanitized or repair_stage.guidance

    @classmethod
    def _noise_markers_for_repair_stage(
        cls,
        state: TaskState,
        repair_stage: RepairStage,
    ) -> tuple[str, ...]:
        if cls._should_use_submit_order_app_first_stage(
            state.task,
            state.task_type,
            [repair_stage.stage_id],
        ):
            return cls.SUBMIT_ORDER_QUOTE_NOISE_MARKERS
        task_lower = state.task.lower()
        is_cancel_order_test_generation = (
            state.task_type == "test_generation"
            and "cancel" in task_lower
            and "order" in task_lower
        )
        if not is_cancel_order_test_generation:
            return ()
        if repair_stage.stage_id == "submit_order_rollback":
            return cls.CANCEL_ORDER_SUBMIT_STAGE_NOISE_MARKERS
        if repair_stage.stage_id == "order_detail_projection":
            return cls.CANCEL_ORDER_ORDER_DETAIL_STAGE_NOISE_MARKERS
        return ()

    def _filter_contexts_for_repair_stage(
        self,
        repo: Path,
        contexts: dict[str, object],
        repair_stage: RepairStage,
    ) -> dict[str, object]:
        filtered = {
            rel_path: snippet
            for rel_path, snippet in contexts.items()
            if rel_path in repair_stage.allowed_paths
        }
        ordered: dict[str, object] = {}
        for rel_path in repair_stage.context_paths:
            abs_path = repo / rel_path
            if abs_path.exists():
                ordered[rel_path] = read_file(str(abs_path), 1, self._config.max_file_lines)
        for rel_path, snippet in filtered.items():
            if rel_path not in ordered:
                ordered[rel_path] = snippet
        return ordered

    @staticmethod
    def _should_use_order_detail_projection_mode(task: str, command_output: str) -> bool:
        task_lower = task.lower()
        return (
            "order detail" in task_lower
            or "audit_event_count" in task_lower
            or (
                "orders" in task_lower
                and (
                    "audit_event_count" in command_output
                    or "keyerror" in command_output
                    or "response_model" in command_output
                )
            )
        )

    @staticmethod
    def _should_use_quote_contract_repair_mode(task: str, command_output: str) -> bool:
        task_lower = task.lower()
        if "contract overreach" in task_lower or "wrong root cause" in task_lower:
            return False
        quote_failure = any(
            signal in command_output
            for signal in (
                "shipping_fee",
                "customer_tier",
                "build_quote_summary",
                "final_total",
                "checkoutquoteresponse",
                "unexpected keyword argument 'final_total'",
                "unknown sku",
                "discount",
                "gold",
                "silver",
                "platinum",
            )
        )
        return quote_failure

    def _refresh_retry_contexts(self, repo: Path, state: TaskState) -> dict[str, object]:
        refreshed: dict[str, object] = {}
        candidate_files: list[str] = []
        for rel_path in state.selected_files:
            if rel_path not in candidate_files:
                candidate_files.append(rel_path)
        for rel_path in extract_relevant_files(state.task):
            if rel_path not in candidate_files:
                candidate_files.append(rel_path)
        if state.command_result is not None:
            for rel_path in self._extract_failure_related_files(state.command_result):
                if rel_path not in candidate_files:
                    candidate_files.append(rel_path)
            for rel_path in self._infer_semantic_failure_files(state.command_result):
                if rel_path not in candidate_files:
                    candidate_files.append(rel_path)
            command_output = "\n".join(
                [
                    state.command_result.stdout or "",
                    state.command_result.stderr or "",
                ]
            ).lower()
            for rel_path in self._failure_cluster_analyzer.required_files(
                self._failure_cluster_analyzer.analyze(state.task, command_output)
            ):
                if rel_path not in candidate_files:
                    candidate_files.append(rel_path)

        for rel_path in candidate_files[: self._config.max_search_hits]:
            abs_path = repo / rel_path
            if not abs_path.exists():
                continue
            refreshed[rel_path] = read_file(str(abs_path), 1, self._config.max_file_lines)
        return refreshed

    @staticmethod
    def _extract_failure_related_files(command_result: object) -> list[str]:
        output = "\n".join(
            [
                getattr(command_result, "stdout", "") or "",
                getattr(command_result, "stderr", "") or "",
            ]
        )
        matches = re.findall(r"((?:app|tests)/[A-Za-z0-9_./-]+\.py):\d+", output)
        related_files: list[str] = []
        for path in matches:
            if path not in related_files:
                related_files.append(path)
        return related_files

    @staticmethod
    def _infer_semantic_failure_files(command_result: object) -> list[str]:
        output = "\n".join(
            [
                getattr(command_result, "stdout", "") or "",
                getattr(command_result, "stderr", "") or "",
            ]
        ).lower()
        inferred: list[str] = []

        def add(path: str) -> None:
            if path not in inferred:
                inferred.append(path)

        if "item[\"price\"]" in output or "format_price" in output or "'15.00'" in output or "\"15.00\"" in output:
            add("app/utils/formatters.py")
            add("app/services/item_service.py")
            add("app/repositories/item_repository.py")
            add("tests/services/test_item_service.py")
            add("tests/api/test_items_api.py")
        if "item[\"stock\"]" in output or "default stock" in output:
            add("app/schemas/item.py")
            add("app/services/item_service.py")
        if "duplicate" in output or "already exists" in output:
            add("app/services/item_service.py")
        if "valueerror" in output or "indexerror" in output or "missing item" in output or "404" in output:
            add("app/repositories/item_repository.py")
            add("app/services/item_service.py")
            add("app/api/routers/items.py")
            add("tests/api/test_items_api.py")
            add("tests/repositories/test_item_repository.py")
        if "sort_by" in output or "category filter" in output or "filtering" in output or "repository_list_items" in output:
            add("app/repositories/item_repository.py")
            add("app/services/item_service.py")
            add("app/api/routers/items.py")
            add("tests/repositories/test_item_repository.py")
            add("tests/api/test_items_api.py")
        if "display_name" in output or "build_display_name" in output:
            add("app/utils/formatters.py")
            add("app/schemas/item.py")
            add("app/services/item_service.py")
        if "shipping_fee" in output or "checkoutquoteresponse" in output or "not subscriptable" in output:
            add("tests/conftest.py")
            add("app/main.py")
            add("app/domain/checkout_quote.py")
            add("app/services/checkout_service.py")
            add("app/serializers/quote_serializer.py")
            add("app/schemas/checkout.py")
            add("app/data/seed.py")
            add("tests/api/test_checkout_api.py")
            add("tests/services/test_checkout_service.py")
            add("tests/api/test_checkout_tiers_api.py")
            add("tests/services/test_checkout_tier_service.py")
        if "unknown sku" in output or "a123" in output:
            add("app/repositories/catalog_repository.py")
            add("app/services/checkout_service.py")
            add("tests/api/test_checkout_tiers_api.py")
            add("tests/services/test_checkout_tier_service.py")
        if "customer_tier" in output or "gold" in output or "silver" in output or "platinum" in output:
            add("tests/conftest.py")
            add("app/main.py")
            add("app/domain/checkout_quote.py")
            add("app/services/pricing_service.py")
            add("app/services/checkout_service.py")
            add("app/serializers/quote_serializer.py")
            add("app/data/seed.py")
            add("tests/api/test_checkout_api.py")
            add("tests/services/test_checkout_service.py")
            add("tests/api/test_checkout_tiers_api.py")
            add("tests/services/test_checkout_tier_service.py")
        if "build_quote_summary" in output or "unexpected keyword argument 'final_total'" in output:
            add("tests/conftest.py")
            add("app/main.py")
            add("app/domain/checkout_quote.py")
            add("app/services/checkout_service.py")
            add("app/serializers/quote_serializer.py")
            add("app/schemas/checkout.py")
            add("app/api/routers/checkout.py")
            add("app/services/pricing_service.py")
            add("app/data/seed.py")
            add("tests/api/test_checkout_api.py")
            add("tests/services/test_checkout_service.py")
            add("tests/api/test_checkout_tiers_api.py")
            add("tests/services/test_checkout_tier_service.py")
        if "audit_event_count" in output:
            add("app/services/audit_service.py")
            add("app/repositories/audit_repository.py")
            add("app/api/routers/orders.py")
            add("app/services/order_service.py")
            add("app/serializers/order_serializer.py")
            add("app/schemas/order.py")
            add("tests/api/test_orders_api.py")
            add("tests/services/test_order_service.py")
        if "fulfillment_eta_days" in output or "warehouse_region" in output or "region fallback" in output:
            add("app/policies/fulfillment_policy.py")
            add("app/services/order_service.py")
            add("app/serializers/order_serializer.py")
            add("tests/api/test_orders_api.py")
            add("tests/services/test_order_service.py")
        if "order persistence failed" in output or "reserved inventory" in output or "available" in output and "before" in output:
            add("app/services/checkout_service.py")
            add("app/repositories/inventory_repository.py")
            add("app/repositories/order_repository.py")
            add("tests/integration/test_order_flow.py")
            add("tests/services/test_checkout_service.py")
        if "order_canceled" in output or "released_quantity" in output or "cancel order" in output:
            add("app/services/order_service.py")
            add("app/services/audit_service.py")
            add("app/repositories/inventory_repository.py")
            add("app/repositories/order_repository.py")
            add("tests/integration/test_cancel_order_flow.py")
            add("tests/services/test_order_service.py")

        return inferred
