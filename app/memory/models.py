from __future__ import annotations

from dataclasses import dataclass, field


MEMORY_LAYERS = {
    "repo_conventions",
    "repo_patterns",
    "testing_conventions",
    "failure_lessons",
    "task_family_profiles",
}

ACTIVATION_STAGES = {"planner", "context", "retry"}
RISK_LEVELS = {"low", "medium", "high"}


@dataclass(slots=True)
class MemoryEntry:
    id: str
    layer: str
    title: str
    task_types: list[str] = field(default_factory=list)
    subsystems: list[str] = field(default_factory=list)
    trigger: dict[str, list[str]] = field(default_factory=dict)
    priority: int = 100
    suggested_files: list[str] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)
    planner_hints: list[str] = field(default_factory=list)
    retry_hints: list[str] = field(default_factory=list)
    constraints: dict[str, object] = field(default_factory=dict)
    task_family: str = ""
    activation_stage: str = "planner"
    risk_level: str = "low"
    requires_evidence: bool = False
    positive_evidence: list[str] = field(default_factory=list)
    negative_evidence: list[str] = field(default_factory=list)
    blocked_task_types: list[str] = field(default_factory=list)

    def keyword_score(self, haystack: str) -> int:
        any_keywords = [item.lower() for item in self.trigger.get("any_keywords", [])]
        all_keywords = [item.lower() for item in self.trigger.get("all_keywords", [])]
        file_keywords = [item.lower() for item in self.trigger.get("file_keywords", [])]
        score = 0
        if any_keywords and any(keyword in haystack for keyword in any_keywords):
            score += 1
        if all_keywords and all(keyword in haystack for keyword in all_keywords):
            score += len(all_keywords)
        if file_keywords and any(keyword in haystack for keyword in file_keywords):
            score += 1
        return score


@dataclass(slots=True)
class MemorySuppressionEvent:
    entry_id: str
    layer: str
    reason: str


@dataclass(slots=True)
class MemoryDecision:
    task_family: str = ""
    enabled_layers: list[str] = field(default_factory=list)
    candidate_entries: list[str] = field(default_factory=list)
    allowed_entries: list[str] = field(default_factory=list)
    planner_entry_ids: list[str] = field(default_factory=list)
    context_entry_ids: list[str] = field(default_factory=list)
    retry_entry_ids: list[str] = field(default_factory=list)
    matched_entries: list[str] = field(default_factory=list)
    matched_pattern_ids: list[str] = field(default_factory=list)
    matched_convention_ids: list[str] = field(default_factory=list)
    matched_failure_lesson_ids: list[str] = field(default_factory=list)
    score_by_entry: dict[str, int] = field(default_factory=dict)
    evidence_by_entry: dict[str, list[str]] = field(default_factory=dict)
    risk_by_entry: dict[str, str] = field(default_factory=dict)
    activation_stage_by_entry: dict[str, str] = field(default_factory=dict)
    suggested_files: list[str] = field(default_factory=list)
    suggested_search_queries: list[str] = field(default_factory=list)
    planner_hints: list[str] = field(default_factory=list)
    retry_hints: list[str] = field(default_factory=list)
    retry_hints_by_entry: dict[str, list[str]] = field(default_factory=dict)
    suppressed_entries: list[str] = field(default_factory=list)
    suppression_reasons: list[str] = field(default_factory=list)
    layer_hits: dict[str, list[str]] = field(default_factory=dict)


@dataclass(slots=True)
class TaskSignals:
    task_type: str = ""
    validation_scope: str = ""
    cross_subsystems: list[str] = field(default_factory=list)
    risk_points: list[str] = field(default_factory=list)
    relevant_files: list[str] = field(default_factory=list)
    repo_files: list[str] = field(default_factory=list)
    has_tests: bool = False
    has_test_entrypoint: bool = False
    has_shared_client_fixture: bool = False
    inferred_subsystems: list[str] = field(default_factory=list)
