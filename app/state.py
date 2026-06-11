from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.memory import MemoryDecision, MemorySuppressionEvent


@dataclass(slots=True)
class SearchHit:
    path: str
    line_number: int
    line_text: str


@dataclass(slots=True)
class FileSnippet:
    path: str
    start_line: int
    end_line: int
    content: str
    total_lines: int


@dataclass(slots=True)
class Plan:
    task_type: str
    goal: str
    search_queries: list[str] = field(default_factory=list)
    candidate_paths: list[str] = field(default_factory=list)
    validation_command: str = ""
    patch_hints: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PatchFile:
    path: str
    reason: str
    new_content: str


@dataclass(slots=True)
class PatchPlan:
    files: list[PatchFile] = field(default_factory=list)
    reason: str = ""
    summary: str = ""


@dataclass(slots=True)
class PatchApplyResult:
    applied: bool
    files: list[str] = field(default_factory=list)
    dry_run: bool = False
    message: str = ""


@dataclass(slots=True)
class PatchReviewFinding:
    rule_id: str
    severity: str
    message: str
    path: str = ""


@dataclass(slots=True)
class PatchReviewResult:
    accepted: bool
    findings: list[PatchReviewFinding] = field(default_factory=list)


@dataclass(slots=True)
class PatchValidationResult:
    accepted: bool
    risk_score: int = 0
    findings: list[PatchReviewFinding] = field(default_factory=list)
    blocked_reason: str = ""
    suggested_rewrite_feedback: str = ""
    contract_changes: list[str] = field(default_factory=list)
    validation_command_result: CommandResult | None = None


@dataclass(slots=True)
class CommandResult:
    command: str
    cwd: str
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False


@dataclass(slots=True)
class FailureSummary:
    should_retry: bool
    summary: str


@dataclass(slots=True)
class ScoutBrief:
    goal: str = ""
    search_queries: list[str] = field(default_factory=list)
    candidate_paths: list[str] = field(default_factory=list)
    focus_hints: list[str] = field(default_factory=list)
    risk_notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CriticBrief:
    goal: str = ""
    search_queries: list[str] = field(default_factory=list)
    candidate_paths: list[str] = field(default_factory=list)
    focus_hints: list[str] = field(default_factory=list)
    required_response_fields: list[str] = field(default_factory=list)
    forbidden_shortcuts: list[str] = field(default_factory=list)
    validation_focus: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TaskState:
    repo_path: Path
    task: str
    task_type: str = ""
    agent_mode: str = "single"
    memory_matches: list[str] = field(default_factory=list)
    memory_decision: MemoryDecision | None = None
    memory_layers_used: list[str] = field(default_factory=list)
    memory_entries_used: list[str] = field(default_factory=list)
    memory_influence_stages: list[str] = field(default_factory=list)
    memory_suppression_events: list[MemorySuppressionEvent] = field(default_factory=list)
    scout_brief: ScoutBrief | None = None
    critic_brief: CriticBrief | None = None
    scout_promoted: bool = False
    scout_promoted_search_queries: list[str] = field(default_factory=list)
    scout_promoted_candidate_paths: list[str] = field(default_factory=list)
    scout_promoted_hints: list[str] = field(default_factory=list)
    plan: Plan | None = None
    searched_queries: list[str] = field(default_factory=list)
    search_hits: dict[str, list[SearchHit]] = field(default_factory=dict)
    selected_files: list[str] = field(default_factory=list)
    context_map_used: bool = False
    file_contexts: dict[str, FileSnippet] = field(default_factory=dict)
    patch_plan: PatchPlan | None = None
    patch_result: PatchApplyResult | None = None
    patch_review_rejections: list[str] = field(default_factory=list)
    patch_validation_results: list[PatchValidationResult] = field(default_factory=list)
    patch_attempts: int = 0
    retry_count: int = 0
    initial_command_result: CommandResult | None = None
    validation_history: list[CommandResult] = field(default_factory=list)
    command_result: CommandResult | None = None
    failure_summary: FailureSummary | None = None
    final_summary: str = ""
