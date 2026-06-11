from __future__ import annotations

import random
from pathlib import Path

from app.memory.catalog import MemoryCatalog
from app.memory.models import MemoryDecision, MemoryEntry, MemorySuppressionEvent, TaskSignals
from app.memory.policy import MemoryPolicy
from app.memory.router import MemoryRouter


class MemoryStore:
    MAX_COMPACT_ENTRIES = 2
    MAX_COMPACT_FILES_PER_ENTRY = 2
    MAX_COMPACT_SEARCH_QUERIES_PER_ENTRY = 2
    MAX_COMPACT_PLANNER_HINTS_PER_ENTRY = 1
    MAX_COMPACT_RETRY_HINTS_PER_ENTRY = 2

    def __init__(self, root_dir: Path):
        self._catalog = MemoryCatalog(root_dir)
        self._router = MemoryRouter(self._catalog)
        self._policy = MemoryPolicy(self._catalog)

    @property
    def catalog(self) -> MemoryCatalog:
        return self._catalog

    def build_task_signals(self, task: str, repo_files: list[str]) -> TaskSignals:
        return self._router.build_task_signals(task, repo_files)

    def route(self, task: str, signals: TaskSignals) -> MemoryDecision:
        return self._router.route(task, signals)

    def route_for_mode(
        self,
        task: str,
        signals: TaskSignals,
        *,
        mode: str = "router",
        oracle_entry_ids: list[str] | None = None,
        random_seed: int = 0,
        random_count: int = 2,
    ) -> MemoryDecision:
        if mode == "router":
            return self._compact_router_decision(self.route(task, signals), task, signals)
        if mode == "off":
            return MemoryDecision()
        if mode == "conventions":
            base = self.route(task, signals)
            convention_ids = [
                entry_id
                for entry_id in base.candidate_entries
                if self._entry_by_id(entry_id) is not None
                and self._entry_by_id(entry_id).layer == "repo_conventions"  # type: ignore[union-attr]
            ]
            return self._decision_from_entries(convention_ids, task, signals, mode="conventions")
        if mode == "oracle":
            return self._decision_from_entries(oracle_entry_ids or [], task, signals, mode="oracle")
        if mode == "oracle_compact":
            return self._decision_from_entries(
                oracle_entry_ids or [],
                task,
                signals,
                mode="oracle_compact",
                compact=True,
            )
        if mode == "random":
            candidates = [
                entry.id for entry in self._catalog.entries
                if signals.task_type in entry.task_types or not entry.task_types
            ]
            rng = random.Random(f"{random_seed}:{signals.task_type}:{task[:120]}")
            chosen = rng.sample(candidates, k=min(max(random_count, 0), len(candidates)))
            return self._decision_from_entries(chosen, task, signals, mode="random")
        raise ValueError(f"Unknown memory mode: {mode}")

    def build_planner_payload(self, decision: MemoryDecision) -> dict[str, list[str] | str]:
        return self._policy.build_planner_payload(decision)

    def prioritize_context_files(
        self,
        decision: MemoryDecision,
        selected_files: list[str],
        relevant_files: list[str],
    ) -> list[str]:
        return self._policy.build_context_priorities(decision, selected_files, relevant_files)

    def build_retry_guidance(
        self,
        decision: MemoryDecision,
        *,
        task: str,
        task_type: str,
        command_output: str,
        modified_files: list[str],
        related_files: list[str],
        active_clusters: list[str] | None = None,
    ) -> tuple[list[str], list[str], list[MemorySuppressionEvent], list[str]]:
        return self._policy.build_retry_guidance(
            decision,
            task=task,
            task_type=task_type,
            command_output=command_output,
            modified_files=modified_files,
            related_files=related_files,
            active_clusters=active_clusters or [],
        )

    def _decision_from_entries(
        self,
        entry_ids: list[str],
        task: str,
        signals: TaskSignals,
        *,
        mode: str,
        compact: bool = False,
    ) -> MemoryDecision:
        entries = [entry for entry_id in entry_ids if (entry := self._entry_by_id(entry_id)) is not None]
        if compact:
            return self._build_compact_decision(entries, mode=mode)
        layer_hits: dict[str, list[str]] = {}
        for entry in entries:
            layer_hits.setdefault(entry.layer, []).append(entry.id)
        task_family = next((entry.task_family for entry in entries if entry.task_family), "")
        low_risk_entries = [
            entry
            for entry in entries
            if entry.risk_level != "high" and entry.activation_stage in {"planner", "context"}
        ]
        suggested_file_entries = entries if mode in {"oracle", "random"} else low_risk_entries
        planner_entry_ids = self._dedupe(
            entry.id
            for entry in low_risk_entries
            if entry.planner_hints or entry.search_queries or (entry.task_family and entry.task_family == task_family)
        )
        context_entry_ids = self._dedupe(entry.id for entry in suggested_file_entries if entry.suggested_files)
        retry_entry_ids = self._dedupe(
            entry.id
            for entry in entries
            if entry.layer in {"repo_patterns", "failure_lessons"}
        )
        return MemoryDecision(
            task_family=task_family,
            enabled_layers=self._dedupe(entry.layer for entry in low_risk_entries),
            candidate_entries=[entry.id for entry in entries],
            allowed_entries=[entry.id for entry in entries],
            planner_entry_ids=planner_entry_ids,
            context_entry_ids=context_entry_ids,
            retry_entry_ids=retry_entry_ids,
            matched_entries=[entry.id for entry in entries],
            matched_pattern_ids=[entry.id for entry in entries if entry.layer == "repo_patterns"],
            matched_convention_ids=[entry.id for entry in entries if entry.layer in {"repo_conventions", "testing_conventions"}],
            matched_failure_lesson_ids=[entry.id for entry in entries if entry.layer == "failure_lessons"],
            score_by_entry={entry.id: 100 for entry in entries},
            evidence_by_entry={entry.id: ["oracle"] if mode == "oracle" else [] for entry in entries},
            risk_by_entry={entry.id: entry.risk_level for entry in entries},
            activation_stage_by_entry={entry.id: entry.activation_stage for entry in entries},
            suggested_files=self._dedupe(path for entry in suggested_file_entries for path in entry.suggested_files),
            suggested_search_queries=self._dedupe(query for entry in suggested_file_entries for query in entry.search_queries),
            planner_hints=self._dedupe(hint for entry in low_risk_entries for hint in entry.planner_hints)[:4],
            retry_hints=[],
            retry_hints_by_entry={},
            suppressed_entries=[],
            suppression_reasons=[],
            layer_hits=layer_hits,
        )

    def _build_compact_decision(
        self,
        entries: list[MemoryEntry],
        *,
        mode: str,
    ) -> MemoryDecision:
        candidate_entries = [entry.id for entry in entries]
        if not entries:
            return MemoryDecision(candidate_entries=candidate_entries)

        selected_entries = self._select_compact_entries(entries)
        selected_ids = [entry.id for entry in selected_entries]
        suppressed_entries = [entry.id for entry in entries if entry.id not in selected_ids]
        suppression_reasons = [
            f"{entry_id} suppressed because oracle_compact keeps at most {self.MAX_COMPACT_ENTRIES} compact entries"
            for entry_id in suppressed_entries
        ]
        risk_by_entry = {entry.id: entry.risk_level for entry in entries}
        activation_stage_by_entry = {entry.id: entry.activation_stage for entry in entries}
        evidence_by_entry = {
            entry.id: [mode] if entry.id in selected_ids else []
            for entry in entries
        }
        score_by_entry = {
            entry.id: 100 if entry.id in selected_ids else 0
            for entry in entries
        }
        layer_hits: dict[str, list[str]] = {}
        enabled_layers: list[str] = []
        planner_entry_ids: list[str] = []
        context_entry_ids: list[str] = []
        retry_entry_ids: list[str] = []
        retry_hints_by_entry: dict[str, list[str]] = {}
        task_family = ""
        suggested_files: list[str] = []
        suggested_search_queries: list[str] = []
        planner_hints: list[str] = []

        for entry in selected_entries:
            layer_hits.setdefault(entry.layer, []).append(entry.id)
            planner_or_context_allowed = entry.risk_level != "high" and entry.activation_stage in {"planner", "context"}
            compact_files = (
                entry.suggested_files[: self.MAX_COMPACT_FILES_PER_ENTRY]
                if planner_or_context_allowed
                else []
            )
            compact_queries = (
                entry.search_queries[: self.MAX_COMPACT_SEARCH_QUERIES_PER_ENTRY]
                if planner_or_context_allowed
                else []
            )
            compact_planner_hints = (
                entry.planner_hints[: self.MAX_COMPACT_PLANNER_HINTS_PER_ENTRY]
                if planner_or_context_allowed and entry.risk_level == "low"
                else []
            )
            compact_retry_hints = entry.retry_hints[: self.MAX_COMPACT_RETRY_HINTS_PER_ENTRY]

            planner_contributes = False
            if planner_or_context_allowed and not task_family and entry.task_family:
                task_family = entry.task_family
                planner_contributes = True
            if compact_queries:
                suggested_search_queries.extend(compact_queries)
                planner_contributes = True
            if compact_planner_hints:
                planner_hints.extend(compact_planner_hints)
                planner_contributes = True
            if planner_contributes and entry.id not in planner_entry_ids:
                planner_entry_ids.append(entry.id)
            if compact_files:
                suggested_files.extend(compact_files)
                if entry.id not in context_entry_ids:
                    context_entry_ids.append(entry.id)
            if compact_retry_hints and entry.id not in retry_entry_ids:
                retry_entry_ids.append(entry.id)
                retry_hints_by_entry[entry.id] = compact_retry_hints
            if planner_or_context_allowed and entry.layer not in enabled_layers:
                enabled_layers.append(entry.layer)

        selected_patterns = [entry.id for entry in selected_entries if entry.layer == "repo_patterns"]
        selected_conventions = [
            entry.id
            for entry in selected_entries
            if entry.layer in {"repo_conventions", "testing_conventions"}
        ]
        selected_failure_lessons = [entry.id for entry in selected_entries if entry.layer == "failure_lessons"]
        return MemoryDecision(
            task_family=task_family,
            enabled_layers=enabled_layers,
            candidate_entries=candidate_entries,
            allowed_entries=selected_ids,
            planner_entry_ids=planner_entry_ids,
            context_entry_ids=context_entry_ids,
            retry_entry_ids=retry_entry_ids,
            matched_entries=selected_ids,
            matched_pattern_ids=selected_patterns,
            matched_convention_ids=selected_conventions,
            matched_failure_lesson_ids=selected_failure_lessons,
            score_by_entry=score_by_entry,
            evidence_by_entry=evidence_by_entry,
            risk_by_entry=risk_by_entry,
            activation_stage_by_entry=activation_stage_by_entry,
            suggested_files=self._dedupe(suggested_files),
            suggested_search_queries=self._dedupe(suggested_search_queries)[: self.MAX_COMPACT_SEARCH_QUERIES_PER_ENTRY],
            planner_hints=self._dedupe(planner_hints)[:2],
            retry_hints=[],
            retry_hints_by_entry=retry_hints_by_entry,
            suppressed_entries=suppressed_entries,
            suppression_reasons=suppression_reasons,
            layer_hits=layer_hits,
        )

    def _compact_router_decision(
        self,
        base: MemoryDecision,
        task: str,
        signals: TaskSignals,
    ) -> MemoryDecision:
        suppressed_reason_by_entry = dict(zip(base.suppressed_entries, base.suppression_reasons))
        retry_candidate_ids = [
            entry_id
            for entry_id in self._dedupe(
                [*base.matched_pattern_ids, *base.matched_failure_lesson_ids]
            )
            if self._allow_compact_retry_candidate(entry_id, suppressed_reason_by_entry)
        ]
        source_ids = self._dedupe([*base.allowed_entries, *retry_candidate_ids])
        compact = self._decision_from_entries(
            source_ids,
            task,
            signals,
            mode="router_compact",
            compact=True,
        )
        selected_ids = set(compact.allowed_entries)
        compact_suppressed = set(compact.suppressed_entries)
        remaining_base_suppressed = [
            entry_id
            for entry_id in base.suppressed_entries
            if entry_id not in selected_ids and entry_id not in compact_suppressed
        ]
        remaining_base_reasons = [
            reason
            for entry_id, reason in zip(base.suppressed_entries, base.suppression_reasons)
            if entry_id not in selected_ids and entry_id not in compact_suppressed
        ]
        return MemoryDecision(
            task_family=compact.task_family,
            enabled_layers=compact.enabled_layers,
            candidate_entries=list(base.candidate_entries),
            allowed_entries=list(compact.allowed_entries),
            planner_entry_ids=list(compact.planner_entry_ids),
            context_entry_ids=list(compact.context_entry_ids),
            retry_entry_ids=list(compact.retry_entry_ids),
            matched_entries=list(base.matched_entries),
            matched_pattern_ids=list(compact.matched_pattern_ids),
            matched_convention_ids=list(compact.matched_convention_ids),
            matched_failure_lesson_ids=list(compact.matched_failure_lesson_ids),
            score_by_entry=dict(base.score_by_entry),
            evidence_by_entry=dict(base.evidence_by_entry),
            risk_by_entry=dict(base.risk_by_entry),
            activation_stage_by_entry=dict(base.activation_stage_by_entry),
            suggested_files=list(compact.suggested_files),
            suggested_search_queries=list(compact.suggested_search_queries),
            planner_hints=list(compact.planner_hints),
            retry_hints=list(compact.retry_hints),
            retry_hints_by_entry=dict(compact.retry_hints_by_entry),
            suppressed_entries=[*remaining_base_suppressed, *compact.suppressed_entries],
            suppression_reasons=[*remaining_base_reasons, *compact.suppression_reasons],
            layer_hits=dict(base.layer_hits),
        )

    def _select_compact_entries(self, entries: list[MemoryEntry]) -> list[MemoryEntry]:
        layer_order = {
            "task_family_profiles": 0,
            "repo_conventions": 1,
            "testing_conventions": 2,
            "repo_patterns": 3,
            "failure_lessons": 4,
        }
        ranked = sorted(
            enumerate(entries),
            key=lambda item: (
                self._compact_contribution_rank(item[1]),
                layer_order.get(item[1].layer, 9),
                item[1].priority,
                item[0],
            ),
        )
        return [entry for _, entry in ranked[: self.MAX_COMPACT_ENTRIES]]

    def _compact_contribution_rank(self, entry: MemoryEntry) -> int:
        planner_context_allowed = entry.risk_level != "high" and entry.activation_stage in {"planner", "context"}
        has_planner_context_payload = bool(
            entry.task_family or entry.suggested_files or entry.search_queries or entry.planner_hints
        )
        if planner_context_allowed and has_planner_context_payload:
            return 0
        if entry.retry_hints:
            return 1
        return 2

    @staticmethod
    def _allow_compact_retry_candidate(
        entry_id: str,
        suppressed_reason_by_entry: dict[str, str],
    ) -> bool:
        reason = suppressed_reason_by_entry.get(entry_id, "")
        return (
            "high-risk entry is candidate-only before retry" in reason
            or "is retry-only before failure evidence exists" in reason
        )

    def _entry_by_id(self, entry_id: str) -> MemoryEntry | None:
        for entry in self._catalog.entries:
            if entry.id == entry_id:
                return entry
        return None

    @staticmethod
    def _dedupe(values) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if value and value not in deduped:
                deduped.append(value)
        return deduped
