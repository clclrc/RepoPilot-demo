from __future__ import annotations

from app.memory.catalog import MemoryCatalog
from app.memory.models import MemoryDecision, MemoryEntry, TaskSignals
from app.task_parser import (
    extract_relevant_files,
    extract_task_flag,
    extract_task_items,
)


class MemoryRouter:
    GENERIC_SUBSYSTEMS = {"serialization", "tests"}
    MIN_ALLOWED_SCORE = 2

    def __init__(self, catalog: MemoryCatalog):
        self._catalog = catalog

    def build_task_signals(self, task: str, repo_files: list[str]) -> TaskSignals:
        task_type = extract_task_flag(task, "Task type")
        validation_scope = extract_task_flag(task, "Validation scope")
        cross_subsystems = [
            item.strip()
            for item in extract_task_flag(task, "Cross subsystems").split(",")
            if item.strip()
        ]
        risk_points = extract_task_items(task, "Risk points:")
        relevant_files = extract_relevant_files(task)
        inferred_subsystems = self._infer_subsystems(task, cross_subsystems, relevant_files)
        return TaskSignals(
            task_type=task_type,
            validation_scope=validation_scope,
            cross_subsystems=cross_subsystems,
            risk_points=risk_points,
            relevant_files=relevant_files,
            repo_files=repo_files,
            has_tests=bool(relevant_files) and any(path.startswith("tests/") for path in relevant_files) or "test" in task.lower(),
            has_test_entrypoint="app/main.py" in repo_files,
            has_shared_client_fixture="tests/conftest.py" in repo_files,
            inferred_subsystems=inferred_subsystems,
        )

    def route(self, task: str, signals: TaskSignals) -> MemoryDecision:
        haystack = self._build_haystack(task, signals)
        matched_by_layer: dict[str, list[MemoryEntry]] = {}
        score_by_entry: dict[str, int] = {}
        evidence_by_entry: dict[str, list[str]] = {}
        suppressed_entries: list[str] = []
        suppression_reasons: list[str] = []
        for layer in ("task_family_profiles", "testing_conventions", "repo_patterns", "failure_lessons"):
            matched = [
                entry
                for entry in self._catalog.entries_for_layer(layer)
                if self._is_candidate(entry, haystack, signals)
            ]
            if matched:
                matched_by_layer[layer] = sorted(matched, key=lambda item: (item.priority, item.id))
        convention_matches = [
            entry
            for entry in self._catalog.entries_for_layer("repo_conventions")
            if self._is_candidate(entry, haystack, signals)
        ]
        if convention_matches:
            matched_by_layer["repo_conventions"] = sorted(convention_matches, key=lambda item: (item.priority, item.id))

        allowed_by_layer: dict[str, list[MemoryEntry]] = {}
        for layer, entries in matched_by_layer.items():
            for entry in entries:
                score, evidence = self._score_entry(entry, haystack, signals)
                score_by_entry[entry.id] = score
                evidence_by_entry[entry.id] = evidence
                allowed, reason = self._allow_entry(entry, score, evidence, signals)
                if allowed:
                    allowed_by_layer.setdefault(layer, []).append(entry)
                else:
                    suppressed_entries.append(entry.id)
                    suppression_reasons.append(reason)

        task_family = ""
        profile_entries = allowed_by_layer.get("task_family_profiles", matched_by_layer.get("task_family_profiles", []))
        if profile_entries:
            task_family = profile_entries[0].task_family

        enabled_layers: list[str] = []
        if allowed_by_layer.get("repo_conventions"):
            enabled_layers.append("repo_conventions")
        if allowed_by_layer.get("task_family_profiles"):
            enabled_layers.append("task_family_profiles")
        if allowed_by_layer.get("testing_conventions") and signals.task_type == "test_generation" and signals.has_tests:
            enabled_layers.append("testing_conventions")
        if allowed_by_layer.get("repo_patterns") and task_family:
            enabled_layers.append("repo_patterns")

        planner_entries = self._compress_entries(
            [
                *allowed_by_layer.get("repo_conventions", []),
                *allowed_by_layer.get("testing_conventions", []),
                *allowed_by_layer.get("task_family_profiles", []),
                *[
                    entry
                    for entry in allowed_by_layer.get("repo_patterns", [])
                    if entry.activation_stage != "retry"
                ],
            ]
        )
        candidate_entries = self._entry_ids(matched_by_layer.values())
        allowed_entries = self._entry_ids(allowed_by_layer.values())
        planner_entry_ids = self._dedupe(
            entry.id
            for entry in planner_entries
            if entry.planner_hints or entry.search_queries or (entry.task_family and entry.task_family == task_family)
        )
        context_entry_ids = self._dedupe(entry.id for entry in planner_entries if entry.suggested_files)
        retry_entry_ids = self._dedupe(
            entry.id
            for entries in (
                matched_by_layer.get("repo_patterns", []),
                matched_by_layer.get("failure_lessons", []),
            )
            for entry in entries
        )
        decision = MemoryDecision(
            task_family=task_family,
            enabled_layers=enabled_layers,
            candidate_entries=candidate_entries,
            allowed_entries=allowed_entries,
            planner_entry_ids=planner_entry_ids,
            context_entry_ids=context_entry_ids,
            retry_entry_ids=retry_entry_ids,
            matched_entries=candidate_entries,
            matched_pattern_ids=[entry.id for entry in matched_by_layer.get("repo_patterns", [])],
            matched_convention_ids=[entry.id for entry in matched_by_layer.get("testing_conventions", [])],
            matched_failure_lesson_ids=[entry.id for entry in matched_by_layer.get("failure_lessons", [])],
            score_by_entry=score_by_entry,
            evidence_by_entry=evidence_by_entry,
            risk_by_entry={
                entry.id: entry.risk_level
                for entries in matched_by_layer.values()
                for entry in entries
            },
            activation_stage_by_entry={
                entry.id: entry.activation_stage
                for entries in matched_by_layer.values()
                for entry in entries
            },
            suggested_files=self._dedupe(path for entry in planner_entries for path in entry.suggested_files),
            suggested_search_queries=self._dedupe(query for entry in planner_entries for query in entry.search_queries),
            planner_hints=self._dedupe(hint for entry in planner_entries for hint in entry.planner_hints)[:4],
            retry_hints=[],
            retry_hints_by_entry={},
            suppressed_entries=suppressed_entries,
            suppression_reasons=suppression_reasons,
            layer_hits={
                layer: [entry.id for entry in entries]
                for layer, entries in matched_by_layer.items()
            },
        )
        return decision

    def _is_candidate(self, entry: MemoryEntry, haystack: str, signals: TaskSignals) -> bool:
        if entry.task_types and signals.task_type and signals.task_type not in entry.task_types:
            return False
        if entry.blocked_task_types and signals.task_type in entry.blocked_task_types:
            return False
        if entry.subsystems:
            task_subsystems = set(signals.cross_subsystems) | set(signals.inferred_subsystems)
            overlap = task_subsystems.intersection(entry.subsystems)
            if not overlap:
                return False
            if entry.layer in {"repo_patterns", "failure_lessons"} and overlap.issubset(self.GENERIC_SUBSYSTEMS):
                return False
        return entry.keyword_score(haystack) > 0

    def _score_entry(self, entry: MemoryEntry, haystack: str, signals: TaskSignals) -> tuple[int, list[str]]:
        score = entry.keyword_score(haystack)
        evidence = self._matched_evidence(entry.positive_evidence, haystack)
        negative = self._matched_evidence(entry.negative_evidence, haystack)
        if entry.task_types and signals.task_type in entry.task_types:
            score += 2
        task_subsystems = set(signals.cross_subsystems) | set(signals.inferred_subsystems)
        overlap = task_subsystems.intersection(entry.subsystems)
        if overlap:
            score += 2
            if overlap.issubset(self.GENERIC_SUBSYSTEMS):
                score -= 2
        if any(path in signals.relevant_files for path in entry.suggested_files):
            score += 2
        if evidence:
            score += len(evidence) * 2
        if negative:
            score -= len(negative) * 3
        if entry.requires_evidence and not evidence:
            score -= 4
        return score, evidence

    def _allow_entry(
        self,
        entry: MemoryEntry,
        score: int,
        evidence: list[str],
        signals: TaskSignals,
    ) -> tuple[bool, str]:
        if entry.blocked_task_types and signals.task_type in entry.blocked_task_types:
            return False, f"{entry.id} blocked for task_type={signals.task_type}"
        negative = set(self._matched_evidence(entry.negative_evidence, " ".join(signals.risk_points).lower()))
        if negative:
            return False, f"{entry.id} negative evidence matched: {', '.join(sorted(negative))}"
        if entry.risk_level == "high":
            return False, f"{entry.id} high-risk entry is candidate-only before retry"
        if entry.activation_stage == "retry":
            return False, f"{entry.id} is retry-only before failure evidence exists"
        if entry.requires_evidence and not evidence:
            return False, f"{entry.id} requires evidence before use"
        if signals.task_type == "test_generation" and entry.layer not in {"repo_conventions", "testing_conventions", "task_family_profiles"}:
            return False, f"{entry.id} suppressed for test_generation first-pass routing"
        if signals.task_type == "test_generation" and entry.id == "memory_convention_quote_contract_locations":
            return False, f"{entry.id} suppressed for quote test_generation first-pass routing"
        if (
            signals.task_type == "bug_fix"
            and entry.id == "memory_convention_order_projection_locations"
            and self._is_fulfillment_policy_task(signals)
        ):
            return False, f"{entry.id} suppressed for fulfillment policy bug_fix first-pass routing"
        if signals.task_type == "bug_fix" and entry.id == "memory_quote_contract_repair":
            risk_text = " ".join(item.lower() for item in signals.risk_points)
            if "contract overreach" in risk_text or "wrong root cause" in risk_text:
                return False, f"{entry.id} suppressed for bug_fix with contract-overreach/root-cause risk"
        if score < self.MIN_ALLOWED_SCORE:
            return False, f"{entry.id} score below precision threshold"
        return True, ""

    @staticmethod
    def _is_fulfillment_policy_task(signals: TaskSignals) -> bool:
        text = " ".join(
            [
                signals.validation_scope.lower(),
                " ".join(item.lower() for item in signals.cross_subsystems),
                " ".join(item.lower() for item in signals.risk_points),
                " ".join(path.lower() for path in signals.relevant_files),
                " ".join(item.lower() for item in signals.inferred_subsystems),
            ]
        )
        return (
            "app/policies/fulfillment_policy.py" in signals.relevant_files
            or ("fulfillment" in text and ("fallback" in text or "eta" in text or "policy" in text))
        )

    @staticmethod
    def _matched_evidence(evidence_terms: list[str], haystack: str) -> list[str]:
        return [term for term in evidence_terms if term.lower() in haystack]

    @staticmethod
    def _build_haystack(task: str, signals: TaskSignals) -> str:
        filtered_task_lines = [
            line.strip().lower()
            for line in task.splitlines()
            if line.strip()
            and not line.lower().startswith("transactional:")
            and not line.lower().startswith("requires state rollback:")
        ]
        return "\n".join(
            [
                "\n".join(filtered_task_lines),
                " ".join(path.lower() for path in signals.relevant_files),
                " ".join(item.lower() for item in signals.risk_points),
                " ".join(item.lower() for item in signals.cross_subsystems),
            ]
        )

    @staticmethod
    def _infer_subsystems(task: str, cross_subsystems: list[str], relevant_files: list[str]) -> list[str]:
        task_lower = task.lower()
        inferred = {item.lower() for item in cross_subsystems}
        if "quote" in task_lower or any("checkout" in path for path in relevant_files):
            inferred.update({"checkout", "pricing", "serialization"})
        if "order detail" in task_lower or any("orders" in path for path in relevant_files):
            inferred.update({"orders", "audit", "serialization"})
        if "rollback" in task_lower or "inventory" in task_lower:
            inferred.update({"checkout", "inventory", "orders"})
        if "test" in task_lower or any(path.startswith("tests/") for path in relevant_files):
            inferred.add("tests")
        if "fulfillment" in task_lower or "eta" in task_lower:
            inferred.add("fulfillment")
        return sorted(inferred)

    @staticmethod
    def _dedupe(values) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if value and value not in deduped:
                deduped.append(value)
        return deduped

    @staticmethod
    def _entry_ids(groups) -> list[str]:
        ids: list[str] = []
        for entries in groups:
            for entry in entries:
                if entry.id not in ids:
                    ids.append(entry.id)
        return ids

    @staticmethod
    def _compress_entries(entries: list[MemoryEntry]) -> list[MemoryEntry]:
        by_layer: dict[str, list[MemoryEntry]] = {}
        for entry in entries:
            by_layer.setdefault(entry.layer, []).append(entry)
        compressed: list[MemoryEntry] = []
        for layer in ("repo_conventions", "testing_conventions", "task_family_profiles", "repo_patterns"):
            entries_for_layer = [
                entry for entry in by_layer.get(layer, [])
                if entry.activation_stage in {"planner", "context"} and entry.risk_level != "high"
            ]
            compressed.extend(sorted(entries_for_layer, key=lambda item: (item.priority, item.id))[:2])
        return compressed
